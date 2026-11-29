# Requirements

1. `python3` (Python 3.9+ standard library only).
2. `yosys-abc` (stock ABC, override via `ABC=/path/to/yosys-abc`).
3. `cc` (standard C99 compiler with `-lpthread` and `-lm`, used by `check_sin.c` and CPU `check.c`).
4. `nvcc` + CUDA GPU (optional; used by `check_cuda.cu` to check all $2^{32}$ inputs of `log2` in ~115 s on an NVIDIA L4; without a GPU, `run_all.sh` falls back to `check.c` on CPU).
5. `EPFL_DIR` environment variable pointing to the unpacked `EPFLfull` directory from `EPFL_complete.tar.gz` (Zenodo record `2572934`), containing:
   - `arithmetic/sin/aiger/sin.aig`
   - `arithmetic/log2/aiger/log2.aig`
   - `random_control/priority/blif/priority.blif`
   - `random_control/round_robin_arbiter/blif/arbiter.blif`
   - `random_control/int2float/blif/int2float.blif`

Usage:
```sh
EPFL_DIR=/path/to/EPFLfull ./run_all.sh
```
