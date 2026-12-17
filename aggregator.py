import argparse
import csv
import heapq
import io
import logging
import math
import os
import sys
import time
from dataclasses import dataclass
from collections.abc import Iterable, Iterator

# Read by Polars when it is first imported (lazily, in aggregate_polars, so the
# Python engines do not pay the ~57 MiB cost of loading it).
os.environ.setdefault("POLARS_MAX_THREADS", "2")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOP_N = 10
REQUIRED_COLUMNS = ("campaign_id", "impressions", "clicks", "spend", "conversions")
OUTPUT_COLUMNS = (
    "campaign_id", "total_impressions", "total_clicks", "total_spend",
    "total_conversions", "CTR", "CPA",
)
# Bytes of CSV handed to Polars at a time. Smaller uses less memory but runs slower:
# on the 1 GB file, 4 MiB gave ~140 MiB peak in ~3.5 s (vs ~390 MiB for one streaming scan).
POLARS_PIECE_BYTES = 4 * 1024 * 1024


def _line_blocks(f: io.BufferedReader, size: int) -> Iterator[bytes]:
    """Yield blocks of about `size` bytes from `f`, each ending on a line break.

    shortcut: a line break inside a quoted field can be cut at a block boundary.
    """
    rest = b""
    while block := f.read(size):
        block = rest + block
        cut = block.rfind(b"\n") + 1
        if cut == 0:  # one line longer than `size`: keep reading
            rest = block
            continue
        yield block[:cut]
        rest = block[cut:]
    if rest:
        yield rest


def aggregate_polars(input: str, output: str) -> None:
    """Polars engine: parses the file in 4 MiB pieces and sums each piece, so memory stays bounded."""
    import polars as pl

    schema = {
        "campaign_id": pl.String,
        "impressions": pl.Int64,
        "clicks": pl.Int64,
        "spend": pl.Float64,
        "conversions": pl.Int64,
    }

    def summarize(csv_bytes: bytes) -> "pl.DataFrame":
        return (
            pl.read_csv(io.BytesIO(csv_bytes), columns=list(REQUIRED_COLUMNS), schema_overrides=schema)
            # Match the Python engines: trim IDs and drop rows without one.
            .with_columns(pl.col("campaign_id").str.strip_chars())
            .filter(pl.col("campaign_id").is_not_null() & (pl.col("campaign_id") != ""))
            .group_by("campaign_id")
            .agg(pl.col(c).sum().alias(f"total_{c}") for c in REQUIRED_COLUMNS[1:])
        )

    try:
        with open(input, "rb") as f:
            header = f.readline()
            # The header alone gives an empty frame with the right columns, and checks they exist.
            agg = summarize(header)
            # Merge each piece into the running total right away, so memory holds one row per
            # campaign, not one per campaign per piece.
            for block in _line_blocks(f, POLARS_PIECE_BYTES):
                agg = pl.concat([agg, summarize(header + block)]).group_by("campaign_id").agg(pl.col("^total_.*$").sum())
    except pl.exceptions.PolarsError as e:
        # Surface malformed input like the Python engines do, so main() reports it without a traceback.
        raise ValueError(f"{input}: {e}") from e

    agg = agg.with_columns(
        pl.when(pl.col("total_impressions") > 0)
        .then(pl.col("total_clicks") / pl.col("total_impressions"))
        .otherwise(None)
        .alias("CTR")
    )
    agg = agg.with_columns(
        pl.when(pl.col("total_conversions") > 0)
        .then(pl.col("total_spend") / pl.col("total_conversions"))
        .otherwise(None)
        .alias("CPA")
    )

    highest_CTR_top10 = agg.drop_nulls("CTR").top_k(TOP_N, by="CTR")
    lowest_CPA_top10 = agg.drop_nulls("CPA").bottom_k(TOP_N, by="CPA")

    # Fixed decimals (e.g. 19.30, not 19.3); only 10 rows, so map_elements is cheap.
    def fmt(col: str, decimals: int) -> pl.Expr:
        return pl.col(col).map_elements(lambda x: f"{x:.{decimals}f}", return_dtype=pl.String)

    rounded = [fmt("total_spend", 2), fmt("CTR", 4), fmt("CPA", 2)]

    highest_CTR_top10.sort("CTR", descending=True).with_columns(rounded).write_csv(f"{output}/top10_ctr.csv")
    lowest_CPA_top10.sort("CPA", descending=False).with_columns(rounded).write_csv(f"{output}/top10_cpa.csv")


