#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
if [ -z "${ABC:-}" ]; then
    if command -v abc >/dev/null 2>&1; then
        ABC="abc"
    else
        ABC="yosys-abc"
    fi
fi
export ABC
CC="${CC:-cc}"
THREADS="${THREADS:-4}"
: "${EPFL_DIR:?Please set EPFL_DIR to a checkout of https://github.com/lsils/benchmarks}"
export EPFL_DIR

echo "=== [max-size] ==="
(cd "$ROOT_DIR/max-size" && \
    "$ABC" -c "read_blif max_size_2027.blif; print_stats" && \
    "$ABC" -c "cec $EPFL_DIR/arithmetic/max.aig max_size_2027.blif" && \
    "$PYTHON" check_max.py max_size_2027.blif "$EPFL_DIR/arithmetic/max.blif" "$EPFL_DIR/arithmetic/max.aig" "$ABC")

echo "=== [sin-size] ==="
(cd "$ROOT_DIR/sin-size" && \
    "$ABC" -c "read_blif sin_size_2027.blif; print_stats" && \
    "$CC" -O3 -o /tmp/check_sin check_sin.c -lm -lpthread && \
    /tmp/check_sin "$EPFL_DIR/arithmetic/sin.aig" sin_size_2027.blif "$THREADS")

echo "=== [log2-size] ==="
(cd "$ROOT_DIR/log2-size" && \
    gunzip -c log2_size_2027.blif.gz > /tmp/log2_size_2027.blif && \
    "$ABC" -c "read_blif /tmp/log2_size_2027.blif; print_stats" && \
    if command -v nvcc >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then \
        nvcc -O3 -o /tmp/check_cuda check_cuda.cu && \
        /tmp/check_cuda "$EPFL_DIR/arithmetic/log2.aig" /tmp/log2_size_2027.blif; \
    else \
        "$CC" -O3 -o /tmp/check_log2 check.c -lpthread && \
        /tmp/check_log2 "$EPFL_DIR/arithmetic/log2.aig" /tmp/log2_size_2027.blif tables.json "$THREADS"; \
    fi)

echo "=== [multiplier-size] ==="
(cd "$ROOT_DIR/multiplier-size" && \
    "$ABC" -c "read_blif multiplier_size_2027_fp.blif; print_stats" && \
    ./run.sh)

echo "=== [square-size] ==="
(cd "$ROOT_DIR/square-size" && \
    "$ABC" -c "read_blif square_size_2027_fp.blif; print_stats" && \
    ./run.sh)

echo "=== ALL 5 ROUND 3 ROWS PASSED ==="
