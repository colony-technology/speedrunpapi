# `log2-depth`

Function: the fixed-point binary logarithm of `arithmetic/log2.aig`, with a 32-bit input and a 32-bit output, matching `arithmetic/log2.aig` on all $2^{32}$ inputs.

- SHA-256 (`log2_depth_2027.blif.gz`): `dcf944414cf87ada7810ccce7b9616995d4077a4a664d8f664e76b42debeaa84`
- SHA-256 (uncompressed `log2_depth_2027.blif`): `9318194db4cc673059e9561a8062d3a2dec50213f1fc8470782f643a44827467`

Full $2^{32}$ exhaustive command (CUDA GPU, ~115 s on NVIDIA L4):
```sh
yosys-abc -c "read_blif log2_depth_2027.blif.gz; print_stats" && \
gunzip -c log2_depth_2027.blif.gz > /tmp/log2_depth_2027.blif && \
nvcc -O3 -o /tmp/check_cuda check_cuda.cu && \
/tmp/check_cuda "$EPFL_DIR/arithmetic/log2/aiger/log2.aig" /tmp/log2_depth_2027.blif
```

Expected output:
```text
top : i/o = 32/ 32 lat = 0 nd = 7990 edge = 42078 cube = 102017 lev = 22
=== /tmp/log2_depth_2027.blif ===
benchmark: 32060 AND nodes (1236 live slots). netlist: 7990 LUTs, at most 6 inputs each, 22 levels (637 live slots).
input words 0x00000000 to 0xffffffff (4294967296 words) checked in 115.07 s
netlist against benchmark: 0 differ
```

CPU alternative (all $2^{32}$ inputs with 8 threads via `check.c`):
```sh
gunzip -c log2_depth_2027.blif.gz > /tmp/log2_depth_2027.blif && \
cc -O3 -o /tmp/check_log2 check.c -lpthread && \
/tmp/check_log2 "$EPFL_DIR/arithmetic/log2/aiger/log2.aig" /tmp/log2_depth_2027.blif tables.json 8
```
