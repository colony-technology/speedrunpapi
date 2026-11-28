# `priority-size`

Function: First-zero priority encoder on $a[0..127]$: $\text{valid} = \neg\bigwedge_{i=0}^{127} a[i]$ and $P[6:0] = \min\{i \in [0,127] : a[i] = 0\}$ ($0$ when all $a[i]=1$).

Command:
```sh
yosys-abc -c "read_blif priority_size_2027.blif; print_stats; cec -n \"$EPFL_DIR/random_control/priority/blif/priority.blif\" priority_size_2027.blif"
```

Expected output:
```text
priority : i/o = 128/ 8 lat = 0 nd = 79 edge = 436 cube = 471 lev = 34
Networks are equivalent.
```
