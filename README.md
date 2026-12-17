# Ad Performance Aggregator

Aggregates a large ad performance CSV by `campaign_id` and writes two reports:

- `top10_ctr.csv`: the 10 campaigns with the highest CTR (`total_clicks / total_impressions`)
- `top10_cpa.csv`: the 10 campaigns with the lowest CPA (`total_spend / total_conversions`)

Campaigns with zero impressions are left out of the CTR ranking, and campaigns with zero conversions are left out of the CPA ranking.

There are two implementations, chosen with `--engine`:

- `python` (default): pure Python, reads the file row by row. Uses about 16.5 MiB of memory and takes about 24 s on the 1 GB file.
- `polars`: uses Polars' streaming engine. About 14× faster (about 1.8 s) but uses about 390 MiB.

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

CTR is rounded to 4 decimal places, and spend and CPA to 2. Campaigns with equal CTR or CPA are ordered by `campaign_id` (Python engine only).

The Python engine skips invalid rows (blank lines, missing fields, empty `campaign_id`, non-numeric or non-finite values) and logs how many it skipped. An empty file or a missing required column stops the program with an error.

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

   Add `--engine polars` to use the faster Polars implementation.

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

To use the Polars engine:

```bash
make run ENGINE=polars
```

Other targets:

| Command | What it does |
|---|---|
| `make build` | Build the Docker image only |
| `make test` | Run the tests locally (needs uv) |
| `make benchmark` | Benchmark both engines locally and write `benchmark.log` (needs uv) |
| `make help` | List the targets |

### Without make

```bash
docker build -t ad-aggregator .
docker run --rm -v "$PWD:/data" ad-aggregator --input /data/ad_data.csv --output /data/results
```

The project directory is mounted at `/data`, and the arguments after the image name are passed to `aggregator.py` (add `--engine polars` there too).

With standard (rootful) Docker, files the container writes are owned by root. To have them owned by your user instead, add `--user "$(id -u):$(id -g)"` to `docker run`. Rootless Docker does not need this.

## Libraries

| Library | Purpose |
|---|---|
| Python standard library (`csv`, `heapq`, `dataclasses`, `resource`) | The default engine: streams the CSV, sums per campaign, picks the top 10 with a heap. `resource` logs peak memory |
| [Polars](https://pola.rs/) | The `polars` engine: lazy CSV scan and group-by on the streaming engine. Imported only when that engine is used |
| [pytest](https://pytest.org/) | Tests (dev dependency) |

## Performance

Measured on the 1 GB input file (`ad_data.csv`, 26.8 million rows), on an Intel Core i5-13420H with 30 GB RAM, Linux, 5 runs per engine. Times are wall clock, including Python startup; memory is peak RSS from `/usr/bin/time`.

| Engine | Processing time | Peak memory |
|---|---|---|
| `python` (default) | ~24.4 s (23.9–24.6 s) | ~16.5 MiB (16.4–16.6 MiB) |
| `polars` | ~1.8 s (1.7–1.8 s) | ~387 MiB (384–392 MiB) |

Both engines produce identical output files.

The full log is in [`benchmark.log`](benchmark.log). To reproduce it:

```bash
./benchmark.sh ad_data.csv 5    # or: make benchmark
```

These runs had the file in the OS page cache. A first run that reads from disk will be slower, depending on disk speed.

## Choosing an engine

**Why Polars is faster.** The Python engine does all its work in the interpreter: for each of the 26.8 million rows it builds a list of strings, converts four of them with `int()`/`float()` and updates a dictionary entry. That per-row overhead is what costs 24 s. Polars parses the CSV in compiled Rust code, works on whole columns in batches instead of single rows, and runs on several threads (limited to 2 here via `POLARS_MAX_THREADS`).

**Why Polars uses more memory.** The streaming engine never loads the whole file, but it keeps batches of parsed columns in memory for each thread, and the library itself takes about 45 MiB once loaded. The Python engine holds only the current row and one small record per campaign (50 campaigns in this file), so its memory depends on the number of campaigns, not on the file size.

**Which to use.**

- Use `python` (the default) when memory is tight, for example in a small container or alongside other jobs. 16.5 MiB is under 2% of the input file size.
- Use `polars` when speed matters and a few hundred MiB is available. It is about 14× faster, and its memory is still well under half the file size.

Polars also differs on bad input: it stops with an error on a malformed row instead of skipping it, and it does not guarantee an order for campaigns with equal CTR or CPA.
