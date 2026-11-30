# `sin-size`

The fixed-point sine of `arithmetic/sin.aig`, with a 24-bit input and a 25-bit output, matching `arithmetic/sin.aig` on all 2^24 inputs.

- SHA-256 (`sin_size_2027.blif`): `a4de6e414dee8d27bedf2572da8efc62eafa72f63350ad0f1685cbbbcd9a952b`

Command:
```sh
abc -c "read_blif sin_size_2027.blif; print_stats" && \
cc -O3 -o /tmp/check_sin check_sin.c -lm -lpthread && \
/tmp/check_sin "$EPFL_DIR/arithmetic/sin.aig" sin_size_2027.blif 4
```

Expected output:
```text
top                           : i/o =   24/   25  lat =    0  nd =   587  edge =   3391  cube =  7507  lev = 84
benchmark: 5416 AND nodes. netlist: 587 LUTs, at most 6 inputs each, 84 levels.
input words 0x000000 to 0xffffff (16777216 words)
netlist against benchmark: 0 differ
```
