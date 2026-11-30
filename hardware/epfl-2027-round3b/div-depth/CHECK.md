# `div-depth`

Computes `quotient[0..63] = floor(A / B)` and `remainder[0..63] = A mod B` for `B > 0`, with `B = 0` giving `quotient = 2^64 - 1` and `remainder = A`, for unsigned 64-bit `A` (`a[0..63]`) and `B` (`b[0..63]`) in `arithmetic/div.aig`.

- Submitted netlist (`div_depth_2027_whole_fp.blif.gz`): `23,561 / 54`, `.gz` SHA-256 `da04d4f746adddeff325f43f42eee34ca44da7bf6f8eea8def0f67e2f6b49f03`, uncompressed `.blif` SHA-256 `cd3f711702799a128d03cc090eaf5c73675658d434100bdb52f2f81207a6b8f1`.
- Certified base netlist (`base/div_depth_2027_fp.blif.gz`): `25,593 / 54`, `.gz` SHA-256 `7c96b92816a1f1d07561e849a29bd817e5f447731e9845fbfc5fa91af4c59662`, uncompressed `.blif` SHA-256 `35ed24c7b31a84c04cda738e12b79be05cdacac2935bea9b6de4800b7e4b4f7c`.
- Patch chain (`shave_chain.json.gz`): 27 inductive patch steps, 651 stock ABC `cec` pieces, SHA-256 `0495e047c1abaa5a63088a6879605c693fa7aa211b37a27c99754de91901897a`.

Command:
```sh
EPFL_DIR="$EPFL_DIR" ABC=abc ./run.sh
```

Expected output:
```text
=== CUT-MAP WIRING: 29 blocks verified (0 undeclared inputs, acyclic, POs covered) ===
=== DIV-DEPTH-54 RESULT: 38/38 closed, total_abc=62.329s, all_live_luts=25593 (multi_in=25498, single_in=95, cec_covered=25593) ===
  PASS ALL 4,096 BINS (EXACT INTEGER/RATIONAL PROOF, [2^63, 2^64-1] CONTIGUOUS PARTITION)!
=== ALL CUTPOINT CERTIFICATE CHECKS PASSED FOR div-depth-54 ===
=== SHAVE PATCH-CHAIN PASSED: 651/651 pieces across 27 steps, final=23561L/54lev EXACT MATCH, abc=598.204s, wall=664.761s ===
div                           : i/o =  128/  128  lat =    0  nd = 23561  edge = 122276  cube = 251663  lev = 54
```
