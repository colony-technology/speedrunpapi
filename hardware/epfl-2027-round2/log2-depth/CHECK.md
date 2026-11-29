# `log2-depth`

Function: the fixed-point binary logarithm of `arithmetic/log2.aig`, with a 32-bit input and a 32-bit output, matching `arithmetic/log2.aig` on all $2^{32}$ inputs.

- SHA-256 (`log2_depth_2027.blif.gz`): `27cd8bc30b6dd39c9b43a4125899dda176b2bb159fcfe6b9249ebefd366b9808`
- SHA-256 (uncompressed `log2_depth_2027.blif`): `9f4b62ce8a949f8079f9ac61f9dce3960c493530b282b9b2da20bdb9ebf4c62e`

Full $2^{32}$ exhaustive command (CUDA GPU, ~270 s on a Tesla T4):
```sh
yosys-abc -c "read_blif log2_depth_2027.blif.gz; print_stats" && \
gunzip -c log2_depth_2027.blif.gz > /tmp/log2_depth_2027.blif && \
nvcc -O3 -o /tmp/check_cuda check_cuda.cu && \
/tmp/check_cuda "$EPFL_DIR/arithmetic/log2.aig" /tmp/log2_depth_2027.blif
```

Expected output:
```text
top : i/o = 32/ 32 lat = 0 nd = 7982 edge = 42201 cube = 102316 lev = 22
=== /tmp/log2_depth_2027.blif ===
benchmark: 32060 AND nodes (1236 live slots). netlist: 7982 LUTs, at most 6 inputs each, 22 levels (657 live slots).
input words 0x00000000 to 0xffffffff (4294967296 words) checked in 270.00 s
netlist against benchmark: 0 differ
```

CPU alternative (all $2^{32}$ inputs with 8 threads via `check.c`):
```sh
gunzip -c log2_depth_2027.blif.gz > /tmp/log2_depth_2027.blif && \
cc -O3 -o /tmp/check_log2 check.c -lpthread && \
/tmp/check_log2 "$EPFL_DIR/arithmetic/log2.aig" /tmp/log2_depth_2027.blif tables.json 8
```
