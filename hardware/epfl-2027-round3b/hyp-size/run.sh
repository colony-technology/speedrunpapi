#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${ABC:-}" ]; then
    if command -v abc >/dev/null 2>&1; then
        ABC="abc"
    else
        ABC="yosys-abc"
    fi
fi
BASE_DIR="${BASE_CERT_DIR:-$HERE/base}"
: "${EPFL_DIR:?Please set EPFL_DIR to a checkout of https://github.com/lsils/benchmarks}"

echo "=== Step 1: Running base cutpoint certificate ($BASE_DIR/run.sh) ==="
EPFL_DIR="$EPFL_DIR" ABC="$ABC" "$BASE_DIR/run.sh"

echo "=== Step 2: Running stock-ABC inductive patch-chain verifier (base == whole_fp) ==="
python3 "$HERE/verify_shave_bridge.py" \
  --base "$BASE_DIR/hyp_size_2027.blif" \
  --shaved "$HERE/hyp_size_2027_whole_fp.blif" \
  --chain "$HERE/shave_chain.json.gz" \
  --abc "$ABC"

"$ABC" -c "read_blif $HERE/hyp_size_2027_whole_fp.blif; print_stats"
