FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies first so they are cached between code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY aggregator.py ./

ENV PATH="/app/.venv/bin:$PATH"

# Mount the data directory at /data, e.g.
#   docker run --rm -v "$PWD:/data" ad-aggregator --input /data/ad_data.csv --output /data/results
ENTRYPOINT ["python", "aggregator.py"]
