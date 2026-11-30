import logging
import math

logger = logging.getLogger(__name__)

KMINDEX_HEADER_SIZE: int = 49
BYTE_SIZE: int = 8
ENCODED_BITLENGTH: int = 64


def kmindex_matrix_bit_count(rows, cols):
    return rows * cols


def kmindex_matrix_storage_cost(rows, cols):
    return ((cols + BYTE_SIZE - 1) // BYTE_SIZE) * (
        ((rows + ENCODED_BITLENGTH - 1) // ENCODED_BITLENGTH) * ENCODED_BITLENGTH
    )


# kmtricks/kmindex Bloom filters use ONE hash function per k-mer (one row per k-mer,
# read in one access; kmtricks `bloom_fp(m, n, k = 1)`).
KMINDEX_HASH_COUNT: int = 1


def f_value(fp_rate, hash_count=KMINDEX_HASH_COUNT):
    """Bits per distinct element of a Bloom filter at ``fp_rate``, h = ``hash_count``.

    From p = (1 - e^(-h n / m))^h: m / n = -h / ln(1 - p^(1/h)). With one hash
    (kmindex) this is 1 / -ln(1 - p), e.g. 3.476 bits at p = 0.25. The usual
    -ln(p) / ln(2)^2 (2.885 bits at p = 0.25) holds only for the optimal hash count
    h = ln(2) m / n and underestimates the size kmindex needs.
    """
    if not 0 < fp_rate < 1:
        raise ValueError(
            f"Constraint must be respected: 0 < fp_rate < 1 (got {fp_rate})"
        )
    if hash_count < 1:
        raise ValueError(
            f"Constraint must be respected: hash_count >= 1 (got {hash_count})"
        )
    return -hash_count / math.log(1.0 - fp_rate ** (1.0 / hash_count))


def bf_max_kmers(bf_size, fp_rate):
    return int(math.floor(bf_size / f_value(fp_rate))) - 1


def bf_size_for_kmers(kmers, fp_rate):
    """Bloom filter size in bits holding ``kmers`` at ``fp_rate``.

    Inverse of `bf_max_kmers`, rounded up to a whole byte as
    `SpanManager.get_bf_size` does.
    """
    bits = math.ceil((kmers + 1) * f_value(fp_rate))
    return ((bits + BYTE_SIZE - 1) // BYTE_SIZE) * BYTE_SIZE


class BloomFilterSpecs:
    def __init__(self, n_rows: int, n_cols: int, n_partitions: int):
        # 0 means "not resolved yet" (decided at build time), estimate as one partition
        self._n_parts = max(1, n_partitions)
        self._n_rows = n_rows
        self._n_cols = n_cols

        # assert (
        #     self.n_cols % BYTE_SIZE == 0
        # ), f"Columns must be divisible by {BYTE_SIZE} (got {self.n_cols})"
        # assert (
        #     self.n_rows % ENCODED_BITLENGTH == 0
        # ), f"Rows must be divisible by {ENCODED_BITLENGTH} (got {self.n_rows})"

    @property
    def rows(self) -> int:
        return self._n_rows

    @property
    def cols(self) -> int:
        return self._n_cols

    @property
    def matrix_size(self) -> int:
        return self.rows * self.cols

    @property
    def parts(self) -> int:
        return self._n_parts

    def row_byte_count(self) -> int:
        return (self.cols + BYTE_SIZE - 1) // BYTE_SIZE

    def column_byte_count(self) -> int:
        return int(
            ((self.rows / self.parts + ENCODED_BITLENGTH - 1) // ENCODED_BITLENGTH)
            * ENCODED_BITLENGTH
            * self.parts
        )

    def total_byte_count(self):
        return self.row_byte_count() * self.column_byte_count()

    def total_storage_size(self):
        return self.total_byte_count() + self._n_parts * KMINDEX_HEADER_SIZE

    def partition_file_size(self):
        return KMINDEX_HEADER_SIZE + self.total_byte_count() // self.parts

    def get_auto_partition_count(self, max_partition_size: int):
        return 1 + self.total_byte_count() // max_partition_size


class SpanManager:
    def __init__(self, p=0.25, b=2.0) -> None:
        if p <= 0:
            raise ValueError(f"Constraint must be respected: p > 0 (got p = {p})")
        if b <= 0:
            raise ValueError(f"Constraint must be respected: b > 0 (got b = {b})")
        self._p = p
        self._b = b
        self._f = f_value(p)

    def dispatch(self, kmer_count):
        if kmer_count <= 0:
            raise ValueError(
                f"Constraint must be respected: kmer_count > 0 (got kmer_count = {kmer_count})"
            )
        s = int(math.log(kmer_count, self._b))
        if s <= 0:
            logger.debug(
                f"Constraint must be respected: s > 0 (got s = {s}), using s = 1"
            )
            s = 1
        return s

    def get_bf_size(self, span):
        # Calculate real Bloom filter size
        return ((int(self._f * (self._b ** (span + 1))) + 7) // 8) * 8

    def min_kmer_count(self, span):
        return int(math.ceil(math.pow(self._b, span)))

    def max_kmer_count(self, span):
        return self.min_kmer_count(span + 1) - 1