@dataclass(slots=True)
class CampaignStats:
    impressions: int = 0
    clicks: int = 0
    spend: float = 0.0
    conversions: int = 0

    def add(self, impressions: int, clicks: int, spend: float, conversions: int) -> None:
        self.impressions += impressions
        self.clicks += clicks
        self.spend += spend
        self.conversions += conversions

    @property
    def ctr(self) -> float | None:
        return self.clicks / self.impressions if self.impressions > 0 else None

    @property
    def cpa(self) -> float | None:
        return self.spend / self.conversions if self.conversions > 0 else None


def column_indices(header: list[str], path: str) -> tuple[int, ...]:
    """Positions of REQUIRED_COLUMNS in the header; raises if any is missing."""
    header = [name.strip() for name in header]
    missing = [col for col in REQUIRED_COLUMNS if col not in header]
    if missing:
        raise ValueError(f"{path} is missing required columns: {', '.join(missing)}")
    return tuple(header.index(c) for c in REQUIRED_COLUMNS)


def accumulate(rows: Iterable[list[str]], indices: tuple[int, ...], stats: dict[str, CampaignStats]) -> int:
    """Add each row's metrics to `stats`; return how many rows were skipped as invalid.

    A row is invalid if it is blank, too short, has an empty campaign_id or a
    non-numeric (or non-finite) value, so one bad line does not abort a large file.
    """
    id_i, impressions_i, clicks_i, spend_i, conversions_i = indices
    min_len = max(indices) + 1
    skipped = 0

    for row in rows:
        campaign_id = row[id_i].strip() if len(row) >= min_len else ""
        if not campaign_id:
            skipped += 1
            continue
        try:
            impressions = int(row[impressions_i])
            clicks = int(row[clicks_i])
            spend = float(row[spend_i])
            conversions = int(row[conversions_i])
        except ValueError:
            skipped += 1
            continue
        if not math.isfinite(spend):  # float() accepts "nan" and "inf"
            skipped += 1
            continue

        campaign = stats.get(campaign_id)
        if campaign is None:
            campaign = stats[campaign_id] = CampaignStats()
        campaign.add(impressions, clicks, spend, conversions)

    return skipped


def _log_skipped(skipped: int, path: str) -> None:
    if skipped:
        logger.warning(f"Skipped {skipped} invalid row(s) in {path}")


def read_campaign_stats(path: str) -> dict[str, CampaignStats]:
    """Stream the CSV row by row in one process and sum the metrics per campaign."""
    stats: dict[str, CampaignStats] = {}
    # utf-8-sig strips a byte-order mark, which would otherwise corrupt the first header name.
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"{path} is empty")
        skipped = accumulate(reader, column_indices(header, path), stats)
    _log_skipped(skipped, path)
    return stats


def _split_lines(lines: Iterable[bytes]) -> Iterator[list[str]]:
    """Split CSV lines into fields: a plain split for most lines, the csv module for quoted ones."""
    for line in lines:
        text = line.decode("utf-8")
        if '"' in text:
            yield next(csv.reader([text]), [])
        else:
            yield text.rstrip("\r\n").split(",")


def _read_range(path: str, start: int, end: int, indices: tuple[int, ...]) -> tuple[dict[str, CampaignStats], int]:
    """Worker: sum every line that starts at a byte offset in [start, end)."""
    stats: dict[str, CampaignStats] = {}

    def lines() -> Iterator[bytes]:
        with open(path, "rb") as f:
            # Step back one byte and finish that line: if `start` is mid-line, the
            # previous range owns the line; if it is a line start, this skips nothing.
            f.seek(start - 1)
            pos = start - 1 + len(f.readline())
            while pos < end:
                line = f.readline()
                if not line:
                    return
                pos += len(line)
                yield line

    skipped = accumulate(_split_lines(lines()), indices, stats)
    return stats, skipped


