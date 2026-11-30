# Requirements

- `python3` (Python 3.9+ standard library only).
- Stock Berkeley `abc` (or `yosys-abc`, override via `ABC=/path/to/abc`).
- `gzip` (standard command-line utility for decompressing `div_depth_2027_whole_fp.blif.gz`).
- `EPFL_DIR` environment variable pointing to a checkout of https://github.com/lsils/benchmarks, containing:
  - `arithmetic/hyp.aig`
  - `arithmetic/div.aig`
  - `random_control/voter.aig`

Usage:
```sh
EPFL_DIR=/path/to/benchmarks ABC=/path/to/abc ./run_all.sh
```
