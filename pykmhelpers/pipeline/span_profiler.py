"""Analyse a JSONL sample index and produce a Bloom-filter span distribution."""

import json
import logging
import os
from typing import Callable, Optional

import yaml

import pykmhelpers.pipeline.span_analyzer
from pykmhelpers.core.bloom_filter import SpanManager
from pykmhelpers.core.byte import ByteCounter, SizeFormat
from pykmhelpers.core.constants import (
    AUTO_GROUP_MAX,
    AUTO_GROUP_MIN_GAIN,
    AUTO_GROUP_SAMPLES,
)
from pykmhelpers.core.log import Log

logger = logging.getLogger(__name__)


# Grouping methods of `profile`/`design` (--grouping), the first is the default
GROUPINGS = ("pareto", "balanced")


class SpanProfiler:
    """Read a JSONL sample index and write a Bloom-filter span distribution.

    Reads the header line for ``k`` (and optionally ``false_positive_rate``),
    then iterates over sample entries to assign each to a Bloom-filter span
    based on its k-mer count.  Outputs a ``baseline.csv`` and, when
    the plot module is available, a ``profile.yaml`` alongside the
    ``groups.png`` analysis plot.

    Args:
        input_file:          Path to the JSONL sample index (produced by ``list``).
        output_dir:          Directory where output files are written.
        false_positive_rate: Bloom filter false-positive rate (default 0.25).
        n_groups:            Number of storage-balanced span groups. 0 (default)
                             chooses it, see ``SpanAnalyzer.auto_groups``.
        auto_group_samples:  With ``n_groups=0``, about one group per this many
                             samples.
        auto_group_max:      With ``n_groups=0``, the most groups chosen.
        auto_group_min_gain: With ``n_groups=0``, the storage fraction a group
                             must save to be added.
        auto_group_single_max: With ``n_groups=0``, one group when it takes at
                             most this many bytes (presence/absence); None or
                             0: no such size.
        no_grouping:         One group, no grouping strategy (``--no-grouping``).
        grouping:            ``pareto`` (default): the fastest grouping, in query
                             reads per k-mer, within ``storage_budget``
                             (``SpanAnalyzer.pareto_groups``); ``balanced``: the
                             ``n_groups`` storage-balanced groups of
                             ``SpanAnalyzer.compute_groups``.
        storage_budget:      With ``pareto``, the storage (bytes,
                             presence/absence) the grouping may take. 0
                             (default): that of the balanced grouping, so the
                             Pareto grouping is never larger and never slower.
        shard_cap:           ``span -> samples`` of one shard (0: unlimited),
                             for the read count of ``pareto``; None: one shard
                             per group.
    """

    def __init__(
        self,
        input_file: str,
        output_dir: str,
        false_positive_rate: float = 0.25,
        n_groups: int = 0,
        base: float = 2.0,
        auto_group_samples: int = AUTO_GROUP_SAMPLES,
        auto_group_max: int = AUTO_GROUP_MAX,
        auto_group_min_gain: float = AUTO_GROUP_MIN_GAIN,
        auto_group_single_max: int | None = None,
        no_grouping: bool = False,
        grouping: str = "pareto",
        storage_budget: int = 0,
        shard_cap: Optional[Callable[[int], int]] = None,
    ):
        if no_grouping and n_groups:
            raise ValueError("--no-grouping and -g N both set the groups: use one")
        self.input_file = input_file
        self.output_dir = output_dir
        self.false_positive_rate = false_positive_rate
        self.n_groups = n_groups
        self.base = base
        self.auto_group = {
            "samples": auto_group_samples,
            "max": auto_group_max,
            "min_gain": auto_group_min_gain,
            "single_max": auto_group_single_max or None,
        }
        self.no_grouping = no_grouping
        if grouping not in GROUPINGS:
            raise ValueError(f"Unknown grouping '{grouping}': {', '.join(GROUPINGS)}")
        self.grouping = grouping
        self.storage_budget = storage_budget
        self.shard_cap = shard_cap

    def run(self) -> None:
        with open(self.input_file) as f:
            try:
                header = json.loads(f.readline())
            except (json.JSONDecodeError, ValueError):
                raise ValueError(f"Could not parse header line: {self.input_file}")

            k = header.get("k")
            if not k:
                raise ValueError(f"Key 'k' not found or 0 in header: {self.input_file}")

            sm = SpanManager(p=self.false_positive_rate, b=self.base)
            spans: dict[int, int] = {}
            biggest_sample: tuple[str, int] = ("", 0)
            sample_count = 0

            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning(f"Could not parse entry: {line}")
                    continue

                name = entry.get("name")
                if not name:
                    continue

                sample_count += 1
                try:
                    logger.debug(f"Process {name}...")
                    kmer_count = entry.get("kmer_count", 0)
                    if kmer_count:
                        s = sm.dispatch(kmer_count)
                        spans[s] = spans.get(s, 0) + 1
                        if kmer_count > biggest_sample[1]:
                            biggest_sample = (name, kmer_count)
                    else:
                        logger.warning(f"{name}: no field 'kmer_count'... skip")
                except Exception as e:
                    Log.handle_exception(
                        logger,
                        e,
                        f"Could not process sample '{name}'",
                        level=logging.WARNING,
                    )

        if not spans:
            raise ValueError(
                f"No samples with k-mer counts found in: {self.input_file}"
            )

        os.makedirs(self.output_dir, exist_ok=True)
        distribution_file = os.path.join(self.output_dir, "baseline.csv")
        with open(distribution_file, "w") as f:
            f.write("span,bf_size,sample_count\n")
            for span_id, count in sorted(spans.items()):
                f.write(f"{span_id},{sm.get_bf_size(span_id)},{count}\n")

        baseline = sorted(spans.keys())

        sa = pykmhelpers.pipeline.span_analyzer.SpanAnalyzer(distribution_file)

        auto_group = None
        if self.no_grouping:
            n_groups = 1
            logger.info("No grouping: one group")
        elif self.n_groups == 0:
            g = self.auto_group
            single = sa.single_group_size()
            n_groups = sa.auto_groups(
                g["samples"], g["max"], g["min_gain"], g["single_max"]
            )
            # Recorded in profile.yaml, so the grouping can be reproduced
            auto_group = dict(g, single_size=single, groups=n_groups)
            if g["single_max"] and single <= g["single_max"]:
                logger.info(
                    f"Auto groups: 1 (one group takes {_size(single)}, "
                    f"at most {_size(g['single_max'])})"
                )
            else:
                logger.info(
                    f"Auto groups: {n_groups} ({sample_count} samples, "
                    f"start {sa.auto_group_start(g['samples'], g['max'])}, "
                    f"max {sa.auto_group_limit(g['max'])}, min gain {g['min_gain']:.0%})"
                )
        else:
            n_groups = min(self.n_groups, len(spans))

        grouping_info = None
        if self.grouping == "pareto" and not self.no_grouping and n_groups > 1:
            balanced = sum(sa.compute_groups(n_groups)[2])
            budget = self.storage_budget or balanced
            groups = sa.pareto_groups(budget, self.shard_cap)
            reads, storage = groups[4], sum(groups[2])
            # Recorded in profile.yaml, so the grouping can be reproduced
            grouping_info = {
                "method": "pareto",
                "storage_budget": budget,
                "balanced_groups": n_groups,
                "balanced_storage": balanced,
                "groups": len(groups[1]),
                "storage": storage,
                "reads_per_kmer": reads,
            }
            logger.info(
                f"Pareto grouping: {len(groups[1])} groups, {_size(storage)}, "
                f"{reads} reads per k-mer (budget {_size(budget)}; "
                f"{n_groups} balanced groups: {_size(balanced)})"
            )
            sa.plot(groups=groups)
        else:
            sa.plot(n_groups=n_groups)

        with open(os.path.join(self.output_dir, "profile.yaml"), "w") as f:
            yaml.dump(
                {
                    "false_positive_rate": self.false_positive_rate,
                    "span_base": self.base,
                    "sample_count": sample_count,
                    "biggest_sample": str(biggest_sample),
                    "max_kmer_count": sm.max_kmer_count(baseline[-1]),
                    **({"auto_group": auto_group} if auto_group else {}),
                    **({"grouping": "none"} if self.no_grouping else {}),
                    **({"grouping": grouping_info} if grouping_info else {}),
                    "default_profile": sa.default_profile or "baseline",
                    "profiles": sa.serialize_profiles(),
                },
                f,
                default_flow_style=False,
                sort_keys=False,
            )


def _size(n_bytes: int) -> str:
    return str(ByteCounter.auto(int(n_bytes), SizeFormat.BYTE))
