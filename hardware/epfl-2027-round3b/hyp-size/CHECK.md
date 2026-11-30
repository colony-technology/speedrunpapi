# `hyp-size`

Computes `hypotenuse[0..127] = floor(sqrt((A^2 + B^2) mod 2^256))` for unsigned 128-bit `A` (`a[0..127]`) and `B` (`b[0..127]`) in `arithmetic/hyp.aig`.

- Submitted netlist (`hyp_size_2027_whole_fp.blif`): `20,999 / 8,325`, SHA-256 `29ae77144e7216359f0c27e7445e66dc501f3e16f4b7764fa404148390356816`.
- Certified base netlist (`base/hyp_size_2027.blif`): `21,142 / 8,457`, SHA-256 `57f0ee0e94faee85e597b256afd3ee3f2c6276b20e5e70ee3d1d1853c676b174`.
- Patch chain (`shave_chain.json.gz`): 7 inductive patch steps, 280 stock ABC `cec` pieces, SHA-256 `601f25f3f90c07881de714795a0277fe4960a26dd7bfc4ae867ca931ec45de65`.

Command:
```sh
EPFL_DIR="$EPFL_DIR" ABC=abc ./run.sh
```

Expected output:
```text
=== FULL hyp.aig BRIDGE: ALL_OK=True, total_abc_time=40.67s ===
=== CUT-MAP WIRING: 177 blocks verified (0 undeclared inputs, acyclic, POs covered) ===
=== HYP-SIZE RESULT: 184/184 closed, total_abc=91.248s, all_luts=21142 ===
=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR hyp-size ===
=== SHAVE PATCH-CHAIN PASSED: 280/280 pieces across 7 steps, final=20999L/8325lev EXACT MATCH, abc=956.107s, wall=980.79s ===
hyp                           : i/o =  256/  128  lat =    0  nd = 20999  edge = 115373  cube = 342402  lev = 8325
```
