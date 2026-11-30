# `square-size`

Computes `asquared[0..127] = A^2` for unsigned 64-bit `A` (`a[0..63]`) in `arithmetic/square.aig`.

- SHA-256 (`square_size_2027_fp.blif`): `1e8707ba351ddfafc9e818c46659f667f34dac26882cbc698a4aef16d68463b5`

Command:
```sh
abc -c "read_blif square_size_2027_fp.blif; print_stats" && \
EPFL_DIR="$EPFL_DIR" ABC=abc ./run.sh
```

Expected output:
```text
m                             : i/o =   64/  128  lat =    0  nd =  1900  edge =  10112  cube = 21050  lev =  97
=== FULL square.aig BRIDGE PASSED: 4/4 stock-ABC cec pieces, total_abc=2.143s ===
=== SQUARE-SIZE RESULT: 4/4 closed, total_abc=5.758s, all_luts=1900 ===
=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR square-size (8/8 STOCK-ABC PIECES) ===
```
