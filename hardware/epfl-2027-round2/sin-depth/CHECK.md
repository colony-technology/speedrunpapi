# `sin-depth` (Round 3)

Research basis: 13 November generator-recovery method (exact closed-form degree-2 Chebyshev generator of the 128 quarter-wave `(C0, C1, K)` segments + Euclidean remainder splitting `4096 * Mt = F(A,Z) + R(A,Zm)*Z` + conditional-sum 17-bit arithmetic core, finished with pre-emptive `read_lut lut6.lib; lutpack -N 4 -f; lutpack -N 6 -f` shaving).

- SHA-256 (`sin_depth_2027.blif.gz`): `879b1a39799e6819780d86704984460c5909b4fbefe9eaacc73df5f437eadcdf`
- SHA-256 (uncompressed `.blif`): `67e7a5454e6a1be199406be31f459c337cf801167a1d888f3350f69edb7d8896`

Command:
```sh
yosys-abc -c "read_blif sin_depth_2027.blif.gz; print_stats" && \
gunzip -c sin_depth_2027.blif.gz > /tmp/sin_depth_2027.blif && \
cc -O3 -o /tmp/check_sin check_sin.c -lm -lpthread && \
/tmp/check_sin "$EPFL_DIR/arithmetic/sin/aiger/sin.aig" /tmp/sin_depth_2027.blif 8
```

Expected output:
```text
top : i/o = 24/ 25 lat = 0 nd = 156378 ... lev = 10
benchmark: 5416 AND nodes. netlist: 156378 LUTs, at most 6 inputs each, 10 levels.
input words 0x000000 to 0xffffff (16777216 words)
netlist against benchmark: 0 differ
```
