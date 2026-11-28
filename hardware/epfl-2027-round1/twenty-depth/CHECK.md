# `twenty-depth`

Function: $\text{out} = \neg(X(x) \vee Y(A, B))$ over $n = 60$-bit words with $N = 90,000$, where $F(-1)=1, F(0)=0, F(i)=(F(i-1)+F(i-2)) \bmod 2^{64}$, $s(v) = v \cdot [v < 2^{63}]$, $X(x) = s(F(x)) \bmod 2^{60}$ ($0 \le x \le N-2$), and $Y(A,B) = \bigvee\{s(F(i+1)) \bmod 2^{60} : 0 \le i \le N-3,\; (A,B)=(s(F(i)), s(F(i-1))) \bmod 2^{60}\}$.

Command:
```sh
yosys-abc -c "read_blif twenty_depth_2027.blif.gz; print_stats" && python3 verify.py twenty "$EPFL_DIR/MtM/twenty/aiger/twenty.aig" twenty_depth_2027.blif.gz
```

Expected output:
```text
twenty : ... nd / lev = 294485 / 9
...
RESULT: equivalent to the original
```
