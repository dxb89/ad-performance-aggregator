#!/usr/bin/env bash
# Runs each engine of the aggregator several times and logs wall time and memory (Linux only).
#   peak_rss:   peak memory of the largest single process, from /usr/bin/time
#   total_pss:  peak memory of the whole process tree (main process + workers), sampled
#               every 200 ms from /proc; PSS splits memory shared between processes fairly
# Usage: ./benchmark.sh [input.csv] [runs]
set -euo pipefail

INPUT="${1:-ad_data.csv}"
RUNS="${2:-3}"
LOG="benchmark.log"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

tree_pss_kb() {  # sum PSS of a process and all its descendants
  local pids="$1" all="$1"
  # One pgrep per level: -P takes a comma-separated list and succeeds if any parent has children.
  while pids=$(pgrep -P "${pids// /,}"); do pids=$(echo $pids); all="$all $pids"; done
  for p in $all; do awk '/^Pss:/ {print $2}' "/proc/$p/smaps_rollup" 2>/dev/null; done | awk '{s += $1} END {print s + 0}'
}

run_once() {  # prints "wall=..s peak_rss=..KB total_pss=..KB"
  local engine="$1" timing="$OUT/time.txt" peak=0 pss
  /usr/bin/time -o "$timing" -f "wall=%es peak_rss=%MKB" \
    .venv/bin/python aggregator.py --input "$INPUT" --output "$OUT" --engine "$engine" 2>/dev/null &
  local pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    pss=$(tree_pss_kb "$pid"); [ "$pss" -gt "$peak" ] && peak=$pss
    sleep 0.2
  done
  wait "$pid"
  echo "$(cat "$timing") total_pss=${peak}KB"
}

{
  echo "date:   $(date -Iseconds)"
  echo "cpu:    $(lscpu | sed -n 's/^Model name: *//p') ($(nproc) cores)"
  echo "ram:    $(free -h | awk '/^Mem:/ {print $2}')"
  echo "input:  $INPUT ($(du -h "$INPUT" | cut -f1), $(($(wc -l < "$INPUT") - 1)) rows)"
  echo "python: $(.venv/bin/python --version)"
  echo "polars: $(.venv/bin/python -c 'import polars; print(polars.__version__)')"
  for engine in python python-parallel polars; do
    echo
    echo "engine: $engine"
    for i in $(seq 1 "$RUNS"); do
      echo "run $i: $(run_once "$engine")"
    done
  done
} | tee "$LOG"
