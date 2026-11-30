#!/usr/bin/env python3
"""100% stock-ABC cutpoint verification of hyp-size (all 49 blocks + all 128 sqrt rows = 21,142 LUTs)."""
import argparse, hashlib, json, os, random, re, shutil, subprocess, sys, tempfile, time
from collections import defaultdict
from itertools import combinations, permutations
from pathlib import Path

_ap = argparse.ArgumentParser(description="184-piece stock-ABC cutpoint verifier for hyp_size_2027.blif")
_ap.add_argument("--blif", required=True, help="Path to hyp_size_2027.blif")
_ap.add_argument("--derivation", required=True, help="Path to hyp_size_2027.derivation.json")
_ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
_ap.add_argument("--out", default=None, help="Optional directory to write summary.json")
_args = _ap.parse_args()

_td = tempfile.TemporaryDirectory(prefix="epfl_hyp_size_")
W = Path(_td.name)
OUT = Path(_args.out) if _args.out else W
OUT.mkdir(parents=True, exist_ok=True)
ABC = _args.abc

def _expand_blif_cover(k: int, raw_rows, out_name: str):
    """Expand BLIF .names cover rows (honouring on-set '1', off-set '0', '-' don't-cares,
    and 0-input constants) into the exact canonical sorted list of on-set minterm strings."""
    if not raw_rows:
        return []
    pol = raw_rows[0][1]
    if pol not in ("0", "1"):
        raise ValueError(f"BLIF LUT {out_name}: invalid cover output polarity {pol!r}")
    if k == 0:
        for pat, p in raw_rows:
            if p != pol or pat != "":
                raise ValueError(f"BLIF LUT {out_name}: invalid constant cover row {(pat, p)!r}")
        return [""] if pol == "1" else []
    mask = 0
    for pat, p in raw_rows:
        if p != pol:
            raise ValueError(f"BLIF LUT {out_name}: mixed on-set and off-set cover rows")
        if len(pat) != k:
            raise ValueError(f"BLIF LUT {out_name}: cover width {len(pat)} != fanin {k}")
        if "-" not in pat:
            r = 0
            for i, ch in enumerate(pat):
                if ch == "1":
                    r |= (1 << i)
                elif ch != "0":
                    raise ValueError(f"BLIF LUT {out_name}: invalid cover pattern {pat!r}")
            mask |= (1 << r)
        else:
            fixed_mask = 0
            fixed_val = 0
            for i, ch in enumerate(pat):
                if ch == "1":
                    fixed_mask |= (1 << i)
                    fixed_val |= (1 << i)
                elif ch == "0":
                    fixed_mask |= (1 << i)
                elif ch != "-":
                    raise ValueError(f"BLIF LUT {out_name}: invalid cover pattern {pat!r}")
            for r in range(1 << k):
                if (r & fixed_mask) == fixed_val:
                    mask |= (1 << r)
    if pol == "0":
        mask ^= (1 << (1 << k)) - 1
    ons = []
    m = mask
    while m:
        lsb = m & -m
        r = lsb.bit_length() - 1
        ons.append("".join("1" if (r >> i) & 1 else "0" for i in range(k)))
        m ^= lsb
    ons.sort()
    return ons

def parse_blif(raw: bytes):
    text = raw.decode("ascii").replace("\\\n", " ")
    inputs, outputs, tables = [], [], {}
    cur, cur_ins, cur_rows = None, None, []
    def flush():
        nonlocal cur, cur_ins, cur_rows
        if cur is not None:
            tables[cur] = (cur_ins, _expand_blif_cover(len(cur_ins), cur_rows, cur))
            cur, cur_ins, cur_rows = None, None, []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        t = line.split()
        if not t: continue
        if t[0] == ".inputs": flush(); inputs += t[1:]
        elif t[0] == ".outputs": flush(); outputs += t[1:]
        elif t[0] == ".names":
            flush()
            if len(t) < 2: raise ValueError("malformed .names directive")
            cur = t[-1]
            cur_ins = t[1:-1]
            assert cur not in tables and len(cur_ins) <= 6
            cur_rows = []
        elif t[0] in (".model", ".end"): flush()
        elif t[0].startswith("."): raise ValueError(t[0])
        else:
            if cur is None: raise ValueError(f"cover row outside .names block: {line!r}")
            if len(cur_ins) == 0:
                if len(t) != 1: raise ValueError(f"BLIF LUT {cur}: malformed constant row {t!r}")
                cur_rows.append(("", t[0]))
            else:
                if len(t) != 2: raise ValueError(f"BLIF LUT {cur}: malformed cover row {t!r}")
                cur_rows.append((t[0], t[1]))
    flush()
    return inputs, outputs, tables

safe = lambda v: re.sub(r"[\[\]!]", "_", v)

