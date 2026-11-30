#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${EPFL_DIR:?Please set EPFL_DIR to a checkout of https://github.com/lsils/benchmarks}"
if [ -z "${ABC:-}" ]; then
    if command -v abc >/dev/null 2>&1; then
        ABC="abc"
    else
        ABC="yosys-abc"
    fi
fi

python3 "$HERE/verify_voter_abc.py" --epfl-dir "$EPFL_DIR" --abc "$ABC"
python3 "$HERE/verify_threshold_derivation.py" --netlist "$HERE/voter_size_2027_base11.blif" --derivation "$HERE/voter_size_2027_base11.derivation.json"
"$ABC" -c "read_blif $HERE/voter_size_2027_fp.blif; print_stats"
