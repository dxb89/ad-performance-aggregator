import csv
import psutil
from collections import defaultdict
import time
import heapq
import math
import logging

import os
os.environ["POLARS_MAX_THREADS"] = "2"

import polars as pl
# pl.Config.set_streaming_chunk_size(1)

logging.basicConfig(
    level=logging.INFO
)

logger = logging.getLogger(__name__)


def aggregate(input: str, output: str) -> None:
    agg = defaultdict(lambda: defaultdict(float))
    count: int = 0
    with open(input, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        id_i = header.index("campaign_id")
        impressions_i = header.index("impressions")
        clicks_i = header.index("clicks")
        spend_i = header.index("spend")
        conversions_i = header.index("conversions")

        for row in reader:
            count += 1
            agg[row[id_i]]["total_impressions"] += int(row[impressions_i])
            agg[row[id_i]]["total_clicks"] += int(row[clicks_i])
            agg[row[id_i]]["total_spend"] += float(row[spend_i])
            agg[row[id_i]]["total_conversions"] += int(row[conversions_i])

    # logger.log(logging.INFO, f"num of campaigns: {len(agg)}, {count=}")

    for campaign_id in agg:
        total_impressions = agg[campaign_id]["total_impressions"]
        total_clicks = agg[campaign_id]["total_clicks"]
        total_spend = agg[campaign_id]["total_spend"]
        total_conversions = agg[campaign_id]["total_conversions"]

        if total_impressions > 0:
            agg[campaign_id]["CTR"] = total_clicks / total_impressions

        if total_conversions > 0:
            agg[campaign_id]["CPA"] = total_spend / total_conversions

    highest_CTR_top10 = heapq.nlargest(10, agg, key=lambda k: agg[k].get("CTR", -1))
    lowest_CPA_top10 = heapq.nsmallest(10, agg, key=lambda k: agg[k].get("CPA", math.inf))

    # logger.log(logging.INFO, f"{highest_CTR_top10=}")
    # logger.log(logging.INFO, f"{lowest_CPA_top10=}")

    mem = psutil.Process().memory_info().rss  # bytes
    logger.log(logging.INFO, f"mem usage: {mem / 1024**2:.1f} MiB")

    with open(f"{output}/top10_ctr.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "campaign_id",
            "total_impressions",
            "total_clicks",
            "total_spend",
            "total_conversions",
            "CTR",
            "CPA"])
        for campaign_id in highest_CTR_top10:
            writer.writerow([
                campaign_id,
                agg[campaign_id]["total_impressions"],
                agg[campaign_id]["total_clicks"],
                f"{agg[campaign_id]['total_spend']:.2f}",
                agg[campaign_id]["total_conversions"],
                f"{agg[campaign_id].get('CTR', None):.4f}",
                f"{agg[campaign_id].get('CPA', None):.2f}"])

    with open(f"{output}/top10_cpa.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "campaign_id",
            "total_impressions",
            "total_clicks",
            "total_spend",
            "total_conversions",
            "CTR",
            "CPA"])
        for campaign_id in lowest_CPA_top10:
            writer.writerow([
                campaign_id,
                agg[campaign_id]["total_impressions"],
                agg[campaign_id]["total_clicks"],
                f"{agg[campaign_id]['total_spend']:.2f}",
                agg[campaign_id]["total_conversions"],
                f"{agg[campaign_id].get('CTR', None):.4f}",
                f"{agg[campaign_id].get('CPA', None):.2f}"])


def aggregate_polars(input: str, output: str) -> None:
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
        .group_by("campaign_id")
        .agg(
            pl.col("impressions").sum().alias("total_impressions"),
            pl.col("clicks").sum().alias("total_clicks"),
            pl.col("spend").sum().alias("total_spend"),
            pl.col("conversions").sum().alias("total_conversions"),
        )
        .collect(engine="streaming")
    )
    # mem = psutil.Process().memory_info().rss  # bytes
    # logger.log(f"mem usage: {mem / 1024**2:.1f} MiB")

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

    highest_CTR_top10 = agg.drop_nulls("CTR").top_k(10, by="CTR")
    lowest_CPA_top10 = agg.drop_nulls("CPA").bottom_k(10, by="CPA")

    # Fixed decimals to match the original output (e.g. 19.30, not 19.3); only 10 rows, so map_elements is cheap.
    def fmt(col: str, decimals: int) -> pl.Expr:
        return pl.col(col).map_elements(lambda x: f"{x:.{decimals}f}", return_dtype=pl.String)

    rounded = [fmt("total_spend", 2), fmt("CTR", 4), fmt("CPA", 2)]

    highest_CTR_top10.sort("CTR", descending=True).with_columns(rounded).write_csv(f"{output}/top10_ctr.csv")
    lowest_CPA_top10.sort("CPA", descending=False).with_columns(rounded).write_csv(f"{output}/top10_cpa.csv")

    # logger.log(f"{highest_CTR_top10=}")
    # logger.log(f"{lowest_CPA_top10=}")

    mem = psutil.Process().memory_info().rss  # bytes
    logger.log(logging.INFO, f"mem usage: {mem / 1024**2:.1f} MiB")

    

def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Aggregate ad performance data by campaign.")
    parser.add_argument("--input", required=True, help="Path to input CSV file")
    parser.add_argument("--output", required=True, help="Directory for result CSVs")
    args = parser.parse_args()

    os.makedirs(args.output, exist_ok=True)

    t1 = time.time()
    aggregate_polars(args.input, args.output)
    logger.info(f"Running time: {time.time() - t1:.1f} s")


if __name__ == "__main__":
    main()