class BlifBuilder:
    def __init__(self, inputs):
        self.inputs = list(inputs); self.gates = []; self.cnt = 0; self._c0 = None; self._c1 = None
    def fresh(self, pfx="t"): self.cnt += 1; return f"{pfx}_{self.cnt}"
    def const(self, v):
        if v == 0:
            if self._c0 is None: self._c0 = self.fresh("c0"); self.gates.append((self._c0, [], []))
            return self._c0
        if self._c1 is None: self._c1 = self.fresh("c1"); self.gates.append((self._c1, [], ["1"]))
        return self._c1
    def buf(self, a, out=None): w = out or self.fresh("b"); self.gates.append((w, [a], ["1 1"])); return w
    def inv(self, a, out=None): w = out or self.fresh("n"); self.gates.append((w, [a], ["0 1"])); return w
    def and2(self, a, b, out=None): w = out or self.fresh("a"); self.gates.append((w, [a, b], ["11 1"])); return w
    def xor2(self, a, b, out=None): w = out or self.fresh("x"); self.gates.append((w, [a, b], ["10 1", "01 1"])); return w
    def xnor2(self, a, b, out=None): w = out or self.fresh("xn"); self.gates.append((w, [a, b], ["00 1", "11 1"])); return w
    def mux(self, s, t, f, out=None): w = out or self.fresh("m"); self.gates.append((w, [s, t, f], ["11- 1", "0-1 1"])); return w
    def ha(self, a, b): return self.xor2(a, b), self.and2(a, b)
    def fa(self, a, b, c):
        s = self.fresh("fas"); co = self.fresh("fac")
        self.gates.append((s, [a, b, c], ["100 1", "010 1", "001 1", "111 1"]))
        self.gates.append((co, [a, b, c], ["11- 1", "1-1 1", "-11 1"]))
        return s, co
    def add_ripple(self, A, B, width, cin=None):
        c0 = self.const(0); S = []; carry = cin
        for i in range(width):
            a = A[i] if i < len(A) else c0; b = B[i] if i < len(B) else c0
            if a == c0 and b == c0 and carry is None: S.append(c0); continue
            if a == c0 and carry is None: S.append(b); continue
            if b == c0 and carry is None: S.append(a); continue
            if carry is None: s, carry = self.ha(a, b)
            elif a == c0: s, carry = self.ha(b, carry)
            elif b == c0: s, carry = self.ha(a, carry)
            else: s, carry = self.fa(a, b, carry)
            S.append(s)
        return S
    def add_cols(self, cols, width):
        c0 = self.const(0)
        C = [list(cols[i]) if i < len(cols) else [] for i in range(width)]
        out = []
        for i in range(width):
            while len(C[i]) >= 3:
                x, y, z = C[i].pop(0), C[i].pop(0), C[i].pop(0)
                s, co = self.fa(x, y, z); C[i].append(s)
                if i + 1 < width: C[i + 1].append(co)
            if len(C[i]) == 2:
                x, y = C[i].pop(0), C[i].pop(0)
                s, co = self.ha(x, y); C[i].append(s)
                if i + 1 < width: C[i + 1].append(co)
            out.append(C[i][0] if C[i] else c0)
        return out
    def sub_with_borrow(self, A, B):
        n = len(A); D = []; brw = None
        for i in range(n):
            a, b = A[i], B[i]
            if brw is None:
                d = self.xor2(a, b); bo = self.fresh("bo"); self.gates.append((bo, [a, b], ["01 1"]))
            else:
                d = self.fresh("sd"); bo = self.fresh("sbo")
                self.gates.append((d, [a, b, brw], ["100 1", "010 1", "001 1", "111 1"]))
                self.gates.append((bo, [a, b, brw], ["01- 1", "0-1 1", "-11 1"]))
            D.append(d); brw = bo
        return D, brw
    def neg_twos(self, A, width):
        c0 = self.const(0); c1 = self.const(1)
        invA = [self.inv(A[i] if i < len(A) else c0) for i in range(width)]
        return self.add_ripple(invA, [c0] * width, width, cin=c1)
    def sym_square(self, A, out_w):
        n = len(A); c0 = self.const(0); acc = [c0] * out_w
        for j in range(n):
            row = [c0] * out_w
            if 2 * j < out_w: row[2 * j] = A[j]
            for i in range(j + 1, n):
                if i + j + 1 < out_w: row[i + j + 1] = self.and2(A[i], A[j])
            acc = self.add_ripple(acc, row, out_w)
        return acc
    def mul_2bit(self, x0, x1, Y):
        c0 = self.const(0)
        r0 = [self.and2(x0, y) for y in Y] + [c0, c0]
        r1 = [c0] + [self.and2(x1, y) for y in Y] + [c0]
        return self.add_ripple(r0, r1, len(Y) + 2)
    def write(self, path, outputs):
        lines = [".model m", ".inputs " + " ".join(self.inputs), ".outputs " + " ".join(outputs)]
        for o, vs, rows in self.gates:
            if not rows: lines.append(".names " + o)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")

def run_cec(f1, f2, label, timeout=120):
    t0 = time.time()
    try:
        p = subprocess.run([ABC, "-c", f"cec {f1} {f2}"], capture_output=True, text=True, timeout=timeout)
        dt = time.time() - t0
        out = (p.stdout + p.stderr).strip()
        eq = (p.returncode == 0) and ("Networks are equivalent" in out)
    except subprocess.TimeoutExpired:
        dt = time.time() - t0; out = "TIMEOUT"; eq = False
    tail = " | ".join(out.splitlines()[-2:]) if out else ""
    print(f"[{label}] eq={eq} time={dt:.3f}s :: {tail}", flush=True)
    return {"label": label, "eq": eq, "seconds": round(dt, 3), "tail": tail}

