# epfl 2027, round one

Ten LUT-6 netlists for the EPFL combinational benchmark suite, submitted to lsils/benchmarks, each with a checker that runs against the original circuit.

| row | LUT-6 / levels | check |
| --- | ---: | --- |
| arbiter, size | 237 / 68 | ABC `cec` against `arbiter.blif` |
| priority, size | 79 / 34 | ABC `cec` against `priority.blif` |
| multiplier, depth | 5,129 / 10 | `independent_depth_checker.py`: the partial-product heap equals a · b as a polynomial identity, and ABC `cec` checks the final adder |
| square, depth | 3,149 / 9 | `independent_depth_checker.py`: the same for a² |
| sixteen, size | 10,642 / 112 | `verify.py` against `sixteen.aig` |
| twenty, size | 10,286 / 115 | `verify.py` against `twenty.aig` |
| twentythree, size | 10,278 / 109 | `verify.py` against `twentythree.aig` |
| sixteen, depth | 274,162 / 9 | `verify.py` against `sixteen.aig` |
| twenty, depth | 294,485 / 9 | `verify.py` against `twenty.aig` |
| twentythree, depth | 335,814 / 9 | `verify.py` against `twentythree.aig` |

Counts are `nd` and `lev` from ABC `print_stats`.

Each folder's `CHECK.md` gives the function, the command and its expected output. To run all ten:

```sh
EPFL_DIR=/path/to/EPFLfull ./run_all.sh
```

`REQUIREMENTS.md` lists what the checkers need. `EPFLfull` is the unpacked `EPFL_complete.tar.gz` from Zenodo record 2572934.
