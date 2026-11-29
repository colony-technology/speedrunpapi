#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
ABC="${ABC:-yosys-abc}"
CC="${CC:-cc}"
THREADS="${THREADS:-8}"
: "${EPFL_DIR:?Please set EPFL_DIR to the unpacked EPFLfull directory (Zenodo 2572934)}"

echo "=== [priority-size] ==="
(cd "$ROOT_DIR/priority-size" && \
    "$ABC" -c "read_blif priority_size_2027.blif; print_stats" && \
    "$PYTHON" independent_priority_checker.py --netlist priority_size_2027.blif --orig "$EPFL_DIR/random_control/priority/blif/priority.blif" --abc "$ABC")

echo "=== [arbiter-size] ==="
(cd "$ROOT_DIR/arbiter-size" && \
    "$ABC" -c "read_blif arbiter_size_2027.blif; print_stats" && \
    "$PYTHON" independent_arbiter_checker.py --netlist arbiter_size_2027.blif --orig "$EPFL_DIR/random_control/round_robin_arbiter/blif/arbiter.blif" --abc "$ABC")

echo "=== [int2float-size] ==="
(cd "$ROOT_DIR/int2float-size" && \
    "$ABC" -c "read_blif int2float_size_2027.blif; print_stats" && \
    "$PYTHON" check_int2float.py int2float_size_2027.blif "$EPFL_DIR/random_control/int2float/blif/int2float.blif" "$ABC")

echo "=== [sin-depth] ==="
(cd "$ROOT_DIR/sin-depth" && \
    "$ABC" -c "read_blif sin_depth_2027.blif.gz; print_stats" && \
    gunzip -c sin_depth_2027.blif.gz > /tmp/sin_depth_2027.blif && \
    "$CC" -O3 -o /tmp/check_sin check_sin.c -lm -lpthread && \
    /tmp/check_sin "$EPFL_DIR/arithmetic/sin/aiger/sin.aig" /tmp/sin_depth_2027.blif "$THREADS")

echo "=== [log2-depth] ==="
(cd "$ROOT_DIR/log2-depth" && \
    "$ABC" -c "read_blif log2_depth_2027.blif.gz; print_stats" && \
    gunzip -c log2_depth_2027.blif.gz > /tmp/log2_depth_2027.blif && \
    if command -v nvcc >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then \
        nvcc -O3 -o /tmp/check_cuda check_cuda.cu && \
        /tmp/check_cuda "$EPFL_DIR/arithmetic/log2/aiger/log2.aig" /tmp/log2_depth_2027.blif; \
    else \
        "$CC" -O3 -o /tmp/check_log2 check.c -lpthread && \
        /tmp/check_log2 "$EPFL_DIR/arithmetic/log2/aiger/log2.aig" /tmp/log2_depth_2027.blif tables.json "$THREADS"; \
    fi)

echo "=== ALL 5 ROUND 2 ROWS PASSED ==="