def write_ours(path, pi_names, out_atoms, luts, tables, atom_in_map=None):
    lines = [".model m", ".inputs " + " ".join(pi_names), ".outputs " + " ".join(p for p, _ in out_atoms)]
    if atom_in_map:
        for net_w, pi_w, inv in atom_in_map:
            lines.append(f".names {pi_w} {safe(net_w)}\n{'0' if inv else '1'} 1")
    for o in luts:
        vs, rows = tables[o]
        if not rows: lines.append(".names " + safe(o))
        else:
            lines.append(".names " + " ".join([safe(v) for v in vs] + [safe(o)]))
            lines.extend((r + " 1" if vs else "1") for r in rows)
    for port, a in out_atoms:
        if a is None or a == 0: lines.append(f".names {port}")
        elif a == 1: lines.append(f".names {port}\n1")
        elif a.startswith("!"): lines.append(f".names {safe(a[1:])} {port}\n0 1")
        else: lines.append(f".names {safe(a)} {port}\n1 1")
    lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")

raw = Path(_args.blif).read_bytes()
blif_sha = hashlib.sha256(raw).hexdigest()
cert = json.loads(Path(_args.derivation).read_text())
inputs, outputs, tables = parse_blif(raw)
m = cert["m"]
words = {"A": [f"a[{i}]" for i in range(m)], "B": [f"b[{i}]" for i in range(m)]}
results = []; used = set()