def usable_cpus() -> int:
    """CPUs this process may run on: respects taskset / docker --cpuset-cpus, unlike os.cpu_count()."""
    if hasattr(os, "sched_getaffinity"):  # Linux
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def read_campaign_stats_parallel(path: str, workers: int | None = None) -> dict[str, CampaignStats]:
    """Split the file into one byte range per worker, sum each range in its own process, then merge.

    shortcut: a line break inside a quoted field can be cut at a range boundary.
    """
    # Imported here so the single-process engine does not pay ~3 MiB for them.
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    workers = workers or usable_cpus()
    with open(path, "rb") as f:
        header_line = f.readline()
    if not header_line:
        raise ValueError(f"{path} is empty")
    header = next(csv.reader([header_line.decode("utf-8-sig")]))
    indices = column_indices(header, path)

    body_start, size = len(header_line), os.path.getsize(path)
    bounds = [body_start + (size - body_start) * i // workers for i in range(workers + 1)]

    stats: dict[str, CampaignStats] = {}
    skipped = 0
    # forkserver starts workers from a clean process: plain fork can deadlock if this one has
    # threads (e.g. Polars loaded). Not available on Windows, which uses spawn by default.
    context = multiprocessing.get_context("forkserver") if "forkserver" in multiprocessing.get_all_start_methods() else None
    with ProcessPoolExecutor(workers, mp_context=context) as pool:
        futures = [pool.submit(_read_range, path, a, b, indices) for a, b in zip(bounds, bounds[1:]) if a < b]
        for future in futures:
            part, part_skipped = future.result()
            skipped += part_skipped
            for campaign_id, s in part.items():
                stats.setdefault(campaign_id, CampaignStats()).add(s.impressions, s.clicks, s.spend, s.conversions)
    _log_skipped(skipped, path)
    return stats


def top_by_ctr(stats: dict[str, CampaignStats], n: int = TOP_N) -> list[str]:
    """Campaigns with the highest CTR; ties broken by campaign_id. Campaigns without a CTR are excluded."""
    eligible = (cid for cid, s in stats.items() if s.ctr is not None)
    return heapq.nsmallest(n, eligible, key=lambda cid: (-stats[cid].ctr, cid))


def top_by_cpa(stats: dict[str, CampaignStats], n: int = TOP_N) -> list[str]:
    """Campaigns with the lowest CPA; ties broken by campaign_id. Campaigns without a CPA are excluded."""
    eligible = (cid for cid, s in stats.items() if s.cpa is not None)
    return heapq.nsmallest(n, eligible, key=lambda cid: (stats[cid].cpa, cid))


def _fmt(value: float | None, decimals: int) -> str:
    return "" if value is None else f"{value:.{decimals}f}"


def write_report(path: str, stats: dict[str, CampaignStats], campaign_ids: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(OUTPUT_COLUMNS)
        for cid in campaign_ids:
            s = stats[cid]
            writer.writerow([
                cid, s.impressions, s.clicks, _fmt(s.spend, 2), s.conversions,
                _fmt(s.ctr, 4), _fmt(s.cpa, 2),
            ])


def write_reports(stats: dict[str, CampaignStats], output: str) -> None:
    write_report(os.path.join(output, "top10_ctr.csv"), stats, top_by_ctr(stats))
    write_report(os.path.join(output, "top10_cpa.csv"), stats, top_by_cpa(stats))


def aggregate(input: str, output: str) -> None:
    """Python engine (default): one process, streams the file; memory depends only on the number of campaigns."""
    write_reports(read_campaign_stats(input), output)


def aggregate_parallel(input: str, output: str, workers: int | None = None) -> None:
    """Python engine on several processes (default: one per usable CPU): ~4x faster on 6 cores, more memory."""
    write_reports(read_campaign_stats_parallel(input, workers), output)


ENGINES = {"python": aggregate, "python-parallel": aggregate_parallel, "polars": aggregate_polars}


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {n}")
    return n


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate ad performance data by campaign.")
    parser.add_argument("--input", required=True, help="Path to input CSV file")
    parser.add_argument("--output", required=True, help="Directory for result CSVs")
    parser.add_argument(
        "--engine", choices=ENGINES, default="python",
        help="python: lowest memory (default); python-parallel: several processes, ~4x faster; polars: fastest, most memory",
    )
    parser.add_argument(
        "--workers", type=positive_int, metavar="N",
        help="Number of worker processes for python-parallel (default: number of usable CPUs)",
    )
    args = parser.parse_args()
    if args.workers is not None and args.engine != "python-parallel":
        parser.error("--workers only applies to --engine python-parallel")

    start = time.time()
    try:
        os.makedirs(args.output, exist_ok=True)
        if args.engine == "python-parallel":
            aggregate_parallel(args.input, args.output, args.workers)
        else:
            ENGINES[args.engine](args.input, args.output)
    except (OSError, ValueError, csv.Error) as e:
        logger.error(e)
        sys.exit(1)

    logger.info(f"Running time: {time.time() - start:.1f} s")
    log_peak_memory(
        " (main process only; workers not included, see benchmark.sh)" if args.engine == "python-parallel" else ""
    )


def log_peak_memory(note: str = "") -> None:
    try:
        import resource  # Linux and macOS only
    except ImportError:
        return
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KiB on Linux, bytes on macOS
    logger.info(f"Peak memory: {peak / (1024**2 if sys.platform == 'darwin' else 1024):.1f} MiB{note}")


if __name__ == "__main__":
    main()
