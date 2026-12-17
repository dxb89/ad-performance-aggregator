import argparse
import csv
import heapq
import logging
import math
import os
import sys
import time
from dataclasses import dataclass

# Read by Polars when it is first imported (lazily, in aggregate_polars, so the
# pure-Python path does not pay the ~45 MiB cost of loading it).
os.environ.setdefault("POLARS_MAX_THREADS", "2")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOP_N = 10
REQUIRED_COLUMNS = ("campaign_id", "impressions", "clicks", "spend", "conversions")
OUTPUT_COLUMNS = (
    "campaign_id", "total_impressions", "total_clicks", "total_spend",
    "total_conversions", "CTR", "CPA",
)


def aggregate_polars(input: str, output: str) -> None:
    import polars as pl

    try:
        agg = (
            pl.scan_csv(
                input,
                low_memory=True,
                schema_overrides={
                    "campaign_id": pl.String,
                    "impressions": pl.Int64,
                    "clicks": pl.Int64,
                    "spend": pl.Float64,
                    "conversions": pl.Int64
                },
            )
            # Match the Python engine: trim IDs and drop rows without one.
            .with_columns(pl.col("campaign_id").str.strip_chars())
            .filter(pl.col("campaign_id").is_not_null() & (pl.col("campaign_id") != ""))
            .group_by("campaign_id")
            .agg(
                pl.col("impressions").sum().alias("total_impressions"),
                pl.col("clicks").sum().alias("total_clicks"),
                pl.col("spend").sum().alias("total_spend"),
                pl.col("conversions").sum().alias("total_conversions"),
            )
            .collect(engine="streaming")
        )
    except pl.exceptions.PolarsError as e:
        # Surface malformed input like the Python engine does, so main() reports it without a traceback.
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

    @property
    def ctr(self) -> float | None:
        return self.clicks / self.impressions if self.impressions > 0 else None

    @property
    def cpa(self) -> float | None:
        return self.spend / self.conversions if self.conversions > 0 else None


def read_campaign_stats(path: str) -> dict[str, CampaignStats]:
    """Stream the CSV row by row and sum the metrics per campaign.

    Rows that are blank, too short, have an empty campaign_id or a non-numeric
    (or non-finite) value are skipped and counted, so one bad line does not abort a large file.
    """
    stats: dict[str, CampaignStats] = {}
    skipped = 0

    # utf-8-sig strips a byte-order mark, which would otherwise corrupt the first header name.
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"{path} is empty")

        header = [name.strip() for name in header]
        missing = [col for col in REQUIRED_COLUMNS if col not in header]
        if missing:
            raise ValueError(f"{path} is missing required columns: {', '.join(missing)}")
        id_i, impressions_i, clicks_i, spend_i, conversions_i = (header.index(c) for c in REQUIRED_COLUMNS)
        min_len = max(id_i, impressions_i, clicks_i, spend_i, conversions_i) + 1

        for row in reader:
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
            campaign.impressions += impressions
            campaign.clicks += clicks
            campaign.spend += spend
            campaign.conversions += conversions

    if skipped:
        logger.warning(f"Skipped {skipped} invalid row(s) in {path}")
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


def aggregate(input: str, output: str) -> None:
    """Pure-Python aggregation: streams the file, so memory stays proportional to the number of campaigns."""
    stats = read_campaign_stats(input)
    write_report(os.path.join(output, "top10_ctr.csv"), stats, top_by_ctr(stats))
    write_report(os.path.join(output, "top10_cpa.csv"), stats, top_by_cpa(stats))


ENGINES = {"python": aggregate, "polars": aggregate_polars}


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate ad performance data by campaign.")
    parser.add_argument("--input", required=True, help="Path to input CSV file")
    parser.add_argument("--output", required=True, help="Directory for result CSVs")
    parser.add_argument(
        "--engine", choices=ENGINES, default="python",
        help="python: low memory (default); polars: much faster, more memory",
    )
    args = parser.parse_args()

    start = time.time()
    try:
        os.makedirs(args.output, exist_ok=True)
        ENGINES[args.engine](args.input, args.output)
    except (OSError, ValueError, csv.Error) as e:
        logger.error(e)
        sys.exit(1)

    logger.info(f"Running time: {time.time() - start:.1f} s")
    log_peak_memory()


def log_peak_memory() -> None:
    try:
        import resource  # Linux and macOS only
    except ImportError:
        return
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KiB on Linux, bytes on macOS
    logger.info(f"Peak memory: {peak / (1024**2 if sys.platform == 'darwin' else 1024):.1f} MiB")


if __name__ == "__main__":
    main()