def verify_b0_3piece(blk, op_atoms):
    """3-piece stock-ABC verification of canonical 32-bit squarer b0 (548 LUTs):
       1. b0.streams    (276 LUTs): 5 diagonal 6-bit squares + 15 2-bit x tail products
       2. b0.comp       (200 LUTs): 74 <=6-input GPC cells verified in one batched cec call
       3. b0.ripple_top  (72 LUTs): final ripple adder out[7..63] + 15-LUT top cols 55..63
    """
    bluts = list(blk["luts"]); bset = set(bluts)
    pi_names = [f"in_{i}" for i in range(32)]
    atom_in_map = []; net_to_pi = {}
    for i, a in enumerate(op_atoms):
        inv = a.startswith("!"); w = a[1:] if inv else a
        atom_in_map.append((w, f"in_{i}", inv)); net_to_pi[w] = f"in_{i}"
    # Map logical a[i] wire name (here literally a[i] for b0)
    a_wires = [a.lstrip("!") for a in op_atoms]
    a_idx_of = {w: i for i, w in enumerate(a_wires)}

    rng = random.Random(42); NSIM = 128; FULL = (1 << NSIM) - 1
    As = [rng.getrandbits(32) for _ in range(NSIM)]
    env = {}
    for i, a in enumerate(op_atoms):
        inv = a.startswith("!"); w = a[1:] if inv else a
        env[w] = sum((1 << t) for t, x in enumerate(As) if (x >> i) & 1) ^ (FULL if inv else 0)
    for o in bluts:
        vs, rows = tables[o]; acc = 0
        for r in rows:
            tc = FULL
            for v, ch in zip(vs, r): tc &= env[v] if ch == "1" else (~env[v] & FULL)
            acc |= tc
        env[o] = acc
    sig = {0: (None, 0), FULL: (1, 0)}
    for o in bluts:
        sig.setdefault(env[o], (o, 0)); sig.setdefault(env[o] ^ FULL, (o, 1))
    def bm(xs, b): return sum((1 << t) for t, x in enumerate(xs) if (x >> b) & 1)

    stream_defs = []; found_luts = set(); col_items = defaultdict(list)
    for k in range(6):
        lo = 6 * k; hi = min(32, 6 * (k + 1))
        vals = [((x >> lo) & ((1 << (hi - lo)) - 1)) ** 2 for x in As]
        bits = []
        for b in range(2 * (hi - lo)):
            v = bm(vals, b); col = 12 * k + b
            f = sig.get(v)
            if f and f[0] in bset:
                found_luts.add(f[0]); col_items[col].append(("wire", f[0], f[1]))
            elif v != 0:
                col_items[col].append(("diag_bit", (lo, hi, b), 0))
            bits.append((b, col, f))
        stream_defs.append(("diag", (lo, hi), bits))
        rest_lo = 6 * (k + 1)
        if rest_lo < 32:
            for s in range(lo, hi, 2):
                vals2 = [((x >> s) & 3) * (x >> rest_lo) for x in As]
                bits2 = []; prev = None; top_b = 32 - rest_lo + 1
                for b in range(32 - rest_lo + 2):
                    v = bm(vals2, b); col = s + rest_lo + 1 + b
                    f = sig.get(v)
                    if f and f[0] in bset:
                        found_luts.add(f[0]); col_items[col].append(("wire", f[0], f[1]))
                        prev = (f[0], f[1])
                    else:
                        if b == top_b and prev is not None and rest_lo < 30:
                            col_items[col].append(("mul2_top", (s, prev[0], prev[1]), 0))
                        else:
                            col_items[col].append(("mul2_bit", (s, rest_lo, b), 0))
                        prev = None
                    bits2.append((b, col, f))
                stream_defs.append(("mul2", (s, rest_lo), bits2))

    stream_cone = set()
    def ac(w):
        if w in stream_cone or w not in bset: return
        stream_cone.add(w)
        for v in tables[w][0]: ac(v)
    for w in found_luts: ac(w)
    stream_luts = [o for o in bluts if o in stream_cone]

    # --- Piece 1: b0.streams ---
    bb1 = BlifBuilder(pi_names)
    ours_outs = []; ref_outs = []
    for kind, params, bits in stream_defs:
        rb = bb1.sym_square(pi_names[params[0]:params[1]], 2 * (params[1] - params[0])) if kind == "diag" else bb1.mul_2bit(pi_names[params[0]], pi_names[params[0] + 1], pi_names[params[1]:32])
        for b, col, f in bits:
            if f and f[0] in bset:
                w, pol = f; oname = f"s_{len(ours_outs)}"
                ours_outs.append((oname, ("!" + w) if pol else w))
                bb1.buf(rb[b], out=oname); ref_outs.append(oname)
    write_ours(W / "b0_p1_ours.blif", pi_names, ours_outs, stream_luts, tables, atom_in_map)
    bb1.write(W / "b0_p1_ref.blif", ref_outs)
    r1 = run_cec(W / "b0_p1_ours.blif", W / "b0_p1_ref.blif", f"rad:{blk['id']}.streams({len(stream_luts)}L)", timeout=120)

    # --- Piece 2: b0.comp (74 GPC cells, 200 LUTs) ---
    ripple_luts = [blk["out"][c].lstrip("!") for c in range(7, 64)]
    ripple_set = set(ripple_luts)
    comp_luts = [o for o in bluts if o not in stream_cone and o not in ripple_set]
    groups = defaultdict(list)
    for o in comp_luts: groups[tuple(sorted(tables[o][0]))].append(o)
    g_keys = sorted(groups.keys(), key=len, reverse=True)
    merged = []; used_g = set()
    for k in g_keys:
        if k in used_g: continue
        ks = set(k); outs = list(groups[k]); used_g.add(k)
        for k2 in g_keys:
            if k2 in used_g: continue
            if set(k2) < ks: outs.extend(groups[k2]); used_g.add(k2)
        merged.append((sorted(ks), sorted(outs)))
    out_to_g = {o: idx for idx, (_, outs) in enumerate(merged) for o in outs}
    order = []; seen = set()
    def vis(idx):
        if idx in seen: return
        seen.add(idx)
        for v in merged[idx][0]:
            if v in out_to_g: vis(out_to_g[v])
        order.append(idx)
    for i in range(len(merged)): vis(i)

    def item_deps(it):
        kind, data, pol = it
        if kind == "wire": return {data}
        if kind == "mul2_top": return {a_wires[data[0]], a_wires[data[0] + 1], a_wires[31], data[1]}
        if kind == "diag_bit":
            lo, hi, b = data
            if b == 0: return {a_wires[lo]}
            if b == 2: return {a_wires[lo], a_wires[lo + 1]}
            return {a_wires[i] for i in range(lo, hi)}
        if kind == "mul2_bit":
            s, rest_lo, b = data
            if b == 0: return {a_wires[s], a_wires[rest_lo]}
            if b == 1 and rest_lo + 1 < 32: return {a_wires[s], a_wires[s + 1], a_wires[rest_lo], a_wires[rest_lo + 1]}
            return {a_wires[s], a_wires[s + 1]} | {a_wires[i] for i in range(rest_lo, 32)}

    def eval_item_on_env(it, e):
        kind, data, pol = it
        if kind == "wire": return e[data] ^ pol
        if kind == "mul2_top":
            s, pw, ppol = data
            return e[a_wires[s]] & e[a_wires[s + 1]] & e[a_wires[31]] & (1 ^ (e[pw] ^ ppol))
        if kind == "diag_bit":
            lo, hi, b = data
            x = sum((e.get(a_wires[i], 0) << (i - lo)) for i in range(lo, hi))
            return ((x * x) >> b) & 1
        if kind == "mul2_bit":
            s, rest_lo, b = data
            x = e[a_wires[s]] + 2 * e.get(a_wires[s + 1], 0)
            y = sum((e.get(a_wires[i], 0) << (i - rest_lo)) for i in range(rest_lo, 32))
            return ((x * y) >> b) & 1

    def eval_lut_on_env(o, e):
        vs, ons = tables[o]
        key = "".join("1" if e[v] else "0" for v in vs)
        return 1 if key in ons else 0

    comp_cells = [] # (ins, outs, c0, chosen_cands, perm, pmask)
    comp_luts_matched = []; top_luts = list(ripple_luts)
    for idx in order:
        ins, outs = merged[idx]; ins_set = set(ins)
        cands = [(c, ii, it) for c in range(64) for ii, it in enumerate(col_items[c]) if item_deps(it) <= ins_set]
        k = len(ins); m_out = len(outs)
        envs = [{ins[i]: (r >> i) & 1 for i in range(k)} for r in range(1 << k)]
        out_vecs = [[eval_lut_on_env(o, e) for e in envs] for o in outs]
        cand_vecs = [[eval_item_on_env(it, e) for e in envs] for _, _, it in cands]
        found = None
        for sz in range(len(cands), 0, -1):
            for sub in combinations(range(len(cands)), sz):
                c0 = min(cands[j][0] for j in sub)
                if max(cands[j][0] for j in sub) - c0 > 2: continue
                rhs = [sum(cand_vecs[j][r] << (cands[j][0] - c0) for j in sub) for r in range(1 << k)]
                for perm in permutations(range(m_out)):
                    for pmask in range(1 << m_out):
                        diffs = {sum(((out_vecs[perm[b]][r] ^ ((pmask >> b) & 1)) << b) for b in range(m_out)) - rhs[r] for r in range(1 << k)}
                        if len(diffs) == 1 and next(iter(diffs)) == 0:
                            found = (c0, sub, perm, pmask); break
                    if found: break
                if found: break
            if found: break
        if found:
            c0, sub, perm, pmask = found
            chosen = [(cands[j][0], cands[j][2]) for j in sub]
            comp_cells.append((ins, outs, c0, chosen, perm, pmask))
            comp_luts_matched.extend(outs)
            for c_r, ii_r in sorted([(cands[j][0], cands[j][1]) for j in sub], reverse=True): col_items[c_r].pop(ii_r)
            for b in range(m_out):
                o = outs[perm[b]]; pol = (pmask >> b) & 1
                col_items[c0 + b].append(("wire", o, pol))
        else:
            top_luts.extend(outs)

    # Batch-verify ALL comp_cells in ONE stock ABC cec call!
    comp_in_wires = sorted(set(a_wires) | {v for ins, _, _, _, _, _ in comp_cells for v in ins})
    comp_pi_map = {w: f"cp_{i}" for i, w in enumerate(comp_in_wires)}
    comp_pis = [comp_pi_map[w] for w in comp_in_wires]
    bb_c = BlifBuilder(comp_pis)
    raw_c_cache = {}
    def mat_item_bb(bb, wmap, it):
        kind, data, pol = it
        if kind == "wire":
            sig_w = wmap[data]; return bb.inv(sig_w) if pol else sig_w
        if kind == "mul2_top":
            s, pw, ppol = data
            not_prev = wmap[pw] if ppol else bb.inv(wmap[pw])
            return bb.and2(bb.and2(wmap[a_wires[s]], wmap[a_wires[s + 1]]), bb.and2(wmap[a_wires[31]], not_prev))
        if kind == "diag_bit":
            lo, hi, b = data
            key = (id(bb), "diag", lo, hi)
            if key not in raw_c_cache: raw_c_cache[key] = bb.sym_square([wmap[a_wires[i]] for i in range(lo, hi)], 2 * (hi - lo))
            return raw_c_cache[key][b]
        if kind == "mul2_bit":
            s, rest_lo, b = data
            key = (id(bb), "mul2", s, rest_lo)
            if key not in raw_c_cache: raw_c_cache[key] = bb.mul_2bit(wmap[a_wires[s]], wmap[a_wires[s + 1]], [wmap[a_wires[i]] for i in range(rest_lo, 32)])
            return raw_c_cache[key][b]

    ours_c_lines = [".model m", ".inputs " + " ".join(comp_pis)]
    ours_c_outs = []; ref_c_outs = []; ours_c_gates = []
    for ci, (ins, outs, c0, chosen, perm, pmask) in enumerate(comp_cells):
        m_out = len(outs)
        cols_loc = [[] for _ in range(m_out)]
        for cc, it in chosen:
            cols_loc[cc - c0].append(mat_item_bb(bb_c, comp_pi_map, it))
        ref_bits = bb_c.add_cols(cols_loc, m_out)
        for b in range(m_out):
            o = outs[perm[b]]; pol = (pmask >> b) & 1
            oname = f"g{ci}_{b}"
            # Emit ours LUT directly using comp_pi_map!
            vs, rows = tables[o]
            vs_mapped = [comp_pi_map[v] for v in vs]
            if pol == 0:
                ours_c_gates.append((oname, vs_mapped, [r + " 1" for r in rows]))
            else:
                tmp = f"t_{oname}"
                ours_c_gates.append((tmp, vs_mapped, [r + " 1" for r in rows]))
                ours_c_gates.append((oname, [tmp], ["0 1"]))
            ours_c_outs.append(oname)
            bb_c.buf(ref_bits[b], out=oname); ref_c_outs.append(oname)
    ours_c_lines.append(".outputs " + " ".join(ours_c_outs))
    for o, vs, rows in ours_c_gates:
        if not rows: ours_c_lines.append(".names " + o)
        else: ours_c_lines.append(".names " + " ".join(vs + [o])); ours_c_lines.extend(rows)
    ours_c_lines.append(".end")
    (W / "b0_p2_ours.blif").write_text("\n".join(ours_c_lines) + "\n")
    bb_c.write(W / "b0_p2_ref.blif", ref_c_outs)
    r2 = run_cec(W / "b0_p2_ours.blif", W / "b0_p2_ref.blif", f"rad:{blk['id']}.comp({len(comp_cells)}g,{len(comp_luts_matched)}L)", timeout=120)

    # --- Piece 3: b0.ripple_top (72 LUTs: out[7..63] + top cols 55..63!) ---
    # Inputs: all a_wires + all col_items wires (from cols 0..63)!
    top_cut_wires = sorted({it[1] for c in range(64) for it in col_items[c] if it[0] == "wire"})
    p3_pis = list(pi_names) + [f"tw_{i}" for i in range(len(top_cut_wires))]
    p3_wmap = {a_wires[i]: pi_names[i] for i in range(32)}
    p3_in_map = list(atom_in_map)
    for i, w in enumerate(top_cut_wires):
        p3_wmap[w] = f"tw_{i}"; p3_in_map.append((w, f"tw_{i}", False))
    # Preserve topological order of top_luts from bluts!
    top_set = set(top_luts)
    top_luts_ord = [o for o in bluts if o in top_set]
    write_ours(W / "b0_p3_ours.blif", p3_pis, [(f"o{c}", blk["out"][c]) for c in range(64)], top_luts_ord, tables, p3_in_map)
    bb3 = BlifBuilder(p3_pis)
    cols_p3 = [[] for _ in range(64)]
    for c in range(64):
        for it in col_items[c]:
            cols_p3[c].append(mat_item_bb(bb3, p3_wmap, it))
    out_p3 = bb3.add_cols(cols_p3, 64)
    for c in range(64): bb3.buf(out_p3[c], out=f"o{c}")
    bb3.write(W / "b0_p3_ref.blif", [f"o{c}" for c in range(64)])
    r3 = run_cec(W / "b0_p3_ours.blif", W / "b0_p3_ref.blif", f"rad:{blk['id']}.ripple_top({len(top_luts_ord)}L)", timeout=120)

    assert len(stream_luts) + len(comp_luts_matched) + len(top_luts_ord) == len(bluts)
    return [r1, r2, r3]

