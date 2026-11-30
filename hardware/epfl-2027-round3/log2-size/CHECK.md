# `log2-size`

The fixed-point binary logarithm of `arithmetic/log2.aig`, with a 32-bit input and a 32-bit output, matching `arithmetic/log2.aig` on all 2^32 inputs.

- SHA-256 (`log2_size_2027.blif.gz`): `076bc016daaa1256b0eeb051ba67f2421f353a799395211d05d112825f5a1bf6`
- SHA-256 (uncompressed `log2_size_2027.blif`): `96429b83f7a646b8f629a4bc8765cd689d13988bcce7f81c4292bd2efa712c33`

Full 2^32 exhaustive command (CUDA GPU, 81.79 s on one NVIDIA L4):
```sh
gunzip -c log2_size_2027.blif.gz > /tmp/log2_size_2027.blif && \
abc -c "read_blif /tmp/log2_size_2027.blif; print_stats" && \
nvcc -O3 -o /tmp/check_cuda check_cuda.cu && \
/tmp/check_cuda "$EPFL_DIR/arithmetic/log2.aig" /tmp/log2_size_2027.blif
```

Expected output:
```text
top                           : i/o =   32/   32  lat =    0  nd =  4007  edge =  23818  cube = 56885  lev = 216
=== /tmp/log2_size_2027.blif ===
benchmark: 32060 AND nodes (1236 live slots). netlist: 4007 LUTs, at most 6 inputs each, 216 levels (117 live slots).
input words 0x00000000 to 0xffffffff (4294967296 words) checked in 81.79 s
netlist against benchmark: 0 differ
```

CPU alternative (all 2^32 inputs via `check.c`):
```sh
gunzip -c log2_size_2027.blif.gz > /tmp/log2_size_2027.blif && \
cc -O3 -o /tmp/check_log2 check.c -lpthread && \
/tmp/check_log2 "$EPFL_DIR/arithmetic/log2.aig" /tmp/log2_size_2027.blif tables.json 8
```
