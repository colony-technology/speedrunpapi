# Requirements

1. `python3` (Python 3.9+ standard library only).
2. `yosys-abc` (stock ABC, override via `ABC=/path/to/yosys-abc`).
3. `cc` (standard C99 compiler, used by `verify.py` on `sixteen`, `twenty`, and `twentythree`).
4. `EPFL_DIR` environment variable pointing to the unpacked `EPFLfull` directory from `EPFL_complete.tar.gz` (Zenodo record `2572934`), containing:
   - `random_control/round_robin_arbiter/blif/arbiter.blif`
   - `random_control/priority/blif/priority.blif`
   - `MtM/sixteen/aiger/sixteen.aig`, `MtM/twenty/aiger/twenty.aig`, `MtM/twentythree/aiger/twentythree.aig`

Usage:
```sh
EPFL_DIR=/path/to/EPFLfull ./run_all.sh
```
