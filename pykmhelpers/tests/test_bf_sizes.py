"""Unit tests for SpanManager and Bloom filter sizing helpers.

Covers the v0.6.3 changes to ``pykmhelpers.core.bloom_filter``: the ``b`` base
parameter on ``SpanManager``, the ``min_kmer_count``/``max_kmer_count`` helpers,
the module-level matrix cost functions, and ``BloomFilterSpecs.matrix_size``.
"""

import math

import unittest

from pykmhelpers.core.bloom_filter import (
    BYTE_SIZE,
    BloomFilterSpecs,
    SpanManager,
    bf_max_kmers,
    bf_size_for_kmers,
    f_value,
    kmindex_matrix_bit_count,
    kmindex_matrix_storage_cost,
)

# Golden bf_size values for the default SpanManager (p=0.25, b=2.0), spans 1-36.
# These lock the current behaviour; regenerate only if the sizing formula changes.
# Regenerated for the one-hash formula f = 1 / -ln(1 - p) (kmindex uses one hash).
EXPECTED_BF_SIZES = {
    1: 16,
    2: 32,
    3: 56,
    4: 112,
    5: 224,
    6: 448,
    7: 896,
    8: 1784,
    9: 3560,
    10: 7120,
    11: 14240,
    12: 28480,
    13: 56952,
    14: 113904,
    15: 227808,
    16: 455616,
    17: 911232,
    18: 1822456,
    19: 3644912,
    20: 7289832,
    21: 14579656,
    22: 29159304,
    23: 58318608,
    24: 116637208,
    25: 233274408,
    26: 466548808,
    27: 933097616,
    28: 1866195232,
    29: 3732390464,
    30: 7464780928,
    31: 14929561864,
    32: 29859123720,
    33: 59718247432,
    34: 119436494864,
    35: 238872989728,
    36: 477745979448,
}


class TestOneHashFormula(unittest.TestCase):
    """kmindex Bloom filters use one hash: sizes must give p for one hash."""

    def test_one_hash_bits_per_element(self):
        for p in (0.5, 0.25, 0.1, 0.01):
            self.assertAlmostEqual(f_value(p), 1 / -math.log(1 - p), places=12)

    def test_two_hashes_match_the_optimal_formula_at_p_025(self):
        # optimal h = ln(2) m/n is about 2 at p = 0.25: both formulas meet there
        self.assertAlmostEqual(
            f_value(0.25, hash_count=2), -math.log(0.25) / math.log(2) ** 2, places=12
        )

    def test_fp_rate_of_a_full_span_is_at_most_p(self):
        sm = SpanManager(p=0.25, b=1.05)
        for span in (100, 245, 400, 550):
            m, n = sm.get_bf_size(span), sm.max_kmer_count(span)
            self.assertLessEqual(1 - math.exp(-n / m), 0.25)

    def test_out_of_range(self):
        for bad in (0, 1, -0.1):
            with self.assertRaises(ValueError):
                f_value(bad)


class TestSpanManagerBfSize(unittest.TestCase):
    """Tests for SpanManager.get_bf_size."""

    def setUp(self):
        self.sm = SpanManager(p=0.25)

    def test_bf_size_golden_values(self):
        """bf_size for spans 1-36 matches the locked golden values."""
        for span, expected in EXPECTED_BF_SIZES.items():
            self.assertEqual(self.sm.get_bf_size(span), expected, msg=f"span={span}")

    def test_bf_size_is_byte_aligned(self):
        """Every bf_size is a whole number of bytes (multiple of 8 bits)."""
        for span in range(1, 37):
            self.assertEqual(self.sm.get_bf_size(span) % 8, 0, msg=f"span={span}")

    def test_bf_size_monotonic(self):
        """bf_size strictly increases with span."""
        sizes = [self.sm.get_bf_size(s) for s in range(1, 37)]
        for prev, cur in zip(sizes, sizes[1:]):
            self.assertLess(prev, cur)

    def test_base_parameter_changes_result(self):
        """A different base b yields a different bf_size."""
        self.assertNotEqual(
            SpanManager(b=2.0).get_bf_size(5),
            SpanManager(b=3.0).get_bf_size(5),
        )


