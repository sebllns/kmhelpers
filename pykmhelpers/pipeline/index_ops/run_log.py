"""Resource usage of a kmtricks run, read back from its ``kmtricks.log``.

The log is written by ``Wrapper._run_cmd`` (``core/wrapper.py``) when ``apply``
runs kmtricks itself: a header with the monitored execution time, CPU and
memory, then the kmtricks stderr. Runs built by the exported shell scripts
write no such log.

``kmtricks_steps`` reads the step times from the output of ``kmtricks pipeline``
(``<run>.kmtricks.log``, copied by ``kmhelpers manage monitor --log``).
"""

import os
import re
from datetime import datetime

_HEADER = {
    "duration_s": re.compile(r"^Execution time: ([\d.]+)s$", re.M),
    "max_cpu_pct": re.compile(r"^Max CPU: ([\d.]+)%$", re.M),
    "max_memory_mb": re.compile(r"^Max Memory: ([\d.]+) MB$", re.M),
    "return_code": re.compile(r"^Return code: (-?\d+)$", re.M),
}
_STAMP = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.\d+)?\]", re.M)
_SAMPLES = re.compile(r"(\d+) samples found \((\d+) read files\)")
_PARTITIONS = re.compile(r"Use (\d+) partitions")
_PEAK = re.compile(r"Done in \S+ - Peak RSS -> ([\d.]+) MB")


def parse_kmtricks_log(path: str) -> dict:
    """What ``path`` tells about its run; empty when there is no log.

    Never raises: a partial log (failed run) gives only the fields it has.
    ``peak_rss_mb`` is the peak kmtricks reports itself, else the one sampled
    by the wrapper.
    """
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        return {}

    info: dict = {}
    for key, pattern in _HEADER.items():
        m = pattern.search(text)
        if m:
            info[key] = int(m.group(1)) if key == "return_code" else float(m.group(1))

    stamps = _STAMP.findall(text)
    if stamps:
        info["started"] = _iso(stamps[0])
        info["finished"] = _iso(stamps[-1])
    if m := _SAMPLES.search(text):
        info["samples"] = int(m.group(1))
        info["read_files"] = int(m.group(2))
    if m := _PARTITIONS.search(text):
        info["partitions"] = int(m.group(1))

    peak = _PEAK.search(text)
    if peak:
        info["peak_rss_mb"] = float(peak.group(1))
    elif "max_memory_mb" in info:
        info["peak_rss_mb"] = info["max_memory_mb"]
    info.pop("max_memory_mb", None)
    return info


def run_log_path(log_dir: str, run: str) -> str:
    """``kmtricks.log`` of the run ``run``, as ``IndexBuilder`` writes it."""
    return os.path.join(log_dir, run, "kmtricks.log")


def _iso(stamp: str) -> str:
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").isoformat()


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_INFO = re.compile(
    r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?)\] \[info\] (.*)$", re.M
)
_BARS = {
    "superk_s": "Compute SuperK",
    "count_s": "Count partitions",
    "merge_s": "Merge partitions",
}
_ELAPSED = r"\[((?:\d+[hms]:?)+)\]"
_DONE = re.compile(r"Done in ((?:\d+[hms])+) - Peak RSS -> ([\d.]+) MB")


def _seconds(text: str) -> int:
    """Seconds of a kmtricks duration such as ``05s``, ``02m:03s`` or ``1h02m03s``."""
    unit = {"h": 3600, "m": 60, "s": 1}
    return sum(int(n) * unit[u] for n, u in re.findall(r"(\d+)([hms])", text))


def kmtricks_steps(text: str) -> dict:
    """Step times (seconds) of a ``kmtricks pipeline`` run, from its output.

    ``config_s`` is timed by the log stamps, ``superk_s``, ``count_s`` and
    ``merge_s`` are the last elapsed time of their progress bars, ``total_s`` and
    ``peak_rss_mb`` come from the final ``Done in`` line. SuperK and Count run at
    the same time, so ``repart_s`` is what is left of the total. Never raises: a
    partial output gives only the fields it has.
    """
    text = _ANSI.sub("", text.replace("\r", "\n"))
    steps: dict = {}
    stamps = {}
    for stamp, msg in _INFO.findall(text):
        for key, start in (
            ("config", "Compute configuration"),
            ("repart", "Compute minimizer"),
        ):
            if msg.startswith(start) and key not in stamps:
                fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in stamp else "%Y-%m-%d %H:%M:%S"
                stamps[key] = datetime.strptime(stamp, fmt)
    if "config" in stamps and "repart" in stamps:
        steps["config_s"] = round(
            (stamps["repart"] - stamps["config"]).total_seconds(), 1
        )
    for key, label in _BARS.items():
        found = re.findall(re.escape(label) + r"\s*\[[=> ]*\] " + _ELAPSED, text)
        if found:
            steps[key] = _seconds(found[-1])
    if m := _DONE.search(text):
        steps["total_s"] = _seconds(m.group(1))
        steps["peak_rss_mb"] = float(m.group(2))
    if all(k in steps for k in ("total_s", "superk_s", "count_s", "merge_s")):
        rest = steps["total_s"] - steps.get("config_s", 0)
        rest -= max(steps["superk_s"], steps["count_s"]) + steps["merge_s"]
        steps["repart_s"] = round(max(0.0, rest), 1)
    if steps:
        steps["superk_count_overlap"] = True
    return steps


def read_kmtricks_steps(path: str) -> dict:
    """``kmtricks_steps`` of the file ``path``; empty when it is missing."""
    try:
        with open(path, errors="replace") as f:
            return kmtricks_steps(f.read())
    except OSError:
        return {}
