# Ad Performance Aggregator

Aggregates a large ad performance CSV by `campaign_id` and writes two reports:

- `top10_ctr.csv`: the 10 campaigns with the highest CTR (`total_clicks / total_impressions`)
- `top10_cpa.csv`: the 10 campaigns with the lowest CPA (`total_spend / total_conversions`)

Campaigns with zero impressions are left out of the CTR ranking, and campaigns with zero conversions are left out of the CPA ranking.

There are three engines, chosen with `--engine`. On the 1 GB file:

| Engine | Time | Memory | How it works |
|---|---|---|---|
| `python` (default) | ~26 s | **~17 MiB** | Pure Python, one process, reads the file row by row |
| `python-parallel` | ~6.3 s | ~70 MiB | Same Python code, file split across several processes (6 here: one per CPU core) |
| `polars` | **~4.5 s** | ~140 MiB | Polars, fed the file in 4 MiB pieces |

The default is `python` because it uses the least memory.

See [Choosing an engine](#choosing-an-engine) for the trade-off.

## Input data

The input file is not committed to the repository. Put `ad_data.csv` in the project root (unzip `ad_data.csv.zip` if needed). It must have these columns:

```
campaign_id,date,impressions,clicks,spend,conversions
```

## Output

The program writes `top10_ctr.csv` and `top10_cpa.csv` to the output directory, creating it if it does not exist. Each file has these columns:

```
campaign_id,total_impressions,total_clicks,total_spend,total_conversions,CTR,CPA
```

CTR is rounded to 4 decimal places, and spend and CPA to 2. Campaigns with equal CTR or CPA are ordered by `campaign_id` (Python engines only).

The Python engines skip invalid rows (blank lines, missing fields, empty `campaign_id`, non-numeric or non-finite values) and log how many they skipped. An empty file or a missing required column stops the program with an error.

`python-parallel` and `polars` cut the file into pieces at line breaks. A line break *inside* a quoted field (`"two\nlines"`) could be cut in half, so use the default `python` engine for files that have them.

## Running locally

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

1. Install the dependencies. This creates `.venv/` from `uv.lock`:

   ```bash
   uv sync
   ```

2. Run the aggregator:

   ```bash
   uv run python aggregator.py --input ad_data.csv --output results/
   ```

   Add `--engine python-parallel` or `--engine polars` to trade memory for speed.

   `python-parallel` starts one worker process per CPU it may use. To choose the number, add `--workers N`; fewer workers use less memory (about 10 MiB each) and run slower:

   ```bash
   uv run python aggregator.py --input ad_data.csv --output results/ --engine python-parallel --workers 4
   ```

3. Optionally, run the tests:

   ```bash
   uv run pytest
   ```

## Running with Docker

Requires [Docker](https://docs.docker.com/get-docker/) and `make`; Python and uv are installed inside the image.

```bash
make run
```

This builds the image and runs the aggregator on `ad_data.csv`, writing the results to `./results/`. To use a different input file or output directory, pass paths relative to the project root:

```bash
make run INPUT=other_data.csv OUTPUT=other_results
```

To use another engine:

```bash
make run ENGINE=python-parallel
make run ENGINE=python-parallel WORKERS=4
make run ENGINE=polars
```

Other targets:

| Command | What it does |
|---|---|
| `make build` | Build the Docker image only |
| `make test` | Run the tests locally (needs uv) |
| `make benchmark` | Benchmark all engines locally and write `benchmark.log` (needs uv, Linux) |
| `make help` | List the targets |

### Without make

```bash
docker build -t ad-aggregator .
docker run --rm -v "$PWD:/data" ad-aggregator --input /data/ad_data.csv --output /data/results
```

The project directory is mounted at `/data`, and the arguments after the image name are passed to `aggregator.py` (add `--engine ...` there too).

With standard (rootful) Docker, files the container writes are owned by root. To have them owned by your user instead, add `--user "$(id -u):$(id -g)"` to `docker run`. Rootless Docker does not need this.

## Libraries

| Library | Purpose |
|---|---|
| Python standard library (`csv`, `heapq`, `dataclasses`, `concurrent.futures`, `resource`) | The Python engines: stream the CSV, sum per campaign, pick the top 10 with a heap. `concurrent.futures` runs the parallel workers; `resource` logs peak memory |
| [Polars](https://pola.rs/) | The `polars` engine: parses each piece of the file and sums it per campaign. Imported only when that engine is used |
| [pytest](https://pytest.org/) | Tests (dev dependency) |

## Performance

Measured on the 1 GB input file (`ad_data.csv`, 26.8 million rows), on an Intel Core i5-13420H (6 cores) with 30 GB RAM, Linux, 5 runs per engine. Times are wall clock, including Python startup.

| Engine | Processing time | Peak memory, largest process | Peak memory, all processes |
|---|---|---|---|
| `python` (default) | ~25.9 s (25.2–26.5 s) | ~16.8 MiB | ~13.8 MiB |
| `python-parallel` (6 workers) | ~6.3 s (5.9–6.6 s) | ~19.8 MiB | ~71 MiB |
| `polars` (4 MiB pieces, 2 threads) | ~4.5 s (4.3–4.6 s) | ~138 MiB (134–141 MiB) | ~134 MiB |

- *Largest process* is peak RSS from `/usr/bin/time`. It is the usual figure for a single process, but it misses the workers of `python-parallel`.
- *All processes* adds up the main process and its workers (PSS, sampled every 200 ms). PSS counts memory shared between processes, such as Python's own code, only once, so it is a little lower than RSS for single-process engines.

All engines produce identical output files.

The full log is in [`benchmark.log`](benchmark.log). To reproduce it:

```bash
./benchmark.sh ad_data.csv 5    # or: make benchmark
```

These runs had the file in the OS page cache. A first run that reads from disk will be slower, depending on disk speed. The machine also varies by about ±5% between sessions: the `python` engine measured 24.4 s in an earlier session.

## Choosing an engine

**Why the Python engine is slow but small.** It does all its work in the interpreter: for each of the 26.8 million rows it builds a list of strings, converts four of them with `int()`/`float()` and updates a dictionary entry. That per-row overhead is what costs 26 s. But it holds only the current row and one small record per campaign (50 campaigns in this file), so its memory depends on the number of campaigns, not on the file size.

**How `python-parallel` is faster.** It cuts the file into one byte range per worker. By default there is one worker per CPU the process may use; this respects `taskset` and `docker run --cpuset-cpus`, and `--workers N` overrides it. Each worker process moves to the next line break, so no row is split, sums its own range, and sends back its 50 per-campaign totals, which the main process adds up. Workers also split plain lines with `str.split(",")` and only use the `csv` module for lines with quotes, which saves about a third of the parsing time. With 6 cores it is about 4× faster. Each worker is a separate Python process of about 10–12 MiB, so memory grows with the number of workers: about 70 MiB with 6. On a machine with many cores, or in a container limited with `docker run --cpus` (which the default cannot detect), set `--workers`. The program's own `Peak memory` log line counts only the main process for this engine (about 20 MiB) and says so; use `benchmark.sh` for the total.

Workers are started from a clean "forkserver" process. Plain `fork` would let them share the main process's memory (about 24 MiB in total), but it can deadlock if the main process has threads running, so it is not used.

**How `polars` stays small.** Polars parses the CSV in compiled Rust code, works on whole columns instead of single rows, and runs on 2 threads (`POLARS_MAX_THREADS`). Handing it the whole file in one streaming scan was faster (~1.8 s) but used ~390 MiB: about 130 MiB of fixed working memory plus about 100 MiB per thread. Streaming settings such as `set_streaming_chunk_size` and `low_memory` did not change that. So the engine instead reads 4 MiB of the file at a time, cut at the last line break, lets Polars parse and sum just that piece, and merges the result into a running total of one row per campaign. Memory then depends on the piece size and the number of campaigns, not the file size. (Keeping every piece's sums until the end instead would hold one row per campaign *per piece*: on a 175 MB test file with 100,000 campaigns that peaked at ~493 MiB, against ~171 MiB for the running total.) Measured trade-offs:

| Piece size, threads | Time | Peak memory |
|---|---|---|
| One streaming scan, 2 threads (previous version) | ~1.8 s | ~390 MiB |
| 16 MiB, 2 threads | ~2.8 s | ~222 MiB |
| **4 MiB, 2 threads (used)** | ~3.5–4.6 s | ~140 MiB |
| 4 MiB, 1 thread | ~4.7 s | ~132 MiB |
| 1 MiB, 1 thread | ~5.1 s | ~106 MiB |

Below about 100 MiB the gains get small: Polars itself takes about 57 MiB once loaded. The piece size is `POLARS_PIECE_BYTES` in `aggregator.py`.

**Which to use.**

- `python` (default): when memory is tight, for example in a small container or alongside other jobs. About 17 MiB, under 2% of the input file size.
- `python-parallel`: when you want it faster but still small, and have several cores. About 4× faster for about 70 MiB.
- `polars`: when speed matters most. About 6× faster than the default for about 140 MiB.

Polars also differs on bad input: it stops with an error on a malformed row instead of skipping it, and it does not guarantee an order for campaigns with equal CTR or CPA.