def verify_b48_chunks(blk, op_atoms_list):
    """6-chunk carry-telescoping stock-ABC verification of 6-operand 256-bit adder b48 (607 LUTs)."""
    luts48 = list(blk["luts"]); outs48 = [a.lstrip("!") for a in blk["out"]]; outs48_set = set(outs48)
    non_out = [o for o in luts48 if o not in outs48_set]
    shifts = [0, 128, 64, 0, 128, 64]
    ext_col = {} # wire -> col
    col_ops = [[] for _ in range(256)] # col -> list of (wire, inv)
    for atoms, sh in zip(op_atoms_list, shifts):
        for i, a in enumerate(atoms):
            if a is None or a == 0: continue
            if a == 1: col_ops[sh + i].append((1, False)); continue
            inv = a.startswith("!"); w = a[1:] if inv else a
            ext_col[w] = sh + i
            if sh + i < 256: col_ops[sh + i].append((w, inv))
    # Evaluate all wires of b48 on the all-zeros operand input (for canonical c_out(0)=0 polarity!)
    z_env = {}
    for atoms in op_atoms_list:
        for a in atoms:
            if a is None or a in (0, 1): continue
            inv = a.startswith("!"); w = a[1:] if inv else a
            z_env[w] = 1 if inv else 0
    for o in luts48:
        vs, rows = tables[o]
        key = "".join("1" if z_env[v] else "0" for v in vs)
        z_env[o] = 1 if key in rows else 0

    lut_col = {outs48[c]: c for c in range(256)}
    for o in non_out:
        cs = [ext_col[v] for v in tables[o][0] if v in ext_col]
        lut_col[o] = max(cs) if cs else max(lut_col[v] for v in tables[o][0] if v in lut_col) + 1

    boundaries = [0, 64, 96, 128, 160, 192, 256]
    # Precompute boundary carry specs: at B in [64, 96, 128, 160, 192], list of (reader_lut, cross_wires, truth_rows_for_c1)
    def boundary_carries(B):
        if B in (0, 256): return []
        lo_luts = {o for o in luts48 if lut_col[o] < B}
        hi_luts = [o for o in luts48 if lut_col[o] >= B]
        readers = [o for o in hi_luts if any(v in lo_luts or (v in ext_col and ext_col[v] < B) for v in tables[o][0])]
        specs = []
        for r in readers:
            vs, ons = tables[r]; ons_set = set(ons)
            cross = [v for v in vs if v in lo_luts or (v in ext_col and ext_col[v] < B)]
            # c(cross) = lut_r(cross, new=0) ^ lut_r(cross_0, new=0)
            def eval_r(cmap):
                key = "".join("1" if cmap.get(v, 0) else "0" for v in vs)
                return 1 if key in ons_set else 0
            c0_val = eval_r({v: z_env[v] for v in cross})
            k = len(cross); c_rows = []
            for bits in range(1 << k):
                cmap = {cross[j]: (bits >> j) & 1 for j in range(k)}
                if (eval_r(cmap) ^ c0_val) == 1:
                    c_rows.append("".join("1" if (bits >> j) & 1 else "0" for j in range(k)) + " 1")
            specs.append((r, cross, c_rows))
        return specs

    chunk_results = []
    claimed_48 = set()
    for ci in range(len(boundaries) - 1):
        lo, hi = boundaries[ci], boundaries[ci + 1] - 1
        w_chunk = hi - lo + 1
        c_luts = [o for o in luts48 if lo <= lut_col[o] <= hi]
        claimed_48.update(c_luts)
        cin_specs = boundary_carries(lo)
        cout_specs = boundary_carries(hi + 1)

        # Collect all PI wires needed by this chunk (external operands in [lo..hi] + crossing wires of cin_specs)
        pi_wires = []
        pi_set = set()
        def add_pi(w):
            if w not in pi_set and w not in claimed_48:
                pi_set.add(w); pi_wires.append(w)
        # Note: a crossing wire from lo-1 may be in claimed_48 (from previous chunk), so treat any wire not in c_luts as PI!
        c_lut_set = set(c_luts)
        pi_wires = []; pi_set = set()
        def reg_pi(w):
            if w != 1 and w not in c_lut_set and w not in pi_set:
                pi_set.add(w); pi_wires.append(w)
        for _, cross, _ in cin_specs:
            for v in cross: reg_pi(v)
        for c in range(lo, hi + 1):
            for w, _ in col_ops[c]: reg_pi(w)
        for o in c_luts:
            for v in tables[o][0]: reg_pi(v)

        pi_map = {w: f"p{i}" for i, w in enumerate(pi_wires)}
        pi_names = [f"p{i}" for i in range(len(pi_wires))]

        # Build ours BLIF: c_luts + carry-out popcount bits (if hi < 255)
        n_cout = len(cout_specs)
        extra_bits = 0 if hi == 255 else (2 if n_cout >= 2 else 1)
        out_names = [f"o{j}" for j in range(w_chunk + extra_bits)]
        bb_o = BlifBuilder(pi_names)
        w2o = dict(pi_map)
        for o in c_luts:
            vs, rows = tables[o]
            gn = bb_o.fresh("u")
            bb_o.gates.append((gn, [w2o[v] for v in vs], [(r + " 1" if vs else "1") for r in rows]))
            w2o[o] = gn
        for j in range(w_chunk):
            a = blk["out"][lo + j]
            sig = bb_o.inv(w2o[a[1:]]) if a.startswith("!") else w2o[a]
            bb_o.buf(sig, out=f"o{j}")
        if extra_bits > 0:
            cout_sigs = []
            for _, cross, c_rows in cout_specs:
                cw = bb_o.fresh("co")
                bb_o.gates.append((cw, [w2o[v] for v in cross], c_rows))
                cout_sigs.append(cw)
            pop_bits = bb_o.add_cols([cout_sigs] + [[] for _ in range(extra_bits - 1)], extra_bits)
            for j in range(extra_bits): bb_o.buf(pop_bits[j], out=f"o{w_chunk + j}")
        ours_p = W / f"b48_c{ci}_ours.blif"
        bb_o.write(ours_p, out_names)

        # Build ref BLIF: add_cols(cin_sigs at col 0 + operand bits at cols 0..w_chunk-1)
        bb_r = BlifBuilder(pi_names)
        cols_r = [[] for _ in range(w_chunk + extra_bits)]
        for _, cross, c_rows in cin_specs:
            cw = bb_r.fresh("ci")
            bb_r.gates.append((cw, [pi_map[v] for v in cross], c_rows))
            cols_r[0].append(cw)
        for j in range(w_chunk):
            for w, inv in col_ops[lo + j]:
                if w == 1: cols_r[j].append(bb_r.const(1))
                else: cols_r[j].append(bb_r.inv(pi_map[w]) if inv else pi_map[w])
        ref_bits = bb_r.add_cols(cols_r, w_chunk + extra_bits)
        for j in range(w_chunk + extra_bits): bb_r.buf(ref_bits[j], out=f"o{j}")
        ref_p = W / f"b48_c{ci}_ref.blif"
        bb_r.write(ref_p, out_names)
        chunk_results.append(run_cec(ours_p, ref_p, f"rad:b48.chunk_{lo}_{hi}({len(c_luts)}L)", timeout=30))
    assert claimed_48 == set(luts48)
    return chunk_results

