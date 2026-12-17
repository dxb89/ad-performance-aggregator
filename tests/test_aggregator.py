import csv
import logging
import random
import subprocess
import sys
from pathlib import Path

import pytest

import aggregator
from aggregator import (
    CampaignStats,
    aggregate,
    aggregate_parallel,
    aggregate_polars,
    read_campaign_stats,
    read_campaign_stats_parallel,
    top_by_cpa,
    top_by_ctr,
)

HEADER = ["campaign_id", "date", "impressions", "clicks", "spend", "conversions"]
COLUMNS = ["campaign_id", "total_impressions", "total_clicks", "total_spend",
           "total_conversions", "CTR", "CPA"]
SCRIPT = Path(__file__).parent.parent / "aggregator.py"


def write_input(path: Path, rows: list[list], header: list[str] = HEADER) -> Path:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def read_output(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def ids(rows: list[dict]) -> list[str]:
    return [r["campaign_id"] for r in rows]


def run_with(func, tmp_path: Path, input_path: Path) -> tuple[list[dict], list[dict]]:
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    func(str(input_path), str(out))
    return read_output(out / "top10_ctr.csv"), read_output(out / "top10_cpa.csv")


@pytest.fixture(
    params=[aggregate, aggregate_parallel, aggregate_polars],
    ids=["python", "python-parallel", "polars"],
)
def run(request, tmp_path):
    """Run one engine on the given rows; tests using this fixture run against every engine."""
    def _run(rows: list[list]) -> tuple[list[dict], list[dict]]:
        return run_with(request.param, tmp_path, write_input(tmp_path / "in.csv", rows))
    return _run


@pytest.fixture(params=[aggregate, aggregate_parallel], ids=["python", "python-parallel"])
def run_python(request, tmp_path):
    """Run a Python engine on a raw CSV string; tests using this fixture run against both."""
    def _run(text: str) -> tuple[list[dict], list[dict]]:
        path = tmp_path / "in.csv"
        path.write_text(text, encoding="utf-8")
        return run_with(request.param, tmp_path, path)
    return _run


# --- Behaviour shared by both implementations -------------------------------

def test_sums_rows_per_campaign_and_computes_metrics(run):
    ctr, cpa = run([
        ["CMP001", "2025-01-01", 1000, 50, 100.10, 5],
        ["CMP001", "2025-01-02", 1000, 30, 60.00, 3],
        ["CMP002", "2025-01-01", 2000, 20, 40.00, 4],
    ])

    assert list(ctr[0].keys()) == COLUMNS
    row = next(r for r in ctr if r["campaign_id"] == "CMP001")
    assert row == {
        "campaign_id": "CMP001",
        "total_impressions": "2000",
        "total_clicks": "80",
        "total_spend": "160.10",
        "total_conversions": "8",
        "CTR": "0.0400",  # 80 / 2000
        "CPA": "20.01",   # 160.10 / 8
    }


def test_ctr_sorted_descending_and_cpa_sorted_ascending(run):
    ctr, cpa = run([
        ["A", "2025-01-01", 1000, 10, 50, 1],   # CTR 0.01, CPA 50
        ["B", "2025-01-01", 1000, 30, 30, 3],   # CTR 0.03, CPA 10
        ["C", "2025-01-01", 1000, 20, 60, 2],   # CTR 0.02, CPA 30
    ])
    assert ids(ctr) == ["B", "C", "A"]
    assert ids(cpa) == ["B", "C", "A"]


def test_keeps_only_top_10(run):
    rows = [[f"CMP{i:03d}", "2025-01-01", 1000, i, 100, i] for i in range(1, 16)]
    ctr, cpa = run(rows)

    assert len(ctr) == 10
    assert len(cpa) == 10
    assert ctr[0]["campaign_id"] == "CMP015"  # most clicks -> highest CTR
    assert cpa[0]["campaign_id"] == "CMP015"  # most conversions -> lowest CPA
    assert "CMP001" not in set(ids(ctr + cpa))


def test_zero_conversions_excluded_from_cpa_but_kept_in_ctr(run):
    ctr, cpa = run([
        ["A", "2025-01-01", 1000, 50, 100, 0],
        ["B", "2025-01-01", 1000, 10, 100, 2],
    ])
    assert ids(cpa) == ["B"]
    a = next(r for r in ctr if r["campaign_id"] == "A")
    assert a["CTR"] == "0.0500"
    assert a["CPA"] == ""


def test_zero_impressions_excluded_from_ctr(run):
    ctr, cpa = run([
        ["A", "2025-01-01", 0, 0, 100, 4],
        ["B", "2025-01-01", 1000, 10, 100, 2],
    ])
    assert ids(ctr) == ["B"]
    a = next(r for r in cpa if r["campaign_id"] == "A")
    assert a["CTR"] == ""
    assert a["CPA"] == "25.00"


def test_fewer_than_10_eligible_campaigns_are_not_padded(run):
    rows = [[f"Z{i}", "2025-01-01", 0, 0, 10, 0] for i in range(12)]  # no CTR, no CPA
    rows.append(["A", "2025-01-01", 1000, 10, 50, 5])
    ctr, cpa = run(rows)
    assert ids(ctr) == ["A"]
    assert ids(cpa) == ["A"]


def test_empty_campaign_id_skipped_and_ids_trimmed(run):
    ctr, cpa = run([
        ["A", "2025-01-01", 1000, 10, 50, 5],
        [" A ", "2025-01-01", 1000, 10, 50, 5],
        ["", "2025-01-01", 1000, 500, 1, 1],    # would rank first if counted
        ["  ", "2025-01-01", 1000, 500, 1, 1],
    ])
    assert ids(ctr) == ["A"]
    assert ids(cpa) == ["A"]
    assert ctr[0]["total_impressions"] == "2000"


def test_header_only_writes_empty_reports(run):
    ctr, cpa = run([])
    assert ctr == []
    assert cpa == []


def random_rows(n: int, seed: int = 0) -> list[list]:
    rng = random.Random(seed)
    return [
        [rng.choice([f"CMP{rng.randrange(30):03d}", f"CMP,{rng.randrange(3)}"]),  # some IDs need quoting
         "2025-01-01", rng.randrange(0, 5000), rng.randrange(0, 200),
         round(rng.uniform(0, 500), 2), rng.randrange(0, 20)]
        for _ in range(n)
    ]


def test_engines_agree_on_random_data(tmp_path, monkeypatch):
    # Tiny Polars pieces, so the test crosses many piece boundaries.
    monkeypatch.setattr(aggregator, "POLARS_PIECE_BYTES", 997)
    inp = write_input(tmp_path / "in.csv", random_rows(2000))

    results = {}
    for func in (aggregate, aggregate_parallel, aggregate_polars):
        out = tmp_path / func.__name__
        out.mkdir()
        func(str(inp), str(out))
        results[func.__name__] = [read_output(out / n) for n in ("top10_ctr.csv", "top10_cpa.csv")]

    assert results["aggregate_parallel"] == results["aggregate"]
    assert results["aggregate_polars"] == results["aggregate"]


@pytest.mark.parametrize("workers", [1, 2, 3, 7, 50])
def test_parallel_ranges_count_every_row_once(tmp_path, workers):
    inp = write_input(tmp_path / "in.csv", random_rows(500, seed=1))
    parallel = read_campaign_stats_parallel(str(inp), workers=workers)
    single = read_campaign_stats(str(inp))

    assert parallel.keys() == single.keys()
    for cid, s in single.items():
        p = parallel[cid]
        assert (p.impressions, p.clicks, p.conversions) == (s.impressions, s.clicks, s.conversions)
        assert p.spend == pytest.approx(s.spend)  # summed in a different order, so the last bits can differ


# --- Pure-Python aggregate: input edge cases --------------------------------

def test_empty_file_raises(run_python):
    with pytest.raises(ValueError, match="empty"):
        run_python("")


def test_missing_columns_raises(run_python):
    with pytest.raises(ValueError, match="clicks, spend"):
        run_python("campaign_id,date,impressions,conversions\nA,2025-01-01,100,1\n")


def test_columns_in_any_order_with_extra_columns(run_python):
    ctr, _ = run_python(
        "spend,extra,conversions,campaign_id,clicks,impressions\n"
        "50,x,5,A,10,1000\n"
    )
    assert ctr[0]["campaign_id"] == "A"
    assert ctr[0]["total_spend"] == "50.00"
    assert ctr[0]["CPA"] == "10.00"


def test_utf8_bom_and_padded_header(run_python):
    ctr, _ = run_python(
        "\ufeffcampaign_id, date, impressions, clicks, spend, conversions\n"
        "A,2025-01-01,1000,10,50,5\n"
    )
    assert ids(ctr) == ["A"]


def test_invalid_rows_are_skipped_and_logged(run_python, caplog):
    text = (
        ",".join(HEADER) + "\n"
        "A,2025-01-01,1000,10,50,5\n"
        "\n"                                # blank line
        "A,2025-01-01,1000\n"               # too few fields
        ",2025-01-01,1000,10,50,5\n"        # empty campaign_id
        "A,2025-01-01,abc,10,50,5\n"        # non-numeric impressions
        "A,2025-01-01,1000,,50,5\n"         # empty clicks
        "A,2025-01-01,1000,10,nan,5\n"      # non-finite spend
        "A,2025-01-01,1000,10,inf,5\n"      # non-finite spend
        "A,2025-01-01,1000,10,50,1.5\n"     # fractional conversions
        "A,2025-01-01,1000,10,50,5\n"
    )
    with caplog.at_level(logging.WARNING):
        ctr, _ = run_python(text)

    assert ctr[0]["total_impressions"] == "2000"  # only the two valid rows
    assert ctr[0]["total_spend"] == "100.00"
    assert "Skipped 8 invalid row(s)" in caplog.text


def test_campaign_id_whitespace_is_trimmed(run_python):
    ctr, _ = run_python(
        ",".join(HEADER) + "\n"
        "A,2025-01-01,1000,10,50,5\n"
        " A ,2025-01-01,1000,10,50,5\n"
    )
    assert ids(ctr) == ["A"]
    assert ctr[0]["total_impressions"] == "2000"


def test_quoted_fields(run_python):
    ctr, _ = run_python(
        ",".join(HEADER) + "\n"
        '"CMP,1","2025-01-01","1000","10","50.5","5"\n'
    )
    assert ids(ctr) == ["CMP,1"]
    assert ctr[0]["total_spend"] == "50.50"


# --- Pure-Python helpers -----------------------------------------------------

def test_campaign_stats_metrics():
    assert CampaignStats(impressions=200, clicks=10, spend=30.0, conversions=3).ctr == 0.05
    assert CampaignStats(impressions=200, clicks=10, spend=30.0, conversions=3).cpa == 10.0
    assert CampaignStats().ctr is None
    assert CampaignStats().cpa is None


def test_ties_are_broken_by_campaign_id():
    stats = {cid: CampaignStats(1000, 10, 50.0, 5) for cid in ["C", "A", "B"]}
    assert top_by_ctr(stats) == ["A", "B", "C"]
    assert top_by_cpa(stats) == ["A", "B", "C"]


def test_top_n_limit():
    stats = {f"C{i:02d}": CampaignStats(1000, i, 100.0, i) for i in range(1, 21)}
    assert top_by_ctr(stats, n=3) == ["C20", "C19", "C18"]
    assert top_by_cpa(stats, n=3) == ["C20", "C19", "C18"]


def test_read_campaign_stats_totals(tmp_path):
    path = write_input(tmp_path / "in.csv", [
        ["A", "2025-01-01", 100, 5, 1.25, 1],
        ["A", "2025-01-02", 200, 7, 2.50, 2],
        ["B", "2025-01-01", 50, 1, 0.75, 0],
    ])
    stats = read_campaign_stats(str(path))
    assert stats["A"] == CampaignStats(impressions=300, clicks=12, spend=3.75, conversions=3)
    assert stats["B"] == CampaignStats(impressions=50, clicks=1, spend=0.75, conversions=0)


# --- CLI ---------------------------------------------------------------------

def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


@pytest.mark.parametrize("engine", ["python", "python-parallel", "polars"])
def test_cli_engines(tmp_path, engine):
    inp = write_input(tmp_path / "in.csv", [["A", "2025-01-01", 1000, 10, 50, 1]])
    result = run_cli("--input", str(inp), "--output", str(tmp_path / "out"), "--engine", engine)
    assert result.returncode == 0, result.stderr
    assert ids(read_output(tmp_path / "out" / "top10_ctr.csv")) == ["A"]


def test_cli_creates_output_dir(tmp_path):
    inp = write_input(tmp_path / "in.csv", [["A", "2025-01-01", 1000, 10, 50, 1]])
    out = tmp_path / "nested" / "results"

    result = run_cli("--input", str(inp), "--output", str(out))

    assert result.returncode == 0, result.stderr
    assert ids(read_output(out / "top10_ctr.csv")) == ["A"]
    assert ids(read_output(out / "top10_cpa.csv")) == ["A"]


def test_cli_requires_arguments():
    result = run_cli()
    assert result.returncode != 0
    assert "--input" in result.stderr


def test_cli_missing_input_file_fails_cleanly(tmp_path):
    result = run_cli("--input", str(tmp_path / "nope.csv"), "--output", str(tmp_path / "out"))
    assert result.returncode == 1
    assert "nope.csv" in result.stderr
    assert "Traceback" not in result.stderr


def test_cli_missing_columns_fails_cleanly(tmp_path):
    inp = tmp_path / "in.csv"
    inp.write_text("campaign_id,impressions\nA,100\n")
    result = run_cli("--input", str(inp), "--output", str(tmp_path / "out"))
    assert result.returncode == 1
    assert "missing required columns" in result.stderr
    assert "Traceback" not in result.stderr


def test_cli_polars_malformed_row_fails_cleanly(tmp_path):
    inp = tmp_path / "in.csv"
    inp.write_text(",".join(HEADER) + "\nA,2025-01-01,abc,10,50,5\n")
    result = run_cli("--input", str(inp), "--output", str(tmp_path / "out"), "--engine", "polars")
    assert result.returncode == 1
    assert "in.csv" in result.stderr
    assert "Traceback" not in result.stderr


def test_cli_runs_without_resource_module(tmp_path):
    """Windows has no `resource` module; the run must still succeed, just without the memory log."""
    inp = write_input(tmp_path / "in.csv", [["A", "2025-01-01", 1000, 10, 50, 1]])
    code = (
        "import sys; sys.modules['resource'] = None; "  # makes `import resource` raise ImportError
        f"sys.argv = ['aggregator.py', '--input', {str(inp)!r}, '--output', {str(tmp_path / 'out')!r}]; "
        f"sys.path.insert(0, {str(SCRIPT.parent)!r}); import aggregator; aggregator.main()"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "Peak memory" not in result.stderr
    assert ids(read_output(tmp_path / "out" / "top10_ctr.csv")) == ["A"]


def test_cli_workers_option(tmp_path):
    inp = write_input(tmp_path / "in.csv", random_rows(300))
    result = run_cli("--input", str(inp), "--output", str(tmp_path / "out"),
                     "--engine", "python-parallel", "--workers", "3")
    assert result.returncode == 0, result.stderr
    assert len(read_output(tmp_path / "out" / "top10_ctr.csv")) == 10
    if sys.platform != "win32":  # no memory log on Windows
        assert "workers not included" in result.stderr  # the log must not pass off the main process as the total


@pytest.mark.parametrize("args, message", [
    (["--engine", "python", "--workers", "2"], "only applies to --engine python-parallel"),
    (["--engine", "python-parallel", "--workers", "0"], "must be at least 1"),
    (["--engine", "python-parallel", "--workers", "two"], "invalid positive_int value"),
])
def test_cli_rejects_bad_workers(tmp_path, args, message):
    inp = write_input(tmp_path / "in.csv", [["A", "2025-01-01", 1000, 10, 50, 1]])
    result = run_cli("--input", str(inp), "--output", str(tmp_path / "out"), *args)
    assert result.returncode == 2
    assert message in result.stderr


def test_usable_cpus_respects_affinity(monkeypatch):
    monkeypatch.setattr(aggregator.os, "sched_getaffinity", lambda pid: {0, 3}, raising=False)
    assert aggregator.usable_cpus() == 2
