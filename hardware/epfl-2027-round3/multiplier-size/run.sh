#!/usr/bin/env bash
# Self-contained stock-ABC cutpoint certificate runner for EPFL multiplier (size).
# Requires: Python 3.9+ (stdlib only), stock Berkeley ABC ($ABC), and original EPFL benchmarks ($EPFL_DIR).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
ABC="${ABC:-abc}"
: "${EPFL_DIR:?Please set EPFL_DIR to an lsils/benchmarks checkout or flat directory containing multiplier.aig}"

if [ -f "$EPFL_DIR/arithmetic/multiplier.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/multiplier.aig"
elif [ -f "$EPFL_DIR/arithmetic/multiplier/aiger/multiplier.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/multiplier/aiger/multiplier.aig"
elif [ -f "$EPFL_DIR/multiplier.aig" ]; then
    ORIG_AIG="$EPFL_DIR/multiplier.aig"
else
    echo "ERROR: Could not find multiplier.aig under EPFL_DIR=$EPFL_DIR" >&2
    exit 1
fi

BLIF="${BLIF:-$HERE/multiplier_size_2027_fp.blif}"

echo "=== [1/2] Original EPFL AIG stock-ABC bridge (multiplier.aig -> A * B) ==="
"$PYTHON" "$HERE/verify_orig_bridge.py" --aig "$ORIG_AIG" --abc "$ABC"

echo "=== [2/2] Netlist stock-ABC cutpoint verification (multiplier-size -> A * B) ==="
"$PYTHON" "$HERE/verify_netlist.py" --blif "$BLIF" --abc "$ABC"

echo "=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR multiplier-size (12/12 STOCK-ABC PIECES) ==="
