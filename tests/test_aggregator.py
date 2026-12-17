import csv
import subprocess
import sys
from pathlib import Path

import pytest

from aggregator import aggregate_polars

HEADER = ["campaign_id", "date", "impressions", "clicks", "spend", "conversions"]
COLUMNS = ["campaign_id", "total_impressions", "total_clicks", "total_spend",
           "total_conversions", "CTR", "CPA"]


def write_input(path: Path, rows: list[list]) -> Path:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    return path


def read_output(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def run(tmp_path: Path, rows: list[list]) -> tuple[list[dict], list[dict]]:
    inp = write_input(tmp_path / "in.csv", rows)
    out = tmp_path / "out"
    out.mkdir()
    aggregate_polars(str(inp), str(out))
    return read_output(out / "top10_ctr.csv"), read_output(out / "top10_cpa.csv")


def test_sums_rows_per_campaign_and_computes_metrics(tmp_path):
    ctr, cpa = run(tmp_path, [
        ["CMP001", "2025-01-01", 1000, 50, 100.10, 5],
        ["CMP001", "2025-01-02", 1000, 30, 60.00, 3],
        ["CMP002", "2025-01-01", 2000, 20, 40.00, 4],
    ])

    assert list(ctr[0].keys()) == COLUMNS
    row = next(r for r in ctr if r["campaign_id"] == "CMP001")
    assert float(row["total_impressions"]) == 2000
    assert float(row["total_clicks"]) == 80
    assert row["total_spend"] == "160.10"
    assert float(row["total_conversions"]) == 8
    assert row["CTR"] == "0.0400"   # 80 / 2000
    assert row["CPA"] == "20.01"    # 160.10 / 8


def test_ctr_sorted_descending_and_cpa_sorted_ascending(tmp_path):
    ctr, cpa = run(tmp_path, [
        ["A", "2025-01-01", 1000, 10, 50, 1],   # CTR 0.01, CPA 50
        ["B", "2025-01-01", 1000, 30, 30, 3],   # CTR 0.03, CPA 10
        ["C", "2025-01-01", 1000, 20, 60, 2],   # CTR 0.02, CPA 30
    ])
    assert [r["campaign_id"] for r in ctr] == ["B", "C", "A"]
    assert [r["campaign_id"] for r in cpa] == ["B", "C", "A"]


def test_keeps_only_top_10(tmp_path):
    rows = [[f"CMP{i:03d}", "2025-01-01", 1000, i, 100, i] for i in range(1, 16)]
    ctr, cpa = run(tmp_path, rows)

    assert len(ctr) == 10
    assert len(cpa) == 10
    assert ctr[0]["campaign_id"] == "CMP015"  # most clicks -> highest CTR
    assert cpa[0]["campaign_id"] == "CMP015"  # most conversions -> lowest CPA
    assert "CMP001" not in {r["campaign_id"] for r in ctr + cpa}


def test_zero_conversions_excluded_from_cpa_but_kept_in_ctr(tmp_path):
    ctr, cpa = run(tmp_path, [
        ["A", "2025-01-01", 1000, 50, 100, 0],
        ["B", "2025-01-01", 1000, 10, 100, 2],
    ])
    assert [r["campaign_id"] for r in cpa] == ["B"]
    a = next(r for r in ctr if r["campaign_id"] == "A")
    assert a["CTR"] == "0.0500"
    assert a["CPA"] == ""


def test_zero_impressions_excluded_from_ctr(tmp_path):
    ctr, cpa = run(tmp_path, [
        ["A", "2025-01-01", 0, 0, 100, 4],
        ["B", "2025-01-01", 1000, 10, 100, 2],
    ])
    assert [r["campaign_id"] for r in ctr] == ["B"]
    assert {r["campaign_id"] for r in cpa} == {"A", "B"}


def test_cli_creates_output_dir(tmp_path):
    inp = write_input(tmp_path / "in.csv", [["A", "2025-01-01", 1000, 10, 50, 1]])
    out = tmp_path / "nested" / "results"

    script = Path(__file__).parent.parent / "aggregator.py"
    result = subprocess.run(
        [sys.executable, str(script), "--input", str(inp), "--output", str(out)],
        capture_output=True, text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (out / "top10_ctr.csv").exists()
    assert (out / "top10_cpa.csv").exists()


def test_cli_requires_arguments():
    script = Path(__file__).parent.parent / "aggregator.py"
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    assert result.returncode != 0
    assert "--input" in result.stderr
