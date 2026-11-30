# epfl 2027, round three-b

Three LUT-6 netlists for the EPFL combinational benchmark suite, submitted to lsils/benchmarks, each with a complete stock Berkeley ABC `cec` proof that runs against the original circuit.

| row | LUT-6 / levels | check |
| --- | ---: | --- |
| hyp, size | 20,999 / 8,325 | two-link certificate (`./run.sh`): 192-piece base cutpoint certificate plus 280-piece inductive patch chain |
| voter, size | 980 / 10 | 4-piece stock ABC `cec` certificate (`./run.sh`) plus threshold derivation replay |
| div, depth | 23,561 / 54 | two-link certificate (`./run.sh`): 39-piece base cutpoint certificate, 4,096-bin exact rational bounds, plus 651-piece inductive patch chain |

Counts are `nd` and `lev` from stock ABC `print_stats`.

Each folder's `CHECK.md` gives the function, SHA-256 digest, command, and expected output, together with `SHA256SUMS`. To run all three:

```sh
EPFL_DIR=/path/to/benchmarks ./run_all.sh
```

`REQUIREMENTS.md` lists what the checkers need. `EPFL_DIR` is a checkout of https://github.com/lsils/benchmarks.
