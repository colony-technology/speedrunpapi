# epfl 2027, round two

Five LUT-6 netlists for the EPFL combinational benchmark suite, submitted to lsils/benchmarks, each with a complete proof that runs against the original circuit.

| row | LUT-6 / levels | check |
| --- | ---: | --- |
| sin, depth | 153,392 / 10 | `check_sin.c`: evaluates the netlist and `sin.aig` on all 2^24 inputs (0 differ) |
| log2, depth | 7,990 / 22 | `check_cuda.cu` (or `check.c`): evaluates the netlist and `log2.aig` on all 2^32 inputs (0 differ) |
| priority, size | 79 / 21 | ABC `cec` against `priority.aig` / `priority.blif` (and `independent_priority_checker.py`) |
| arbiter, size | 237 / 65 | ABC `cec` against `arbiter.aig` / `arbiter.blif` (and `independent_arbiter_checker.py`) |
| int2float, size | 15 / 4 | ABC `cec` against `int2float.aig` / `int2float.blif` (and `check_int2float.py` on all 2,048 inputs) |

Counts are `nd` and `lev` from ABC `print_stats`.

Each folder's `CHECK.md` gives the function, the command and its expected output. To run all five:

```sh
EPFL_DIR=/path/to/EPFLfull ./run_all.sh
```

`REQUIREMENTS.md` lists what the checkers need. `EPFLfull` is the unpacked `EPFL_complete.tar.gz` from Zenodo record 2572934.
