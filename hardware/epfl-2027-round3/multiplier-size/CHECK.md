# `multiplier-size`

Computes `f[0..127] = A * B` for unsigned 64-bit `A` (`a[0..63]`) and `B` (`b[0..63]`) in `arithmetic/multiplier.aig`.

- SHA-256 (`multiplier_size_2027_fp.blif`): `40d54ac8ffcff13ba5be065e6c5875b20d45eafe1e766117421878f685b315b2`

Command:
```sh
abc -c "read_blif multiplier_size_2027_fp.blif; print_stats" && \
EPFL_DIR="$EPFL_DIR" ABC=abc ./run.sh
```

Expected output:
```text
m                             : i/o =  128/  128  lat =    0  nd =  3147  edge =  17100  cube = 36385  lev = 111
=== FULL multiplier.aig BRIDGE PASSED: 5/5 stock-ABC cec pieces, total_abc=1.364s ===
=== MULTIPLIER-SIZE RESULT: 7/7 closed, total_abc=15.87s, all_luts=3147 ===
=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR multiplier-size (12/12 STOCK-ABC PIECES) ===
```
