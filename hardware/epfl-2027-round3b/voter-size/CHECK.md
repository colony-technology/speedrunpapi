# `voter-size`

Computes the 1,001-input majority function `maj = [popcount(A[0..1000]) >= 501]` of `random_control/voter.aig`.

- Submitted netlist (`voter_size_2027_fp.blif`): `980 / 10`, SHA-256 `5290b5c71c5518410d64fc1944ff61edf486b0381c3b49dc74dfd4db83590408`.
- Certified base netlist (`voter_size_2027_base11.blif`): `980 / 11`, SHA-256 `5af5ba0c570cf5d9bf1052ee524e26d0cb652f20848cc60e52db32174c7ee147`.

Command:
```sh
EPFL_DIR="$EPFL_DIR" ABC=abc ./run.sh
```

Expected output:
```text
Structural check PASS: voter_size_2027_fp.blif has nd=980, lev=10, n0=0, n1=0, exact 1001/1 ports
  [voter.orig_vs_popcount_tree(whole_cec)] eq=True
  Hardened integer & high-bit conservation PASS: 330 nodes (0 omitted high bits, final={'maj'}), 1001 PIs + 11 == 512*maj + dropped (max_dropped=511 < 512)
  [voter.base11_gpc_cells(980 LUTs)] eq=True
  [voter.base11_faha_vs_base11(whole_cec)] eq=True
  [voter.base11_vs_fp10(whole_cec)] eq=True
==> VOTER-SIZE (980 LUT-6, 10 levels) CERTIFIED END-TO-END BY STOCK ABC `cec` (4/4 PIECES)!
{"k": 6, "levels": 11, "lut_count": 980, "max_fanin": 6, "n": 1001, "netlist_digest": "sha256:5af5ba0c570cf5d9bf1052ee524e26d0cb652f20848cc60e52db32174c7ee147", "ok": true, "proof": "exhaustive local identities + integer bookkeeping", "threshold": 501}
top                           : i/o = 1001/    1  lat =    0  nd =   980  edge =   5880  cube = 29508  lev = 10
```
