# `multiplier-depth`

Function: Unsigned $64 \times 64 \to 128$-bit integer product $f = a \cdot b$ for $a, b \in [0, 2^{64})$.

Command:
```sh
python3 independent_depth_checker.py --netlist multiplier_depth_2027.blif --derivation multiplier_depth_2027.derivation.json --abc yosys-abc
```

Expected output:
```text
{"levels": 10, "lut_count": 5129, "n": 64, "netlist_digest": "sha256:e78f593b6f6aa7f3557ffb29513279ee91bd153adb56f6a99e0a4889edc3e52b", "ok": true, "proof": "heap polynomial identity mod 2^width from the netlist + ABC cec of the final adder against a ripple adder", "square": false}
```
