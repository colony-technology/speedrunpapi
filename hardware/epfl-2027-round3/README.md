# epfl 2027, round three

Five LUT-6 size netlists for the EPFL combinational benchmark suite, submitted to lsils/benchmarks, each with a complete proof that runs against the original circuit.

| row | LUT-6 / levels | check |
| --- | ---: | --- |
| max, size | 510 / 129 | stock ABC `cec` against `max.aig` and `max.blif` (plus `check_max.py`) |
| sin, size | 587 / 84 | `check_sin.c`: evaluates the netlist and `sin.aig` on all 2^24 inputs (0 differ) |
| log2, size | 4,007 / 216 | `check_cuda.cu` (or `check.c`): evaluates the netlist and `log2.aig` on all 2^32 inputs (0 differ) |
| multiplier, size | 3,147 / 111 | cutpoint certificate (`./run.sh`): 12 stock ABC `cec` pieces (5-piece `multiplier.aig` bridge + 7 netlist pieces) |
| square, size | 1,900 / 97 | cutpoint certificate (`./run.sh`): 8 stock ABC `cec` pieces (4-piece `square.aig` bridge + 4 netlist pieces) |

Counts are `nd` and `lev` from stock ABC `print_stats`.

Each folder's `CHECK.md` gives the function, the command, and its expected output; the two cutpoint certificate folders (`multiplier-size` and `square-size`) also include `CERTIFICATE.md` and `SHA256SUMS`. To run all five:

```sh
EPFL_DIR=/path/to/benchmarks ./run_all.sh
```

`REQUIREMENTS.md` lists what the checkers need. `EPFL_DIR` is a checkout of https://github.com/lsils/benchmarks.
