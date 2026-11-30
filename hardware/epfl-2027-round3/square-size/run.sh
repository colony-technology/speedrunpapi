#!/usr/bin/env bash
# Self-contained stock-ABC cutpoint certificate runner for EPFL square (size).
# Requires: Python 3.9+ (stdlib only), stock Berkeley ABC ($ABC), and original EPFL benchmarks ($EPFL_DIR).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
ABC="${ABC:-abc}"
: "${EPFL_DIR:?Please set EPFL_DIR to an lsils/benchmarks checkout or flat directory containing square.aig}"

if [ -f "$EPFL_DIR/arithmetic/square.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/square.aig"
elif [ -f "$EPFL_DIR/arithmetic/square/aiger/square.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/square/aiger/square.aig"
elif [ -f "$EPFL_DIR/square.aig" ]; then
    ORIG_AIG="$EPFL_DIR/square.aig"
else
    echo "ERROR: Could not find square.aig under EPFL_DIR=$EPFL_DIR" >&2
    exit 1
fi

BLIF="${BLIF:-$HERE/square_size_2027_fp.blif}"

echo "=== [1/2] Original EPFL AIG stock-ABC bridge (square.aig -> A^2) ==="
"$PYTHON" "$HERE/verify_orig_bridge.py" --aig "$ORIG_AIG" --abc "$ABC"

echo "=== [2/2] Netlist stock-ABC cutpoint verification (square-size -> A^2) ==="
"$PYTHON" "$HERE/verify_netlist.py" --blif "$BLIF" --abc "$ABC"

echo "=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR square-size (8/8 STOCK-ABC PIECES) ==="
