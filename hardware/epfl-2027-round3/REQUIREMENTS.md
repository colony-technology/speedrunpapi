# Requirements

- `python3` (Python 3.9+ standard library only).
- Stock Berkeley `abc` (or `yosys-abc`, override via `ABC=/path/to/abc`).
- `cc` (standard C99 compiler with `-lpthread` and `-lm`, used by `check_sin.c` and CPU `check.c`).
- `nvcc` + CUDA GPU (optional; used by `check_cuda.cu` to check all 2^32 inputs of `log2` in 81.79 s on one NVIDIA L4 GPU; without a GPU, `run_all.sh` falls back to `check.c` on CPU).
- `EPFL_DIR` environment variable pointing to a checkout of https://github.com/lsils/benchmarks, containing:
  - `arithmetic/max.aig` and `arithmetic/max.blif`
  - `arithmetic/sin.aig`
  - `arithmetic/log2.aig`
  - `arithmetic/multiplier.aig`
  - `arithmetic/square.aig`

Usage:
```sh
EPFL_DIR=/path/to/benchmarks ABC=/path/to/abc ./run_all.sh
```
