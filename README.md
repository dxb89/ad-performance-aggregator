# Ad Performance Aggregator

Aggregates a large ad performance CSV by `campaign_id` and writes two reports:

- `top10_ctr.csv`: the 10 campaigns with the highest CTR (`total_clicks / total_impressions`)
- `top10_cpa.csv`: the 10 campaigns with the lowest CPA (`total_spend / total_conversions`)

Campaigns with zero impressions are left out of the CTR ranking, and campaigns with zero conversions are left out of the CPA ranking.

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

CTR is rounded to 4 decimal places, and spend and CPA to 2.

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

Other targets:

| Command | What it does |
|---|---|
| `make build` | Build the Docker image only |
| `make test` | Run the tests locally (needs uv) |
| `make benchmark` | Run the local benchmark and write `benchmark.log` (needs uv) |
| `make help` | List the targets |

### Without make

```bash
docker build -t ad-aggregator .
docker run --rm -v "$PWD:/data" ad-aggregator --input /data/ad_data.csv --output /data/results
```

The project directory is mounted at `/data`, and the arguments after the image name are passed to `aggregator.py`.

With standard (rootful) Docker, files the container writes are owned by root. To have them owned by your user instead, add `--user "$(id -u):$(id -g)"` to `docker run`. Rootless Docker does not need this.

## Libraries

| Library | Purpose |
|---|---|
| [Polars](https://pola.rs/) | Lazy CSV scan and group-by on the streaming engine, so the file is processed in chunks instead of loaded whole |
| [psutil](https://github.com/giampaolo/psutil) | Logs the process memory usage |
| [pytest](https://pytest.org/) | Tests (dev dependency) |

Polars is limited to 2 threads (`POLARS_MAX_THREADS=2` in `aggregator.py`) to keep memory usage down.

## Performance

Measured on the 1 GB input file (`ad_data.csv`, 26.8 million rows), on an Intel Core i5-13420H with 30 GB RAM, Linux, over 5 runs:

| Metric | Result |
|---|---|
| Processing time | ~1.7 s wall clock (1.64–1.80 s, including Python startup) |
| Peak memory (max RSS) | ~383 MiB (380–391 MiB) |

The full log is in [`benchmark.log`](benchmark.log). To reproduce it:

```bash
./benchmark.sh ad_data.csv 5
```

The script runs the aggregator the given number of times and records wall time and peak memory with `/usr/bin/time`, writing the results to `benchmark.log`.

These runs had the file in the OS page cache. A first run that reads from disk will be slower, depending on disk speed.
