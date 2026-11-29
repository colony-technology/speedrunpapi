# `int2float-size`

Function: the 11-bit integer to 7-bit floating-point conversion of `random_control/int2float.aig` (inputs `B[0..10]`, outputs `M[0..3]` and `E[0..2]`).

- SHA-256 (`int2float_size_2027.blif`): `9da4a25252f89185ef5e3397c819508b5bea067fa4a7b332956a2fc651ce3b82`

Command:
```sh
yosys-abc -c "read_blif int2float_size_2027.blif; print_stats" && \
yosys-abc -c "cec $EPFL_DIR/random_control/int2float/aiger/int2float.aig int2float_size_2027.blif" && \
python3 check_int2float.py int2float_size_2027.blif "$EPFL_DIR/random_control/int2float/blif/int2float.blif" yosys-abc
```

Expected output:
```text
int2float                     : i/o =   11/    7  lat =    0  nd =    15  edge =     90  cube =    73  lev = 4
Networks are equivalent.
{'ok': True, 'exhaustive_2048': True, 'abc_cec': True, 'luts': 15, 'sha256': '9da4a25252f89185ef5e3397c819508b5bea067fa4a7b332956a2fc651ce3b82'}
```
