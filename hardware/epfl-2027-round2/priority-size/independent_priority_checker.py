#!/usr/bin/env python3
"""Self-contained solver-free 2^128 Kleene ternary verifier + stock ABC cec checker for priority-size.
Requires Python 3.9+ standard library (and optionally stock yosys-abc for direct BLIF cross-check).
"""
import argparse, hashlib, json, subprocess
from pathlib import Path


def parse_blif(path: Path):
    txt = path.read_text()
    lines = []
    for raw in txt.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if lines and lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1].strip() + " " + s
        else:
            lines.append(s)
    ins, outs, luts = [], [], []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith(".inputs "):
            ins.extend(ln.split()[1:])
        elif ln.startswith(".outputs "):
            outs.extend(ln.split()[1:])
        elif ln.startswith(".names "):
            toks = ln.split()[1:]
            fan, out = toks[:-1], toks[-1]
            assert len(fan) <= 6, f"LUT {out} has {len(fan)} > 6 inputs"
            rows = []
            pol = 1
            i += 1
            while i < len(lines) and not lines[i].startswith("."):
                parts = lines[i].split()
                if len(parts) == 2 and parts[1] in ("0", "1"):
                    rows.append(parts[0])
                    pol = int(parts[1])
                elif len(parts) == 1 and parts[0] in ("0", "1"):
                    rows.append("")
                    pol = int(parts[0])
                i += 1
            tt = 0
            for r in range(1 << len(fan)):
                bits = "".join("1" if (r >> q) & 1 else "0" for q in range(len(fan)))
                hit = any(all(rc == "-" or rc == bc for rc, bc in zip(row, bits)) for row in rows)
                if (hit if pol == 1 else (not hit)):
                    tt |= (1 << r)
            luts.append((out, fan, tt))
            continue
        i += 1
    # Topologically sort `luts`:
    by_o = {o: (o, f, t) for o, f, t in luts}
    vis, ordered = set(ins), []
    def dfs(w):
        if w in vis or w not in by_o:
            return
        vis.add(w)
        for v in by_o[w][1]:
            dfs(v)
        ordered.append(by_o[w])
    for o, _, _ in luts:
        dfs(o)
    return ins, outs, ordered


def kleene_eval_all_2_128(ins, outs, luts):
    """Partitions all 2^128 inputs into 129 exact disjoint cubes:
      - Cube -1: A[0..127] = 0 -> P[6..0] = 0, F = 0
      - Cube k (k = 0..127): A[127..k+1] = 0, A[k] = 1, A[0..k-1] = X -> P[6..0] = k, F = 1
    Evaluates every LUT in 3-valued Kleene logic (`0`, `1`, `X=2`): if every PO resolves to
    a crisp `0` or `1` matching the spec on all 129 cubes, equivalence holds on ALL 2^128 inputs!
    """
    assert len(ins) == 128 and len(outs) == 8
    for cube in range(-1, 128):
        env = {}
        for idx, nm in enumerate(ins):
            if cube == -1:
                env[nm] = 0
            elif idx > cube:
                env[nm] = 0
            elif idx == cube:
                env[nm] = 1
            else:
                env[nm] = 2  # `X` (arbitrary 0 or 1!)
        for out, fan, tt in luts:
            x_pos = [q for q, v in enumerate(fan) if env[v] == 2]
            base_r = sum((env[v] << q) for q, v in enumerate(fan) if env[v] == 1)
            seen0 = seen1 = False
            for m in range(1 << len(x_pos)):
                r = base_r
                for bit_i, qp in enumerate(x_pos):
                    if (m >> bit_i) & 1:
                        r |= (1 << qp)
                if (tt >> r) & 1:
                    seen1 = True
                else:
                    seen0 = True
                if seen0 and seen1:
                    break
            env[out] = 2 if (seen0 and seen1) else (1 if seen1 else 0)
        if cube == -1:
            exp = [0] * 7 + [0]
        else:
            exp = [(cube >> b) & 1 for b in range(7)] + [1]
        got = [env[o] for o in outs]
        assert got == exp, f"Cube {cube} failed Kleene proof: got {got} != {exp}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--netlist", type=Path, required=True)
    ap.add_argument("--orig", type=Path, default=None)
    ap.add_argument("--abc", default="yosys-abc")
    args = ap.parse_args()
    raw = args.netlist.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    ins, outs, luts = parse_blif(args.netlist)
    n0 = sum(1 for _, f, _ in luts if len(f) == 0)
    n1 = sum(1 for _, f, _ in luts if len(f) == 1)
    n2 = sum(1 for _, f, _ in luts if len(f) >= 2)
    lv = {v: 0 for v in ins}
    for o, f, _ in luts:
        lv[o] = 1 + max([lv[v] for v in f] + [0])
    max_lv = max(lv[o] for o in outs)
    kleene_eval_all_2_128(ins, outs, luts)
    cec_ok = None
    if args.orig is not None:
        p = subprocess.run([args.abc, "-c", f"cec {args.orig} {args.netlist}"], capture_output=True, text=True, check=True)
        assert "Networks are equivalent" in p.stdout, p.stdout
        cec_ok = True
    print(json.dumps({
        "ok": True,
        "sha256": sha,
        "luts": len(luts),
        "n0": n0,
        "n1": n1,
        "n2": n2,
        "levels": max_lv,
        "kleene_cubes_2_128": 129,
        "abc_cec_orig": cec_ok,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