def check_block_wiring(label, bluts, declared_in_wires, declared_out_atoms, available_wires):
    missing_in = declared_in_wires - available_wires
    assert not missing_in, f"{label}: cut input(s) not in earlier block outputs or PIs: {sorted(missing_in)[:5]}"
    bset = set(bluts)
    allowed = declared_in_wires | bset
    for o in bluts:
        for v in tables[o][0]:
            assert v in allowed, f"{label}: LUT {o} reads wire {v} outside declared cut inputs"
    state = {}
    def dfs(u):
        st = state.get(u, 0)
        if st == 2: return
        assert st == 0, f"{label}: cycle detected at {u}"
        state[u] = 1
        for v in tables[u][0]:
            if v in bset: dfs(v)
        state[u] = 2
    for o in bluts: dfs(o)
    out_wires = {a.lstrip("!") for a in declared_out_atoms if isinstance(a, str)}
    bad_out = out_wires - allowed
    assert not bad_out, f"{label}: output(s) outside block/inputs: {sorted(bad_out)[:5]}"
    available_wires.update(out_wires)

available_wires = set(inputs)
wired_blocks = 0
b0_ref_path = None
for blk in cert["blocks"]:
    bid = blk["id"]; kind = blk.get("kind", "poly"); width = blk["width"]; out = blk["out"]
    bluts = ([g["lut"] for g in blk["brw_groups"]] + list(blk["sub_luts"])) if kind == "abs_diff" else list(blk["luts"])
    for o in bluts:
        assert o in tables and o not in used; used.add(o)
    pi_names = []; atom_in_map = []; seen_wire = {}; op_pi_vecs = []; op_atoms_list = []
    for op in blk["operands"]:
        atoms = words[op["word"]][op["lo"]:op["hi"]]
        op_atoms_list.append(atoms)
        vec = []
        for a in atoms:
            if a is None or a == 0: vec.append(0)
            elif a == 1: vec.append(1)
            else:
                inv = a.startswith("!"); w = a[1:] if inv else a
                if w not in seen_wire:
                    pn = f"in_{len(pi_names)}"; pi_names.append(pn)
                    seen_wire[w] = (pn, inv); atom_in_map.append((w, pn, inv))
                    vec.append((pn, False))
                else:
                    pn, pi_inv = seen_wire[w]; vec.append((pn, inv != pi_inv))
        op_pi_vecs.append(vec)
    check_block_wiring(f"rad:{bid}", bluts, set(seen_wire.keys()), out, available_wires)
    wired_blocks += 1

    if kind == "poly" and blk["expr"] == [[1, [0, 0]]]:
        ours_p = W / f"{bid}_ours.blif"
        write_ours(ours_p, pi_names, [(f"o{c}", out[c]) for c in range(width)], bluts, tables, atom_in_map)
        if b0_ref_path is None:
            results.extend(verify_b0_3piece(blk, op_atoms_list[0]))
            b0_ref_path = ours_p
        else:
            results.append(run_cec(ours_p, b0_ref_path, f"rad:{bid}_eq_b0(sq32)", timeout=30))
    elif bid == "b48":
        results.extend(verify_b48_chunks(blk, op_atoms_list))
    else:
        ours_p = W / f"{bid}_ours.blif"; ref_p = W / f"{bid}_ref.blif"
        write_ours(ours_p, pi_names, [(f"o{c}", out[c]) for c in range(width)], bluts, tables, atom_in_map)
        bb = BlifBuilder(pi_names); c0 = bb.const(0); c1 = bb.const(1)
        def mat(vec): return [c0 if x == 0 else c1 if x == 1 else (bb.inv(x[0]) if x[1] else x[0]) for x in vec]
        op_sigs = [mat(v) for v in op_pi_vecs]
        if kind == "abs_diff":
            D1, brw = bb.sub_with_borrow(op_sigs[0], op_sigs[1])
            D2, _ = bb.sub_with_borrow(op_sigs[1], op_sigs[0])
            ref_out = [bb.mux(brw, D2[c], D1[c]) for c in range(width)]
        else:
            acc = [c0] * width
            for coeff, idxs in blk["expr"]:
                sig_o = op_sigs[idxs[0]]
                if coeff == 1: acc = bb.add_ripple(acc, sig_o, width)
                elif coeff == -1: acc = bb.add_ripple(acc, bb.neg_twos(sig_o, width), width)
                else:
                    sh = coeff.bit_length() - 1
                    acc = bb.add_ripple(acc, [c0] * sh + sig_o, width)
            ref_out = acc
        for c in range(width): bb.buf(ref_out[c], out=f"o{c}")
        bb.write(ref_p, [f"o{c}" for c in range(width)])
        results.append(run_cec(ours_p, ref_p, f"rad:{bid}({kind},w={width})", timeout=30))
    words[bid] = out

