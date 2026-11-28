# `square-depth`

Function: Unsigned $64 \to 128$-bit integer square $\text{asquared} = a^2$ for $a \in [0, 2^{64})$.

Command:
```sh
python3 independent_depth_checker.py --netlist square_depth_2027.blif --derivation square_depth_2027.derivation.json --abc yosys-abc
```

Expected output:
```text
{"levels": 9, "lut_count": 3149, "n": 64, "netlist_digest": "sha256:a0519716ae0dc53220114f9b07ed0cb3919218c5266a6ff3d6f6fd1afcfaee4b", "ok": true, "proof": "heap polynomial identity mod 2^width from the netlist + ABC cec of the final adder against a ripple adder", "square": true}
```
