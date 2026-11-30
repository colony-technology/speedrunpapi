#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${ABC:-}" ]; then
    if command -v abc >/dev/null 2>&1; then
        ABC="abc"
    else
        ABC="yosys-abc"
    fi
fi
export ABC
: "${EPFL_DIR:?Please set EPFL_DIR to a checkout of https://github.com/lsils/benchmarks}"
export EPFL_DIR

echo "=== [hyp-size] ==="
(cd "$ROOT_DIR/hyp-size" && ./run.sh)

echo "=== [div-depth] ==="
(cd "$ROOT_DIR/div-depth" && ./run.sh)

echo "=== [voter-size] ==="
(cd "$ROOT_DIR/voter-size" && ./run.sh)

echo "=== ALL 3 ROUND 3B ROWS PASSED ==="