# All 128 non-restoring sqrt rows!
rad = words[cert["blocks"][-1]["id"]]
r_prev, s_prev, q_prev = [], None, []
for k in range(1, m + 1):
    row = cert["rows"][k - 1]; w = k + 2; i = m - k
    rluts = list(row["luts"])
    for o in rluts: assert o in tables and o not in used; used.add(o)
    root = f"hypotenuse[{i}]"
    pi_names = []; atom_in_map = []; seen_wire = {}
    def reg(a):
        if a is None or a == 0: return 0
        if a == 1: return 1
        inv = a.startswith("!"); ww = a[1:] if inv else a
        if ww not in seen_wire:
            pn = f"in_{len(pi_names)}"; pi_names.append(pn); seen_wire[ww] = (pn, inv); atom_in_map.append((ww, pn, inv))
            return (pn, False)
        pn, pi_inv = seen_wire[ww]; return (pn, inv != pi_inv)
    r0_in = reg(rad[2 * i]); r1_in = reg(rad[2 * i + 1])
    rem_in = [reg(r_prev[c]) if c < len(r_prev) else 0 for c in range(w - 2)]
    q_in = [reg(q_prev[k - 2 - j]) if 0 <= k - 2 - j < len(q_prev) else 0 for j in range(w - 2)]
    s_in = reg(s_prev)
    out_atoms = ([(f"o{c}", row["out"][c]) for c in range(w - 1)] + [(f"o{w - 1}", "!" + root)]) if k < m else [(f"o{w - 1}", "!" + root)]
    check_block_wiring(f"sqrt:row_{k:03d}", rluts, set(seen_wire.keys()), [a for _, a in out_atoms], available_wires)
    wired_blocks += 1
    ours_p = W / f"row_{k}_ours.blif"; ref_p = W / f"row_{k}_ref.blif"
    write_ours(ours_p, pi_names, out_atoms, rluts, tables, atom_in_map)
    bb = BlifBuilder(pi_names); c0 = bb.const(0); c1 = bb.const(1)
    def mat1(x): return c0 if x == 0 else c1 if x == 1 else (bb.inv(x[0]) if x[1] else x[0])
    A_vec = [mat1(r0_in), mat1(r1_in)] + [mat1(x) for x in rem_in]
    s_sig = mat1(s_in)
    B_vec = [c1, c1] + [bb.xnor2(mat1(qj), s_sig) for qj in q_in]
    S_vec = bb.add_ripple(A_vec, B_vec, w)
    if k < m:
        for c in range(w): bb.buf(S_vec[c], out=f"o{c}")
        bb.write(ref_p, [f"o{c}" for c in range(w)])
        r_prev = row["out"]
    else:
        bb.buf(S_vec[w - 1], out=f"o{w - 1}")
        bb.write(ref_p, [f"o{w - 1}"])
    results.append(run_cec(ours_p, ref_p, f"sqrt:row_{k:03d}(w={w})", timeout=30))
    q_prev.append(root); s_prev = "!" + root

assert set(outputs) <= available_wires, f"unwired POs: {sorted(set(outputs) - available_wires)[:5]}"
assert used == set(tables), f"unclaimed: {len(set(tables) - used)}"
closed = sum(1 for r in results if r["eq"])
tot_t = round(sum(r["seconds"] for r in results), 3)
print(f"\n=== CUT-MAP WIRING: {wired_blocks} blocks verified (0 undeclared inputs, acyclic, POs covered) ===", flush=True)
print(f"=== HYP-SIZE RESULT: {closed}/{len(results)} closed, total_abc={tot_t}s, all_luts={len(used)} ===", flush=True)
(OUT / "summary.json").write_text(json.dumps({"blif_sha256": blif_sha, "closed": closed, "total": len(results), "seconds": tot_t, "wired_blocks": wired_blocks, "failed": [r for r in results if not r["eq"]], "pieces": results}, indent=2))
assert closed == len(results) and len(results) == 184, f"FAILED: {closed}/{len(results)} pieces closed"
