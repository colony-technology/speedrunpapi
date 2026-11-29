#!/usr/bin/env python3
"""Self-contained structural + bit-parallel spec checker + stock ABC cec verifier for arbiter-size.
Requires Python 3.9+ standard library and stock yosys-abc.
"""
import argparse, hashlib, json, random, subprocess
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


def check_cyclic_spec_sim(ins, outs, luts, batches=64):
    """Checks 64 * 64 = 4,096 random + corner 256-bit (priority, req) vectors against the exact
    128-client cyclic priority-pointer recurrence:
      tok_0 = P[0] | W_top,  tok_i = P[i] | (~R[i-1] & tok_{i-1}),  grant[i] = R[i] & tok_i,  anyGrant = OR(R).
    """
    rng = random.Random(20261128)
    full = (1 << 64) - 1
    for b in range(batches):
        P_v = [0] * 128
        R_v = [0] * 128
        for lane in range(64):
            if b == 0 and lane < 8:
                p_int = (1 << (lane * 17 % 128)) if lane > 0 else 0
                r_int = 0 if lane == 1 else ((1 << 128) - 1 if lane == 2 else rng.getrandbits(128))
            else:
                p_int = (1 << rng.randrange(128)) if rng.randrange(2) else rng.getrandbits(128)
                r_int = rng.getrandbits(128) if rng.randrange(4) else (1 << rng.randrange(128))
            for k in range(128):
                if (p_int >> k) & 1: P_v[k] |= (1 << lane)
                if (r_int >> k) & 1: R_v[k] |= (1 << lane)
        env = {f"priority[{k}]": P_v[k] for k in range(128)}
        env.update({f"req[{k}]": R_v[k] for k in range(128)})
        for o, fan, tt in luts:
            acc = 0
            for r in range(1 << len(fan)):
                if (tt >> r) & 1:
                    m = full
                    for q, v in enumerate(fan):
                        m &= env[v] if ((r >> q) & 1) else (~env[v] & full)
                    acc |= m
            env[o] = acc
        # Compute exact cyclic recurrence:
        w = 0
        for k in range(128):
            w = (P_v[k] | w) & (~R_v[k] & full)
        tok = w
        ag = 0
        for k in range(128):
            tok = P_v[k] | tok
            exp_g = R_v[k] & tok
            assert env[f"grant[{k}]"] == exp_g, f"grant[{k}] mismatch in batch {b}"
            tok = tok & (~R_v[k] & full)
            ag |= R_v[k]
        assert env["anyGrant"] == ag, f"anyGrant mismatch in batch {b}"
    return batches * 64


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--netlist", type=Path, required=True)
    ap.add_argument("--orig", type=Path, required=True)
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
    nsim = check_cyclic_spec_sim(ins, outs, luts)
    p = subprocess.run([args.abc, "-c", f"cec {args.orig} {args.netlist}"], capture_output=True, text=True, check=True)
    assert "Networks are equivalent" in p.stdout, p.stdout
    print(json.dumps({
        "ok": True,
        "sha256": sha,
        "luts": len(luts),
        "n0": n0,
        "n1": n1,
        "n2": n2,
        "levels": max_lv,
        "spec_sim_vectors": nsim,
        "abc_cec_orig": True,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
