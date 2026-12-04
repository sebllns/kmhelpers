"""Unit tests for kmtricks_steps (step times from the output of kmtricks pipeline)."""

import unittest

from pykmhelpers.pipeline.index_ops.run_log import kmtricks_steps, read_kmtricks_steps

# Excerpt of a real kmtricks 1.x output (progress bars redrawn with \r and ANSI codes)
OUTPUT = (
    "[2026-11-25 09:46:07.876] [info] Run with Kmer<32> - uint64_t implementation\n"
    "[2026-11-25 09:46:07.920] [info] Compute configuration...\n"
    "[2026-11-25 09:46:07.920] [info] 300 samples found (300 read files).\n"
    "[2026-11-25 09:46:08.307] [info] Use 4 partitions.\n"
    "[2026-11-25 09:46:08.343] [info] Compute minimizer repartition...\n"
    "Compute SuperK   [>       ] [00m:00s] \r"
    "\x1b[ACompute SuperK   [====    ] [00m:01s] \n"
    "Count partitions [>       ] [00m:00s] \r"
    "\x1b[A\x1b[ACompute SuperK   [========] [00m:53s] \n"
    "Count partitions [========] [00m:54s] \n"
    "Merge partitions [========] [01m:14s] "
    "[2026-11-25 09:48:13.156] [info] Done in 02m05s - Peak RSS -> 3093.75 MB.\n"
)


class TestKmtricksSteps(unittest.TestCase):
    def test_steps(self):
        s = kmtricks_steps(OUTPUT)
        self.assertEqual(s["config_s"], 0.4)
        self.assertEqual((s["superk_s"], s["count_s"], s["merge_s"]), (53, 54, 74))
        self.assertEqual(s["total_s"], 125)
        self.assertEqual(s["peak_rss_mb"], 3093.75)
        self.assertEqual(s["repart_s"], 0)  # 125 - 0.4 - 54 - 74 < 0
        self.assertTrue(s["superk_count_overlap"])

    def test_hours(self):
        s = kmtricks_steps(
            "Merge partitions [====] [1h:02m:03s] Done in 2h00m01s - Peak RSS -> 1 MB"
        )
        self.assertEqual(s["merge_s"], 3723)
        self.assertEqual(s["total_s"], 7201)

    def test_partial_output(self):
        s = kmtricks_steps(OUTPUT.split("Count partitions [====")[0])
        self.assertNotIn("total_s", s)
        self.assertNotIn("repart_s", s)
        self.assertEqual(s["config_s"], 0.4)
        self.assertEqual(kmtricks_steps("nothing here"), {})

    def test_missing_file(self):
        self.assertEqual(read_kmtricks_steps("/nonexistent/x.kmtricks.log"), {})


if __name__ == "__main__":
    unittest.main()
