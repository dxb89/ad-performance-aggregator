IMAGE  ?= ad-aggregator
INPUT  ?= ad_data.csv
OUTPUT ?= results
ENGINE ?= python
WORKERS ?=

.PHONY: help build run test benchmark

help:  ## Show available targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

build:  ## Build the Docker image
	docker build -t $(IMAGE) .

run: build  ## Run in Docker (INPUT/OUTPUT relative to project root; ENGINE=python|python-parallel|polars; WORKERS=N)
	docker run --rm -v "$(CURDIR):/data" $(IMAGE) --input /data/$(INPUT) --output /data/$(OUTPUT) --engine $(ENGINE) $(if $(WORKERS),--workers $(WORKERS))

test:  ## Run the tests locally
	uv run pytest

benchmark:  ## Benchmark all engines locally and write benchmark.log
	./benchmark.sh $(INPUT) 5
