IMAGE  ?= ad-aggregator
INPUT  ?= ad_data.csv
OUTPUT ?= results

.PHONY: help build run test benchmark

help:  ## Show available targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

build:  ## Build the Docker image
	docker build -t $(IMAGE) .

run: build  ## Run the aggregator in Docker (INPUT and OUTPUT are relative to the project root)
	docker run --rm -v "$(CURDIR):/data" $(IMAGE) --input /data/$(INPUT) --output /data/$(OUTPUT)

test:  ## Run the tests locally
	uv run pytest

benchmark:  ## Benchmark locally and write benchmark.log
	./benchmark.sh $(INPUT) 5
