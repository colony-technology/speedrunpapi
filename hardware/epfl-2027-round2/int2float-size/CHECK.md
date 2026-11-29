# `int2float-size`

Function: the 11-bit integer to 7-bit floating-point conversion of `random_control/int2float.aig` (inputs `B[0..10]`, outputs `M[0..3]` and `E[0..2]`).

- SHA-256 (`int2float_size_2027.blif`): `20b5157f5095a52b58aecbf96a28e20bd7d7d15ed36da8de13e021e70e10daf9`

Command:
```sh
yosys-abc -c "read_blif int2float_size_2027.blif; print_stats" && \
yosys-abc -c "cec $EPFL_DIR/random_control/int2float.aig int2float_size_2027.blif" && \
python3 check_int2float.py int2float_size_2027.blif "$EPFL_DIR/random_control/int2float.blif" yosys-abc
```

Expected output:
```text
int2float                     : i/o =   11/    7  lat =    0  nd =    14  edge =     82  cube =    76  lev = 5
Networks are equivalent.
{'ok': True, 'exhaustive_2048': True, 'abc_cec': True, 'luts': 14, 'sha256': '20b5157f5095a52b58aecbf96a28e20bd7d7d15ed36da8de13e021e70e10daf9'}
```
