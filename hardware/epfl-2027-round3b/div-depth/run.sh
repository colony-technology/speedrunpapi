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
  --base "$BASE_DIR/div_depth_2027_fp.blif.gz" \
  --shaved "$HERE/div_depth_2027_whole_fp.blif.gz" \
  --chain "$HERE/shave_chain.json.gz" \
  --abc "$ABC"

TMP_B="$(mktemp /tmp/div_depth_whole_fp_XXXXXX.blif)"
trap 'rm -f "$TMP_B"' EXIT
gzip -dc "$HERE/div_depth_2027_whole_fp.blif.gz" > "$TMP_B"
"$ABC" -c "read_blif $TMP_B; print_stats"
