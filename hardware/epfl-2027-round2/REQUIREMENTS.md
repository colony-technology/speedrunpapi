# Requirements

1. `python3` (Python 3.9+ standard library only).
2. `yosys-abc` (stock ABC, override via `ABC=/path/to/yosys-abc`).
3. `cc` (standard C99 compiler with `-lpthread` and `-lm`, used by `check_sin.c` and CPU `check.c`).
4. `nvcc` + CUDA GPU (optional; used by `check_cuda.cu` to check all $2^{32}$ inputs of `log2` in ~115 s on an NVIDIA L4; without a GPU, `run_all.sh` falls back to `check.c` on CPU).
5. `EPFL_DIR` environment variable pointing to a checkout of https://github.com/lsils/benchmarks, containing:
   - `arithmetic/sin.aig`
   - `arithmetic/log2.aig`
   - `random_control/priority.blif`
   - `random_control/arbiter.blif`
   - `random_control/int2float.blif`

Usage:
```sh
EPFL_DIR=/path/to/benchmarks ./run_all.sh
```
