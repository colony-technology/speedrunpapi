# `priority-size`

Function: 128-input priority encoder returning highest active index $P[6..0] = \max\{k \in [0,127] : A[k] = 1\}$ and valid flag $F = \bigvee_{k=0}^{127} A[k]$ ($P = 0, F = 0$ when $A = 0$).

Command:
```sh
yosys-abc -c "read_blif priority_size_2027.blif; print_stats" && python3 independent_priority_checker.py --netlist priority_size_2027.blif --orig "$EPFL_DIR/random_control/priority/blif/priority.blif" --abc yosys-abc
```

Expected output:
```text
priority                      : i/o =  128/    8  lat =    0  nd =    79  edge =    440  cube =   442  lev = 21
{"abc_cec_orig": true, "kleene_cubes_2_128": 129, "levels": 21, "luts": 79, "n0": 0, "n1": 0, "n2": 79, "ok": true, "sha256": "74dd890827e4dd383fe1104c7fe639f0210a238fc836c09f41fb9ef91f4ba10b"}
```
