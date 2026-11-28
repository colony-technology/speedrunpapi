#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
ABC="${ABC:-yosys-abc}"
: "${EPFL_DIR:?Please set EPFL_DIR to the unpacked EPFLfull directory (Zenodo 2572934)}"

echo "=== [arbiter-size] ==="
(cd "$ROOT_DIR/arbiter-size" && "$ABC" -c "read_blif arbiter_size_2027.blif; print_stats; cec -n \"$EPFL_DIR/random_control/round_robin_arbiter/blif/arbiter.blif\" arbiter_size_2027.blif")

echo "=== [priority-size] ==="
(cd "$ROOT_DIR/priority-size" && "$ABC" -c "read_blif priority_size_2027.blif; print_stats; cec -n \"$EPFL_DIR/random_control/priority/blif/priority.blif\" priority_size_2027.blif")

echo "=== [multiplier-depth] ==="
(cd "$ROOT_DIR/multiplier-depth" && "$PYTHON" independent_depth_checker.py --netlist multiplier_depth_2027.blif --derivation multiplier_depth_2027.derivation.json --abc "$ABC")

echo "=== [square-depth] ==="
(cd "$ROOT_DIR/square-depth" && "$PYTHON" independent_depth_checker.py --netlist square_depth_2027.blif --derivation square_depth_2027.derivation.json --abc "$ABC")

echo "=== [sixteen-size] ==="
(cd "$ROOT_DIR/sixteen-size" && "$ABC" -c "read_blif sixteen_size_2027.blif; print_stats" && "$PYTHON" verify.py sixteen "$EPFL_DIR/MtM/sixteen/aiger/sixteen.aig" sixteen_size_2027.blif)

echo "=== [twenty-size] ==="
(cd "$ROOT_DIR/twenty-size" && "$ABC" -c "read_blif twenty_size_2027.blif; print_stats" && "$PYTHON" verify.py twenty "$EPFL_DIR/MtM/twenty/aiger/twenty.aig" twenty_size_2027.blif)

echo "=== [twentythree-size] ==="
(cd "$ROOT_DIR/twentythree-size" && "$ABC" -c "read_blif twentythree_size_2027.blif; print_stats" && "$PYTHON" verify.py twentythree "$EPFL_DIR/MtM/twentythree/aiger/twentythree.aig" twentythree_size_2027.blif)

echo "=== [sixteen-depth] ==="
(cd "$ROOT_DIR/sixteen-depth" && "$ABC" -c "read_blif sixteen_depth_2027.blif.gz; print_stats" && "$PYTHON" verify.py sixteen "$EPFL_DIR/MtM/sixteen/aiger/sixteen.aig" sixteen_depth_2027.blif.gz)

echo "=== [twenty-depth] ==="
(cd "$ROOT_DIR/twenty-depth" && "$ABC" -c "read_blif twenty_depth_2027.blif.gz; print_stats" && "$PYTHON" verify.py twenty "$EPFL_DIR/MtM/twenty/aiger/twenty.aig" twenty_depth_2027.blif.gz)

echo "=== [twentythree-depth] ==="
(cd "$ROOT_DIR/twentythree-depth" && "$ABC" -c "read_blif twentythree_depth_2027.blif.gz; print_stats" && "$PYTHON" verify.py twentythree "$EPFL_DIR/MtM/twentythree/aiger/twentythree.aig" twentythree_depth_2027.blif.gz)


echo "=== ALL 10 ROUND 1 ROWS PASSED ==="
