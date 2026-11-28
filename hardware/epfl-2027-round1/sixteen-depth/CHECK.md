# `sixteen-depth`

Function: $\text{out} = X(x) \vee Y(A, B)$ over $n = 50$-bit words with $N = 100,000$, where $F(-1)=1, F(0)=0, F(i)=(F(i-1)+F(i-2)) \bmod 2^{64}$, $s(v) = v \cdot [v < 2^{63}]$, $X(x) = s(F(x)) \bmod 2^{50}$ ($0 \le x \le N-2$), and $Y(A,B) = \bigvee\{s(F(i+1)) \bmod 2^{50} : 0 \le i \le N-3,\; (A,B)=(s(F(i)), s(F(i-1))) \bmod 2^{50}\}$.

Command:
```sh
yosys-abc -c "read_blif sixteen_depth_2027.blif.gz; print_stats" && python3 verify.py sixteen "$EPFL_DIR/MtM/sixteen/aiger/sixteen.aig" sixteen_depth_2027.blif.gz
```

Expected output:
```text
sixteen : ... nd / lev = 274162 / 9
...
RESULT: equivalent to the original
```
