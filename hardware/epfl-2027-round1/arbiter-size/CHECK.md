# `arbiter-size`

Function: $\text{grant}[i] = \text{req}[i] \wedge \bigl(T_i \vee (T_{128} \wedge \bigwedge_{m < i} \neg\text{req}[m])\bigr)$ where $T_i = \bigvee_{j \le i}\bigl(\text{priority}[j] \wedge \bigwedge_{m=j}^{i-1} \neg\text{req}[m]\bigr)$, and $\text{anyGrant} = \bigvee_{i=0}^{127} \text{req}[i]$.

Command:
```sh
yosys-abc -c "read_blif arbiter_size_2027.blif; print_stats; cec -n \"$EPFL_DIR/random_control/round_robin_arbiter/blif/arbiter.blif\" arbiter_size_2027.blif"
```

Expected output:
```text
arbiter : i/o = 256/ 129 lat = 0 nd = 237 edge = 1239 cube = 686 lev = 68
Networks are equivalent.
```
