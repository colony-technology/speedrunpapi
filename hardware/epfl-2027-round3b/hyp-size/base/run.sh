#!/usr/bin/env bash
# Self-contained stock-ABC cutpoint certificate runner for EPFL hyp-size.
# Requires: Python 3.9+ (stdlib only), stock Berkeley ABC ($ABC), and original EPFL benchmarks ($EPFL_DIR).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
ABC="${ABC:-abc}"
: "${EPFL_DIR:?Please set EPFL_DIR to an lsils/benchmarks checkout or flat directory containing hyp.aig}"

if [ -f "$EPFL_DIR/arithmetic/hyp.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/hyp.aig"
elif [ -f "$EPFL_DIR/arithmetic/hyp/aiger/hyp.aig" ]; then
    ORIG_AIG="$EPFL_DIR/arithmetic/hyp/aiger/hyp.aig"
elif [ -f "$EPFL_DIR/hyp.aig" ]; then
    ORIG_AIG="$EPFL_DIR/hyp.aig"
else
    echo "ERROR: Could not find hyp.aig under EPFL_DIR=$EPFL_DIR" >&2
    exit 1
fi

BLIF="${BLIF:-$HERE/hyp_size_2027.blif}"
DERIV="${DERIV:-$HERE/hyp_size_2027.derivation.json}"

echo "=== [1/2] Original EPFL AIG bridge (hyp.aig) ==="
"$PYTHON" "$HERE/verify_orig_bridge.py" --aig "$ORIG_AIG" --abc "$ABC"

echo "=== [2/2] Netlist cutpoint verification (hyp-size) ==="
"$PYTHON" "$HERE/verify_netlist.py" --blif "$BLIF" --derivation "$DERIV" --abc "$ABC"

echo "=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR hyp-size ==="
