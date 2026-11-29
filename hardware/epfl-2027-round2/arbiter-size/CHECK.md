# `arbiter-size`

Function: 128-client cyclic priority-pointer round-robin arbiter ($\text{grant}[i] = \text{req}[i] \wedge (T_i \vee (W_{\text{top}} \wedge NR_i))$ and $\text{anyGrant} = \bigvee_{i=0}^{127} \text{req}[i]$).

Command:
```sh
yosys-abc -c "read_blif arbiter_size_2027.blif; print_stats" && python3 independent_arbiter_checker.py --netlist arbiter_size_2027.blif --orig "$EPFL_DIR/random_control/round_robin_arbiter/blif/arbiter.blif" --abc yosys-abc
```

Expected output:
```text
arbiter                       : i/o =  256/  129  lat =    0  nd =   237  edge =   1246  cube =   688  lev = 65
{"abc_cec_orig": true, "levels": 65, "luts": 237, "n0": 0, "n1": 0, "n2": 237, "ok": true, "sha256": "7bdc17143b8855fafe7ff2b5a85ec4638bcee60cd69a8fbcd3a9ae2fef7643f9", "spec_sim_vectors": 4096}
```