class TestSpanManagerDispatch(unittest.TestCase):
    """Tests for dispatch / min_kmer_count / max_kmer_count round-trips."""

    def setUp(self):
        self.sm = SpanManager(p=0.25)

    def test_min_max_kmer_count_ordering(self):
        """min_kmer_count(s) <= max_kmer_count(s) < min_kmer_count(s+1)."""
        for span in range(1, 20):
            self.assertLessEqual(
                self.sm.min_kmer_count(span), self.sm.max_kmer_count(span)
            )
            self.assertLess(
                self.sm.max_kmer_count(span), self.sm.min_kmer_count(span + 1)
            )

    def test_dispatch_round_trip(self):
        """dispatch maps both ends of a span's k-mer range back to that span."""
        for span in range(1, 20):
            self.assertEqual(self.sm.dispatch(self.sm.min_kmer_count(span)), span)
            self.assertEqual(self.sm.dispatch(self.sm.max_kmer_count(span)), span)

    def test_min_kmer_count_tracks_base(self):
        """min_kmer_count follows the configured base b."""
        self.assertEqual(SpanManager(b=2.0).min_kmer_count(5), 32)
        self.assertEqual(SpanManager(b=3.0).min_kmer_count(5), 243)


class TestSpanManagerGuards(unittest.TestCase):
    """Tests for constructor and argument constraints."""

    def test_rejects_non_positive_p(self):
        with self.assertRaises(ValueError):
            SpanManager(p=0)

    def test_rejects_non_positive_b(self):
        with self.assertRaises(ValueError):
            SpanManager(b=0)

    def test_dispatch_rejects_non_positive_count(self):
        with self.assertRaises(ValueError):
            SpanManager().dispatch(0)


class TestMatrixHelpers(unittest.TestCase):
    """Tests for the module-level matrix cost helpers and BloomFilterSpecs."""

    def test_matrix_bit_count(self):
        self.assertEqual(kmindex_matrix_bit_count(100, 10), 1000)

    def test_matrix_storage_cost_byte_alignment(self):
        # cols padded to whole bytes: ceil(10/8) = 2 bytes;
        # rows padded to a multiple of 64: 100 -> 128; 2 * 128 = 256.
        self.assertEqual(kmindex_matrix_storage_cost(100, 10), 256)

    def test_bloomfilterspecs_matrix_size(self):
        specs = BloomFilterSpecs(100, 10, 1)
        self.assertEqual(specs.matrix_size, 100 * 10)


class TestBloomFilterSpecsByteCounts(unittest.TestCase):
    """Tests for BloomFilterSpecs byte-count math (column_byte_count refactored in 0.6.3)."""

    def setUp(self):
        # rows=128, cols=16, parts=1
        self.specs = BloomFilterSpecs(128, 16, 1)

    def test_matrix_size(self):
        self.assertEqual(self.specs.matrix_size, 128 * 16)

    def test_row_byte_count(self):
        # cols padded to whole bytes: ceil(16/8) = 2
        self.assertEqual(self.specs.row_byte_count(), 2)

    def test_column_byte_count(self):
        # rows padded to a multiple of 64: 128 -> 128
        self.assertEqual(self.specs.column_byte_count(), 128)

    def test_total_byte_count(self):
        self.assertEqual(self.specs.total_byte_count(), 2 * 128)

    def test_column_byte_count_accounts_for_partitions(self):
        # rows/parts padded per partition: ceil(64/64)*64*2 = 128
        parted = BloomFilterSpecs(128, 16, 2)
        self.assertEqual(parted.column_byte_count(), 128)
        self.assertEqual(parted.total_byte_count(), 256)


class TestBfSizeForKmers(unittest.TestCase):
    """bf_size_for_kmers is the inverse of bf_max_kmers."""

    CASES = [(10**6, 0.25), (10**9, 0.25), (10**6, 0.01), (10**9, 0.01)]

    def test_holds_the_requested_kmer_count(self):
        for kmers, fp_rate in self.CASES:
            with self.subTest(kmers=kmers, fp_rate=fp_rate):
                self.assertGreaterEqual(
                    bf_max_kmers(bf_size_for_kmers(kmers, fp_rate), fp_rate), kmers
                )

    def test_no_more_than_one_byte_of_slack(self):
        """The rounding never overshoots by more than the byte alignment."""
        for kmers, fp_rate in self.CASES:
            with self.subTest(kmers=kmers, fp_rate=fp_rate):
                size = bf_size_for_kmers(kmers, fp_rate)
                self.assertLess(bf_max_kmers(size - BYTE_SIZE, fp_rate), kmers)

    def test_size_is_byte_aligned(self):
        for kmers, fp_rate in self.CASES:
            with self.subTest(kmers=kmers, fp_rate=fp_rate):
                self.assertEqual(bf_size_for_kmers(kmers, fp_rate) % BYTE_SIZE, 0)


if __name__ == "__main__":
    unittest.main()
