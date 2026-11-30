#!/usr/bin/env bash
# Self-contained stock-ABC cutpoint certificate runner for EPFL div-depth-54 (25,593 / 54).
# Requires: Python 3.9+ (stdlib only), stock Berkeley ABC ($ABC), and original EPFL benchmarks ($EPFL_DIR).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
ABC="${ABC:-abc}"
: "${EPFL_DIR:?Please set EPFL_DIR to an lsils/benchmarks checkout or flat directory containing div.aig}"

if [ -f "$EPFL_DIR/arithmetic/div.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/div.aig"
elif [ -f "$EPFL_DIR/arithmetic/div/aiger/div.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/div/aiger/div.aig"
elif [ -f "$EPFL_DIR/div.aig" ]; then
    ORIG_AIG="$EPFL_DIR/div.aig"
else
    echo "ERROR: Could not find div.aig under EPFL_DIR=$EPFL_DIR" >&2
    exit 1
fi

BLIF="${BLIF:-$HERE/div_depth_2027_fp.blif.gz}"
DERIV="${DERIV:-$HERE/div_depth_2027_fp.derivation.json}"

echo "=== [1/3] Original EPFL AIG bridge (div.aig) ==="
"$PYTHON" "$HERE/verify_orig_bridge.py" --kind div --aig "$ORIG_AIG" --abc "$ABC"

echo "=== [2/3] Netlist cutpoint verification (div-depth-54) ==="
"$PYTHON" "$HERE/verify_netlist.py" --blif "$BLIF" --derivation "$DERIV" --abc "$ABC"

echo "=== [3/3] Exact rational 4,096-bin Newton error proof (div-depth-54) ==="
"$PYTHON" "$HERE/verify_newton_bounds.py" --row div-depth-54

echo "=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR div-depth-54 ==="
