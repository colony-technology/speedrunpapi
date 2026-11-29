# `sin-depth`

Function: the fixed-point sine of `arithmetic/sin.aig`, with a 24-bit input and a 25-bit output, matching `arithmetic/sin.aig` on all $2^{24}$ inputs.

- SHA-256 (`sin_depth_2027.blif.gz`): `09a6731b8dc786c0f7964a2bd37d77984d2dcf7ab53a60ca89639a5865f196fa`
- SHA-256 (uncompressed `sin_depth_2027.blif`): `ce1fd18babf8fb9a468c4ca8f86c6a946ead19b8f452be502c203642b730cce2`

Command:
```sh
yosys-abc -c "read_blif sin_depth_2027.blif.gz; print_stats" && \
gunzip -c sin_depth_2027.blif.gz > /tmp/sin_depth_2027.blif && \
cc -O3 -o /tmp/check_sin check_sin.c -lm -lpthread && \
/tmp/check_sin "$EPFL_DIR/arithmetic/sin/aiger/sin.aig" /tmp/sin_depth_2027.blif 8
```

Expected output:
```text
top                           : i/o =   24/   25  lat =    0  nd =153392  edge = 887542  cube =635387  lev = 10
benchmark: 5416 AND nodes. netlist: 153392 LUTs, at most 6 inputs each, 10 levels.
input words 0x000000 to 0xffffff (16777216 words)
netlist against benchmark: 0 differ
```
