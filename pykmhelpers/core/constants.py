import os
import subprocess
from pathlib import Path

from pykmhelpers import __version__

KMHELPERS_VERSION = __version__


def _git(*args: str) -> str:
    """Run git in the package directory, return its stripped output or ""."""
    try:
        return subprocess.check_output(
            ["git", *args],
            cwd=Path(__file__).resolve().parent,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return ""


def get_commit() -> str:
    """Return the short git commit of this source tree, or "UNKNOWN".

    Anchored to the package directory so it reports the commit kmhelpers was
    installed from, not whatever repo the user happens to run inside. Non-git
    installs (e.g. pip) fall back to "UNKNOWN".
    """
    return _git("rev-parse", "--short", "HEAD") or "UNKNOWN"


def get_commit_subject() -> str:
    """Return the subject line of the current commit, or "" if not found."""
    return _git("log", "-1", "--format=%s")


KMHELPERS_COMMIT = get_commit()

# Bits per cell of an abundance index (design/compose --abundance-bits);
# 0 is presence/absence, 1 bit would hold the same information
MIN_BITW = 2
MAX_BITW = 8


def check_bitw(bitw: int) -> int:
    """Return ``bitw`` if it is 0 or between MIN_BITW and MAX_BITW, else raise ValueError."""
    if bitw != 0 and not MIN_BITW <= bitw <= MAX_BITW:
        raise ValueError(
            f"bitw must be 0 (presence/absence) or between {MIN_BITW} and "
            f"{MAX_BITW}, got {bitw}"
        )
    return bitw


DATA_EXT = (
    # ".fasta.gz",
    # ".fastq.gz",
    # ".fa.gz",
    # ".fq.gz",
    # ".fna.gz",
    ".fasta",
    ".fastq",
    ".fa",
    ".fq",
    ".fna",
)

COMPRESS_EXT = (".gz", ".bz2", ".zip", ".xz", ".zst")

# Data extensions, plain and compressed. Compressed variants come first so
# suffix matching strips the full extension (".fa.gz" before ".fa").
DATA_EXT_ALL = (
    tuple(f"{ext}{comp}" for ext in DATA_EXT for comp in COMPRESS_EXT) + DATA_EXT
)


def strip_data_ext(fname: str) -> str:
    """Remove trailing compression suffixes (possibly stacked), then one data
    extension. Otherwise fall back to removing the last suffix."""
    base = fname
    while base.endswith(COMPRESS_EXT):
        base = base[: base.rfind(".")]
    for ext in DATA_EXT:
        if base.endswith(ext):
            return base[: -len(ext)]
    return os.path.splitext(fname)[0]


# Mate token in a file name without extension: "_R1", ".2", "_1"...
# followed by a separator or the end of the name (matches "x_R1_clean", "SRR1_2").
DEFAULT_PAIR_REGEX = r"[._][Rr]?[12](?=[._]|$)"

# Automatic group count of `profile -g 0`: at least one group per
# AUTO_GROUP_SAMPLES samples, then one more while it saves AUTO_GROUP_MIN_GAIN
# of the total storage, at most AUTO_GROUP_MAX
AUTO_GROUP_SAMPLES = 1000
AUTO_GROUP_MAX = 20
AUTO_GROUP_MIN_GAIN = 0.20
# `design -g 0` keeps one group when the built index fits in this size (bytes);
# compared with the presence/absence size of profile, divided by bitw
AUTO_GROUP_SINGLE_MAX = 4 * 10**9

# Budgets from Logan, in samples * base**span: a shard of span s holds at most
# SHARD_BUDGET / base**s samples (`design`/`compose`), one kmtricks chunk at
# most CHUNK_BUDGET / base**s (`plan`/`apply`/`build`), and a shard is built in
# at most MAX_CHUNKS chunks
SHARD_BUDGET = 2**43

# kmindex 0.7 reads a sub-index in blocks of this many samples: a sub-index of
# fewer samples costs a query as much as a full block (R. Salles, Nov 2026)
KMINDEX_READ_SAMPLES = 2**20
CHUNK_BUDGET = 2**37
MAX_CHUNKS = 64

# Minimizer size of a new index (kmtricks/kmindex default), fixed at design
DEFAULT_MINIM_SIZE = 10
