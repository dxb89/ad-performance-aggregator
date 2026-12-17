#!/usr/bin/env bash
# Runs each engine of the aggregator several times and logs wall time and peak memory.
# Usage: ./benchmark.sh [input.csv] [runs]
set -euo pipefail

INPUT="${1:-ad_data.csv}"
RUNS="${2:-3}"
LOG="benchmark.log"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

{
  echo "date:   $(date -Iseconds)"
  echo "cpu:    $(lscpu | sed -n 's/^Model name: *//p')"
  echo "ram:    $(free -h | awk '/^Mem:/ {print $2}')"
  echo "input:  $INPUT ($(du -h "$INPUT" | cut -f1), $(($(wc -l < "$INPUT") - 1)) rows)"
  echo "python: $(.venv/bin/python --version)"
  echo "polars: $(.venv/bin/python -c 'import polars; print(polars.__version__)')"
  for engine in python polars; do
    echo
    echo "engine: $engine"
    for i in $(seq 1 "$RUNS"); do
      /usr/bin/time -f "run $i: wall=%es peak_rss=%MKB" \
        .venv/bin/python aggregator.py --input "$INPUT" --output "$OUT" --engine "$engine" 2>&1 | grep '^run'
    done
  done
} | tee "$LOG"
