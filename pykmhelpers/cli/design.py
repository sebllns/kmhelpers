"""Scan a directory, profile k-mer spans, and compose index definition files."""

import datetime
import logging
import os
import shutil

import click

from pykmhelpers.cli.shared import (
    abundance_bits_option,
    auto_group_options,
    confirm,
    grouping_options,
    kmer_ratio_option,
    no_copy_list_option,
    no_grouping_option,
    parse_max_samples,
    parse_shard_rule,
    parse_shard_size,
    sharding_options,
)
from pykmhelpers.core.byte import ByteCounter
from pykmhelpers.core.bloom_filter import SpanManager
from pykmhelpers.core.constants import (
    AUTO_GROUP_SINGLE_MAX,
    DEFAULT_PAIR_REGEX,
    SHARD_BUDGET,
)
from pykmhelpers.core.log import Log
from pykmhelpers.core.utils import Toolbox
from pykmhelpers.pipeline.composer import (
    check_new_session,
    describe_layout,
    SESSION_FILE,
    IndexComposer,
    layout_path,
    shard_samples_for,
)
from pykmhelpers.pipeline.sample_lister import SampleLister
from pykmhelpers.pipeline.span_profiler import SpanProfiler

logger = logging.getLogger(__name__)


@click.command(name="design")
@click.argument(
    "input",
    nargs=1,
    required=True,
    type=click.Path(exists=True),
)
@click.option(
    "--output-dir",
    "-o",
    required=True,
    type=click.Path(file_okay=False, dir_okay=True),
    help="📁  Output directory (DESIGN_DIR).",
)
@click.option(
    "--name",
    "-n",
    required=True,
    help="🏷️   Name of created index.",
)
@click.option(
    "--session",
    "-s",
    "session_id",
    required=False,
    default=lambda: datetime.datetime.now().strftime("%Y%m%d_%H%M%S"),
    show_default="current timestamp",
    help="🏷️   Session name: subdirectory of DESIGN_DIR/compose/NAME/ and tag appended to index names.",
)
@click.option(
    "--kmer-size",
    "-k",
    type=int,
    default=25,
    show_default=True,
    help="🧬  K-mer size used for counting.",
)
@click.option(
    "--data-type",
    "--dt",
    "data_type",
    type=click.Choice(["a", "assembled", "u", "unassembled"], case_sensitive=False),
    default="a",
    show_default=True,
    help="🧬  Data type: a/assembled (default) or u/unassembled (raw reads).",
)
@click.option(
    "--group",
    "-g",
    "n_groups",
    metavar="N_GROUPS",
    default=0,
    type=click.IntRange(min=0),
    show_default=True,
    help="⚙   Partition index into N storage-balanced groups and overlay the result on the plot. "
    "0 = auto: one group when the built index takes at most 4GB; else one group "
    "per 1000 samples, plus one while it saves at least 20% of the storage (at "
    "most 20; tuned with the KMHELPERS_AUTO_GROUP_* environment variables, see "
    "`profile --help`). See also --no-grouping.",
)
@click.option(
    "--base",
    "-b",
    type=click.FloatRange(min=1.0, min_open=True),
    default=1.1,
    show_default=True,
    help="⚙   Base for bucket boundaries. "
    "Use values like 1.1 or 2 to widen or narrow bucket granularity.",
)
@click.option(
    "--no-count",
    "--nc",
    "no_count",
    is_flag=True,
    default=False,
    show_default=True,
    help="🚩   Skip k-mer counting with ntcard.",
)
@click.option(
    "--leaf-grouping",
    "--lg",
    "leaf_grouping",
    is_flag=True,
    default=False,
    show_default=True,
    help="🚩  Group files by leaf folder; each leaf directory becomes one sample.",
)
@click.option(
    "--paired",
    "-p",
    "pair_regex",
    is_flag=False,
    flag_value=DEFAULT_PAIR_REGEX,
    default=None,
    metavar="[REGEX]",
    help="🚩  Group mate files (R1/R2) into one sample. The last match of REGEX "
    "(default: mate tokens like _R1, _1, .2) is removed from each file name, and "
    "files of a directory with the same result form one sample. "
    "Pass a custom REGEX as --paired=REGEX.",
)
@click.option(
    "--autorename",
    "-a",
    is_flag=True,
    default=False,
    show_default=True,
    help="🚩  Rename duplicate sample IDs by appending a numeric suffix instead of skipping.",
)
@click.option(
    "--ntcard-threads",
    "--ntt",
    "ntcard_threads",
    type=int,
    default=8,
    show_default=True,
    help="⚙️  Number of threads used by ntcard for k-mer counting.",
)
@click.option(
    "--false-positive-rate",
    "--fp",
    type=float,
    default=0.25,
    show_default=True,
    help="🎯  Bloom filter false-positive rate p. "
    "A higher rate reduces disk footprint; the findere algorithm compensates at "
    "query time by using (k+z)-mers, reducing the effective FP rate to p^z. "
    "See NOTE and RECOMMENDED above.",
)
@click.option(
    "--minim-size",
    "minim_size",
    type=click.IntRange(4, 15),
    default=None,
    help="⚙   Minimizer size, fixed for the life of the index: an update takes the "
    "layout's value. [default: 10 for a new index]",
)
@click.option(
    "--partition-count",
    "-P",
    type=int,
    default=0,
    show_default=True,
    hidden=True,
    help="💾  Fix the number of partitions of every shard for the life of the index: "
    "it is inherited by every later session and no longer adapted to the system "
    "limits of plan/build. 0 (default) lets the first plan of each shard size it "
    "from the limits; fix it for deep raw reads, whose build memory the "
    "automatic sizing underestimates.",
)
@abundance_bits_option
@auto_group_options(hidden=True)
@no_grouping_option
@grouping_options
@click.option(
    "--redesign",
    is_flag=True,
    help="🚩  Design the index again: remove its previous design "
    "(DESIGN_DIR/compose/NAME/ and DESIGN_DIR/profile/) first. Without it, an "
    "existing layout is reused (an update). An index built from the previous "
    "design cannot be updated with the new one: build into a new BUILD_DIR.",
)
@sharding_options
@no_copy_list_option
@kmer_ratio_option
@click.pass_context
def design(
    ctx,
    input,
    output_dir,
    name,
    session_id,
    kmer_size,
    data_type,
    no_count,
    leaf_grouping,
    pair_regex,
    autorename,
    ntcard_threads,
    n_groups,
    false_positive_rate,
    base,
    partition_count,
    minim_size,
    bitw,
    shard_budget,
    shard_budget_bytes,
    shard_max_samples,
    no_copy_list,
    kmer_ratio,
    auto_group_samples,
    auto_group_max,
    auto_group_min_gain,
    auto_group_single_max,
    no_grouping,
    grouping,
    storage_budget,
    redesign,
):
    """Scan a directory, profile k-mer spans, and compose index definition files.

    Runs the pipeline [list → profile → compose] in a single command.
    INPUT can be a directory (scanned recursively), a plain-text / YAML sample
    list, or an existing JSONL sample index (in which case the 'list' step is
    skipped and INPUT is used as-is).

    \b
    Input:  directory to scan, a plain-text / YAML sample list, or a JSONL sample index
    Output: DESIGN_DIR, the INPUT of build/plan/apply (-s SESSION, default: the
            last one); the session is DESIGN_DIR/compose/NAME/SESSION/index.yaml
    Intermediate: DESIGN_DIR/list/ (JSONL, read by the session's shards), DESIGN_DIR/profile/ (profile.yaml, groups.png),
                  DESIGN_DIR/compose/NAME/layout.yaml

    \b
    Steps:
      1. list    - scan INPUT, count k-mers, write JSONL output file to DESIGN_DIR/list/
                   (skipped if INPUT is already a JSONL sample index)
      2. profile - compute Bloom-filter span distribution, write profile.yaml to DESIGN_DIR/profile/
      3. compose - write the session (index.yaml, shards/) to DESIGN_DIR/compose/NAME/SESSION/

    \b
    ► NOTE: At query time, the effective FP rate is reduced to p^z, where p is
      the build-time rate (--fp) and z is a query-time parameter.
    ► RECOMMENDED: build with p=0.25, query with z=6 (effective FP rate: 0.25^6 ≈ 0.024%).

    Examples:

    \b
    # Design then build
    kmhelpers design /data/sequences -o coli_db -n coli -s initial
    kmhelpers build coli_db/compose/coli/initial/coli.yaml -o coli_build
    """

    is_assembled = data_type.lower() in ("a", "assembled")
    if no_grouping and n_groups:
        raise click.UsageError("--no-grouping and -g N both set the groups: use one")
    shard_budget, shard_size = parse_shard_rule(shard_budget, shard_budget_bytes)
    max_samples = parse_max_samples(shard_max_samples)
    input_dir = input if os.path.isdir(input) else None
    input_list = input if os.path.isfile(input) else None
    input_is_jsonl = input_list is not None and input.lower().endswith(".jsonl")

    list_dir = os.path.join(output_dir, "list")
    profile_dir = os.path.join(output_dir, "profile")
    compose_dir = os.path.join(output_dir, "compose")
    dirs_to_make = (
        (profile_dir, compose_dir)
        if input_is_jsonl
        else (list_dir, profile_dir, compose_dir)
    )
    for d in dirs_to_make:
        os.makedirs(d, exist_ok=True)

    jsonl_path = (
        Toolbox.get_canonical_path(input)
        if input_is_jsonl
        else os.path.join(list_dir, f"samples_{session_id}.jsonl")
    )
    profiles_file = os.path.join(profile_dir, "profile.yaml")
    auto_layout = layout_path(compose_dir, name)

    if redesign:
        # the list stays: its counts are reused
        for d in (os.path.join(compose_dir, name), profile_dir):
            if os.path.isdir(d):
                logger.info(f"--redesign: removing {d}")
                shutil.rmtree(d)
        os.makedirs(profile_dir, exist_ok=True)
        logger.warning(
            f"An index built from the previous design of '{name}' cannot be updated "
            "with this one: build it into a new BUILD_DIR"
        )
    elif os.path.isfile(auto_layout):
        try:
            check_new_session(auto_layout, session_id)
        except ValueError as e:
            raise click.ClickException(str(e))
        logger.warning(
            f"Layout of '{name}' found ({describe_layout(auto_layout)}): session "
            f"'{session_id}' is added to it, its groups and shards are kept (-g, -b, "
            "--sb, --ab... not used). To design the index again: --redesign"
        )

    session_file = os.path.join(compose_dir, name, session_id, f"{SESSION_FILE}.yaml")

    if os.path.isfile(session_file) and not confirm(
        ctx, f"Session file already exists at {session_file}. Overwrite it?"
    ):
        raise click.Abort()

    if input_is_jsonl:
        logger.debug(
            f"Input is already a JSONL sample index, skipping 'list': {jsonl_path}"
        )
    else:
        try:
            SampleLister(
                output_file=jsonl_path,
                input_dir=input_dir,
                input_list=input_list,
                kmer_size=kmer_size,
                is_assembled=is_assembled,
                do_count=not no_count,
                do_grouping=leaf_grouping,
                pair_regex=pair_regex,
                autorename=autorename,
                ntcard_threads=ntcard_threads,
            ).run()
            logger.info("SUCCESS ('list')")
        except (FileNotFoundError, NotADirectoryError, ValueError) as e:
            raise click.ClickException(f"FAILED ('list'): {e}")
        except Exception as e:
            Log.handle_exception(logger, e, "FAILED ('list')")
            raise

    layout_file = None
    if os.path.isfile(auto_layout):
        layout_file = auto_layout
        profiles_file = None
        logger.info("Found existing layout file, updating existing index")
    else:
        # The size is of the built index: profile compares presence/absence sizes
        single_max = (
            AUTO_GROUP_SINGLE_MAX if auto_group_single_max is None else auto_group_single_max
        )
        single_max = single_max // max(bitw or 1, 1) if single_max else None
        try:
            SpanProfiler(
                input_file=Toolbox.get_canonical_path(jsonl_path),
                output_dir=profile_dir,
                false_positive_rate=false_positive_rate,
                n_groups=n_groups,
                base=base,
                auto_group_samples=auto_group_samples,
                auto_group_max=auto_group_max,
                auto_group_min_gain=auto_group_min_gain,
                auto_group_single_max=single_max,
                no_grouping=no_grouping,
                grouping=grouping,
                storage_budget=parse_shard_size(storage_budget),
                shard_cap=_shard_cap(
                    false_positive_rate,
                    base,
                    SHARD_BUDGET if shard_budget is None else shard_budget,
                    shard_size,
                    max_samples or 0,
                    bitw or 0,
                ),
            ).run()
            logger.info("SUCCESS ('profile')")
        except (FileNotFoundError, ValueError) as e:
            raise click.ClickException(f"FAILED ('profile'): {e}")
        except Exception as e:
            Log.handle_exception(logger, e, "FAILED ('profile')")
            raise

    try:
        IndexComposer(
            profiles_file=profiles_file,
            layout_file=layout_file,
            selected_profile=None,
            name=name,
            no_merge=False,
            shard_size=shard_size,
            partition_count=partition_count,
            minim_size=minim_size,
            bitw=bitw,
            shard_budget=shard_budget,
            shard_max_samples=max_samples,
            # a list written by design is per session and never rewritten
            copy_list=input_is_jsonl and not no_copy_list,
            kmer_ratio=kmer_ratio,
        ).run(
            input_file=jsonl_path,
            output_dir=compose_dir,
            run_id=session_id,
        )
        logger.info("SUCCESS ('compose')")
        logger.info(
            f"Next step: kmhelpers build {output_dir} -o BUILD_DIR -s {session_id}"
        )
    except Exception as e:
        Log.handle_exception(logger, e, "FAILED ('compose')")
        raise click.ClickException("FAILED ('compose')")
        raise


def _shard_cap(fp: float, base: float, budget: int, size: int, max_samples: int, bitw: int):
    """``span -> samples`` of one shard under the shard rule of this design,
    for the read count of the Pareto grouping."""
    sm = SpanManager(p=fp, b=base)

    def cap(span: int) -> int:
        return shard_samples_for(
            span, sm.get_bf_size(span), base, budget, size, max_samples, bitw
        )

    return cap
