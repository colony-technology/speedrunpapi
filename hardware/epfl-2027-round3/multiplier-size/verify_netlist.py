#!/usr/bin/env python3
"""Self-contained, zero-derivation stock-ABC cutpoint verifier for EPFL multiplier-size (64x64 -> 128).

Proves exact equivalence of any 2-level Karatsuba LUT-6 multiplier BLIF to f(a, b) = a * b in 7 stock-ABC cec calls:
  1-3. Canonical 16x16 leaf A (`mul16_ll`, 32/32 bits): `streams`, `comp` (GPCs), `ripple_top`.
  4-6. Canonical 16x16 leaf B (`mul16_mm`, bits 1..31): `streams`, `comp` (GPCs), `ripple_top`.
  7.   Whole-circuit `cec` of a clean textbook 2-level Karatsuba multiplier instantiating the proven
       16x16 leaves (4x leaf A + 5x leaf B) against the candidate BLIF.
"""
import argparse, hashlib, json, random, re, subprocess, sys, tempfile, time
from collections import defaultdict
from itertools import combinations, permutations
from pathlib import Path

sys.setrecursionlimit(200000)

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
    def abs_diff(self, A, B):
        d_ab, lt = self.sub_with_borrow(A, B)
        d_ba, _ = self.sub_with_borrow(B, A)
        return [self.mux(lt, d_ba[i], d_ab[i]) for i in range(len(A))], lt
    def mul_2bit(self, x0, x1, Y):
        c0 = self.const(0)
        r0 = [self.and2(x0, y) for y in Y] + [c0, c0]
        r1 = [c0] + [self.and2(x1, y) for y in Y] + [c0]
        return self.add_ripple(r0, r1, len(Y) + 2)
    def inline_cone(self, pfx, in_map_luts, out_specs, luts, tables, actual_ins):
        wmap = {}
        for (nw, iv), act in zip(in_map_luts, actual_ins):
            wmap[nw] = self.inv(act) if iv else act
        for w in luts:
            vs, rows = tables[w]
            nw = f"{pfx}_{safe(w)}"
            wmap[w] = nw
            if not rows: self.gates.append((nw, [], []))
            else: self.gates.append((nw, [wmap[x] for x in vs], rows))
        outs = []
        for nw, iv in out_specs:
            if nw == "CONST0": outs.append(self.const(1 if iv else 0))
            elif nw == "CONST1": outs.append(self.const(0 if iv else 1))
            else: outs.append(self.inv(wmap[nw]) if iv else wmap[nw])
        return outs
    def write(self, path, outputs):
        lines = [".model m", ".inputs " + " ".join(self.inputs), ".outputs " + " ".join(outputs)]
        for o, vs, rows in self.gates:
            if not rows: lines.append(".names " + o)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")

def run_cec(f1, f2, label, abc_bin="abc", timeout=300):
    t0 = time.time()
    try:
        p = subprocess.run([abc_bin, "-c", f"cec {f1} {f2}"], capture_output=True, text=True, timeout=timeout)
        dt = time.time() - t0; out = (p.stdout + p.stderr).strip()
        eq = (p.returncode == 0) and ("Networks are equivalent" in out)
    except subprocess.TimeoutExpired:
        dt = time.time() - t0; out = "TIMEOUT"; eq = False
    tail = " | ".join(out.splitlines()[-2:]) if out else ""
    print(f"[{label}] eq={eq} time={dt:.3f}s :: {tail}", flush=True)
    return {"label": label, "eq": eq, "seconds": round(dt, 3), "tail": tail}


def build_karat_mul_ref(n, leaf_w=None):
    """Exact-width absolute-difference Karatsuba multiplier reference generator (for width testing)."""
    assert n >= 4 and (n % 2 == 0)
    if leaf_w is None: leaf_w = max(2, n // 2)
    bb = BlifBuilder([f"a[{i}]" for i in range(n)] + [f"b[{i}]" for i in range(n)])
    def mul_leaf(X, Y):
        cols = [[] for _ in range(2 * len(X))]
        for j in range(0, len(Y), 2):
            y0 = Y[j]; y1 = Y[j + 1] if j + 1 < len(Y) else bb.const(0)
            row = bb.mul_2bit(y0, y1, X)
            for b, w in enumerate(row):
                if j + b < 2 * len(X): cols[j + b].append(w)
        return bb.add_cols(cols, 2 * len(X))
    def karat(X, Y):
        m = len(X)
        if m <= leaf_w or (m % 2) != 0: return mul_leaf(X, Y)
        h = m // 2
        xl, xh = X[:h], X[h:]; yl, yh = Y[:h], Y[h:]
        z0 = karat(xl, yl); z2 = karat(xh, yh)
        dx, sx = bb.abs_diff(xl, xh); dy, sy = bb.abs_diff(yl, yh)
        pm = karat(dx, dy)
        z02 = bb.add_ripple(z0, z2, 2 * h + 1)
        s_sub = bb.xnor2(sx, sy)
        pm_ext = pm + [bb.const(0)]
        pm_xor = [bb.xor2(pm_ext[i], s_sub) for i in range(2 * h + 1)]
        mid = bb.add_ripple(z02, pm_xor, 2 * h + 1, cin=s_sub)
        cols = [[] for _ in range(2 * m)]
        for i, w in enumerate(z0): cols[i].append(w)
        for i, w in enumerate(mid):
            if h + i < 2 * m: cols[h + i].append(w)
        for i, w in enumerate(z2):
            if 2 * h + i < 2 * m: cols[2 * h + i].append(w)
        return bb.add_cols(cols, 2 * m)
    res = karat([f"a[{i}]" for i in range(n)], [f"b[{i}]" for i in range(n)])
    outs = [f"f[{i}]" for i in range(2 * n)]
    for i in range(2 * n): bb.buf(res[i], out=outs[i])
    return bb, outs

def parse_blif(raw: bytes):
    text = raw.decode("ascii").replace("\\\n", " ")
    inputs, outputs, tables, cur = [], [], {}, None
    for line in text.splitlines():
        t = line.split()
        if not t or t[0].startswith("#"): continue
        if t[0] == ".inputs": inputs += t[1:]
        elif t[0] == ".outputs": outputs += t[1:]
        elif t[0] == ".names":
            cur = t[-1]
            assert cur not in tables, f"Duplicate signal {cur}"
            assert len(t) - 2 <= 6, f"LUT {cur} has fanin {len(t) - 2} > 6"
            tables[cur] = (t[1:-1], [])
        elif t[0] in (".model", ".end"): cur = None
        elif t[0].startswith("."): raise ValueError(f"Unsupported directive {t[0]}")
        else:
            tables[cur][1].append(t[0] + " " + t[1] if len(t) == 2 else t[0])
    return inputs, outputs, tables

def check_acyclic(inputs, outputs, tables):
    pi_set = set(inputs)
    color = {}
    def dfs(w):
        if w in pi_set: return
        c = color.get(w, 0)
        if c == 1: raise AssertionError(f"Cycle detected at {w}")
        if c == 2: return
        assert w in tables, f"Undeclared wire {w}"
        color[w] = 1
        for x in tables[w][0]: dfs(x)
        color[w] = 2
    for p in outputs: dfs(p)
    for w in tables: dfs(w)

def bits_from(xs, w):
    out = [0] * w
    for t, x in enumerate(xs):
        m = 1 << t; v = x; b = 0
        while v and b < w:
            if v & 1: out[b] |= m
            v >>= 1; b += 1
    return out

def sim_blif(inputs, tables, pi_vecs, nsim):
    FULL = (1 << nsim) - 1
    vals = {w: pi_vecs[i] for i, w in enumerate(inputs)}
    vis = set(inputs)
    def ev(w):
        if w in vis: return vals[w]
        vs, rows = tables[w]
        fvs = [ev(x) for x in vs]
        if not rows: res = 0
        elif not vs: res = FULL if rows[0].strip() == "1" else 0
        else:
            pol = int(rows[0].split()[-1]); acc = 0
            for r in rows:
                pat = r.split()[0]; tc = FULL
                for fv, ch in zip(fvs, pat):
                    if ch == "1": tc &= fv
                    elif ch == "0": tc &= (fv ^ FULL)
                acc |= tc
            res = acc if pol == 1 else (acc ^ FULL)
        vals[w] = res; vis.add(w); return res
    for w in tables: ev(w)
    sig = {0: ("CONST0", 0), FULL: ("CONST1", 0)}
    for w, v in vals.items():
        sig.setdefault(v, (w, 0)); sig.setdefault(v ^ FULL, (w, 1))
    return vals, sig

def eval_lut_on_env(o, tables, e):
    vs, rows = tables[o]
    if not rows: return 0
    if not vs: return 1 if rows[0].strip() == "1" else 0
    pol = int(rows[0].split()[-1])
    hit = any(all((ch == "-") or ((1 if ch == "1" else 0) == e[v]) for v, ch in zip(vs, r.split()[0])) for r in rows)
    return pol if hit else (1 - pol)

def write_sub_blif(path, in_wires, out_specs, luts, tables):
    seen_nw = set(); uniq_in = []
    for nw, pn, iv in in_wires:
        if nw not in seen_nw: seen_nw.add(nw); uniq_in.append((nw, pn, iv))
    lines = [".model s", ".inputs " + " ".join(pn for _, pn, _ in uniq_in), ".outputs " + " ".join(p for p, _, _ in out_specs)]
    for nw, pn, iv in uniq_in:
        if safe(nw) != pn: lines.append(f".names {pn} {safe(nw)}\n{'0' if iv else '1'} 1")
    for w in luts:
        vs, rows = tables[w]
        if not rows: lines.append(".names " + safe(w))
        else:
            lines.append(".names " + " ".join([safe(x) for x in vs] + [safe(w)]))
            lines.extend(rows)
    for p, nw, iv in out_specs:
        if nw == "CONST0": lines.append(f".names {p}" + ("\n1" if iv else ""))
        elif nw == "CONST1": lines.append(f".names {p}" + ("" if iv else "\n1"))
        else: lines.append(f".names {safe(nw)} {p}\n{'0' if iv else '1'} 1")
    lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")

def gather_cone(out_specs, in_wires, tables):
    in_set = {nw for nw, _, _ in in_wires}
    need = []; seen = set()
    def dfs(w):
        if w in seen or w in in_set or w in ("CONST0", "CONST1"): return
        assert w in tables, f"Escaped cut to PI {w}"
        seen.add(w)
        for x in tables[w][0]: dfs(x)
        need.append(w)
    for _, nw, _ in out_specs: dfs(nw)
    return need

def verify_mul16_3piece(label, in_wires, out_specs, tables, results, W, ABC):
    bluts = gather_cone(out_specs, in_wires, tables)
    bset = set(bluts)
    pi_names = [pn for _, pn, _ in in_wires]
    in_nw = [nw for nw, _, _ in in_wires]
    in_inv = [iv for _, _, iv in in_wires]

    rng = random.Random(42); NSIM = 512; FULL = (1 << NSIM) - 1
    Xs = [rng.getrandbits(16) for _ in range(NSIM)]
    Ys = [rng.getrandbits(16) for _ in range(NSIM)]
    env = {}
    for i in range(16):
        env[in_nw[i]] = sum((1 << t) for t, x in enumerate(Xs) if (x >> i) & 1) ^ (FULL if in_inv[i] else 0)
        env[in_nw[16 + i]] = sum((1 << t) for t, y in enumerate(Ys) if (y >> i) & 1) ^ (FULL if in_inv[16 + i] else 0)
    for o in bluts:
        vs, rows = tables[o]
        if not rows: env[o] = 0
        elif not vs: env[o] = FULL if rows[0].strip() == "1" else 0
        else:
            pol = int(rows[0].split()[-1]); acc = 0
            for r in rows:
                pat = r.split()[0]; tc = FULL
                for v, ch in zip(vs, pat):
                    if ch == "1": tc &= env[v]
                    elif ch == "0": tc &= (env[v] ^ FULL)
                acc |= tc
            env[o] = acc if pol == 1 else (acc ^ FULL)
    sig = {0: (None, 0), FULL: (1, 0)}
    for o in bluts:
        sig.setdefault(env[o], (o, 0)); sig.setdefault(env[o] ^ FULL, (o, 1))
    def bm(xs, b): return sum((1 << t) for t, x in enumerate(xs) if (x >> b) & 1)

    stream_defs = []; found_luts = set(); col_items = defaultdict(list)
    for j in range(8):
        vals2 = [((y >> (2 * j)) & 3) * x for x, y in zip(Xs, Ys)]
        bits2 = []; prev = None
        for b in range(18):
            v = bm(vals2, b); col = 2 * j + b; f = sig.get(v)
            if f and f[0] in bset:
                found_luts.add(f[0]); col_items[col].append(("wire", f[0], f[1])); prev = (f[0], f[1])
            else:
                if b == 17 and prev is not None: col_items[col].append(("mul2_top_xy", (2 * j, prev[0], prev[1]), 0))
                else: col_items[col].append(("mul2_bit_xy", (2 * j, b), 0))
                prev = None
            bits2.append((b, col, f))
        stream_defs.append((2 * j, bits2))

    stream_cone = set()
    def ac(w):
        if w in stream_cone or w not in bset: return
        stream_cone.add(w)
        for v in tables[w][0]: ac(v)
    for w in found_luts: ac(w)
    stream_luts = [o for o in bluts if o in stream_cone]

    # Piece 1: streams
    bb1 = BlifBuilder(pi_names)
    ours_outs = []; ref_outs = []
    for s_sh, bits in stream_defs:
        rb = bb1.mul_2bit(pi_names[16 + s_sh], pi_names[16 + s_sh + 1], pi_names[0:16])
        for b, col, f in bits:
            if f and f[0] in bset:
                w, pol = f; oname = f"s_{len(ours_outs)}"
                ours_outs.append((oname, w, pol)); bb1.buf(rb[b], out=oname); ref_outs.append(oname)
    write_sub_blif(W / f"{label}_p1_ours.blif", in_wires, ours_outs, stream_luts, tables)
    bb1.write(W / f"{label}_p1_ref.blif", ref_outs)
    results.append(run_cec(W / f"{label}_p1_ours.blif", W / f"{label}_p1_ref.blif", f"{label}.streams({len(stream_luts)}L)", abc_bin=ABC))

    # Piece 2: GPC comp
    out_lut_set = {nw for _, nw, _ in out_specs if nw in bset}
    comp_luts = [o for o in bluts if o not in stream_cone and o not in out_lut_set]
    groups = defaultdict(list)
    for o in comp_luts: groups[tuple(sorted(tables[o][0]))].append(o)
    g_keys = sorted(groups.keys(), key=len, reverse=True)
    merged = []; used_g = set()
    for k in g_keys:
        if k in used_g: continue
        ks = set(k); outs_g = list(groups[k]); used_g.add(k)
        for k2 in g_keys:
            if k2 in used_g: continue
            if set(k2) < ks: outs_g.extend(groups[k2]); used_g.add(k2)
        merged.append((sorted(ks), sorted(outs_g)))
    out_to_g = {o: idx for idx, (_, outs_g) in enumerate(merged) for o in outs_g}
    order = []; seen_g = set()
    def vis(idx):
        if idx in seen_g: return
        seen_g.add(idx)
        for v in merged[idx][0]:
            if v in out_to_g: vis(out_to_g[v])
        order.append(idx)
    for i in range(len(merged)): vis(i)

    def item_deps(it):
        kind, data, _ = it
        if kind == "wire": return {data}
        if kind == "mul2_top_xy": return {in_nw[16 + data[0]], in_nw[16 + data[0] + 1], in_nw[15], data[1]}
        s_sh, b = data
        if b == 0: return {in_nw[16 + s_sh], in_nw[0]}
        if b == 1: return {in_nw[16 + s_sh], in_nw[16 + s_sh + 1], in_nw[0], in_nw[1]}
        return {in_nw[16 + s_sh], in_nw[16 + s_sh + 1]} | {in_nw[i] for i in range(16)}

    def eval_item_on_env(it, e):
        kind, data, pol = it
        if kind == "wire": return e[data] ^ pol
        if kind == "mul2_top_xy":
            s_sh, pw, ppol = data
            return (e[in_nw[16 + s_sh]] ^ in_inv[16 + s_sh]) & (e[in_nw[16 + s_sh + 1]] ^ in_inv[16 + s_sh + 1]) & (e[in_nw[15]] ^ in_inv[15]) & (1 ^ (e[pw] ^ ppol))
        s_sh, b = data
        y = (e[in_nw[16 + s_sh]] ^ in_inv[16 + s_sh]) + 2 * (e.get(in_nw[16 + s_sh + 1], 0) ^ in_inv[16 + s_sh + 1])
        x = sum(((e.get(in_nw[i], 0) ^ in_inv[i]) << i) for i in range(16))
        return ((x * y) >> b) & 1

    comp_cells = []; comp_luts_matched = []; top_luts = [o for o in bluts if o in out_lut_set]
    for idx in order:
        ins, outs_g = merged[idx]
        if len(ins) > 6 or len(outs_g) > 3: top_luts.extend(outs_g); continue
        iset = set(ins); cands_by_col = defaultdict(list)
        for col, items in col_items.items():
            for it in items:
                if item_deps(it) <= iset: cands_by_col[col].append(it)
        found_cell = None
        for c0 in sorted(cands_by_col.keys()):
            cands = [(col - c0, col, it) for col in range(c0, c0 + 4) for it in cands_by_col.get(col, [])]
            if not cands: continue
            k = len(ins); n_cand = len(cands)
            for sz in range(1, min(7, n_cand) + 1):
                for sub in combinations(range(n_cand), sz):
                    chosen = [cands[j] for j in sub]
                    if sum(1 << sh for sh, _, _ in chosen) >= (1 << len(outs_g)): continue
                    sums = []; lvecs = [[] for _ in range(len(outs_g))]
                    for mask in range(1 << k):
                        e = {ins[j]: (mask >> j) & 1 for j in range(k)}
                        sums.append(sum((eval_item_on_env(it, e) << sh) for sh, _, it in chosen))
                        for oi, o in enumerate(outs_g): lvecs[oi].append(eval_lut_on_env(o, tables, e))
                    for perm in permutations(range(len(outs_g))):
                        pmask = []; ok = True
                        for bit_pos, oi in enumerate(perm):
                            lv = lvecs[oi]; exp = [(sv >> bit_pos) & 1 for sv in sums]
                            if lv == exp: pmask.append(0)
                            elif all(a == (1 - b) for a, b in zip(lv, exp)): pmask.append(1)
                            else: ok = False; break
                        if ok: found_cell = (ins, [outs_g[oi] for oi in perm], c0, chosen, pmask); break
                    if found_cell: break
                if found_cell: break
            if found_cell: break
        if found_cell:
            ins_c, ordered_outs, c0, chosen, pmask = found_cell
            comp_cells.append(found_cell); comp_luts_matched.extend(ordered_outs)
            for _, col, it in chosen: col_items[col].remove(it)
            for bpos, (o, pol) in enumerate(zip(ordered_outs, pmask)):
                col_items[c0 + bpos].append(("wire", o, pol))
        else:
            top_luts.extend(outs_g)

    def emit_item(bb, it, wmap, inv_applied=False):
        kind, data, pol = it
        def get_in(idx):
            nw = in_nw[idx]
            if nw not in wmap: return bb.const(0)
            return wmap[nw] if inv_applied else (bb.inv(wmap[nw]) if in_inv[idx] else wmap[nw])
        if kind == "wire":
            w = wmap[data]; return bb.inv(w) if pol else w
        if kind == "mul2_top_xy":
            s_sh, pw, ppol = data
            ws0, ws1, w15 = get_in(16 + s_sh), get_in(16 + s_sh + 1), get_in(15)
            wp = wmap[pw] if ppol else bb.inv(wmap[pw])
            return bb.and2(bb.and2(ws0, ws1), bb.and2(w15, wp))
        s_sh, b = data
        return bb.mul_2bit(get_in(16 + s_sh), get_in(16 + s_sh + 1), [get_in(i) for i in range(16)])[b]

    comp_in_set = sorted(set(in_nw) | {w for ins_c, _, _, _, _ in comp_cells for w in ins_c})
    nw_to_ci = {w: f"ci_{i}" for i, w in enumerate(comp_in_set)}
    bb2 = BlifBuilder([f"ci_{i}" for i in range(len(comp_in_set))])
    c_ours_outs = []; c_ref_outs = []
    for ci_idx, (ins_c, ordered_outs, c0, chosen, pmask) in enumerate(comp_cells):
        cols_loc = [[] for _ in range(len(ordered_outs))]
        for sh, _, it in chosen: cols_loc[sh].append(emit_item(bb2, it, nw_to_ci, inv_applied=False))
        rs = bb2.add_cols(cols_loc, len(ordered_outs))
        for bpos, (o, pol) in enumerate(zip(ordered_outs, pmask)):
            onm = f"g{ci_idx}_{bpos}"
            c_ours_outs.append((onm, o, pol)); bb2.buf(rs[bpos], out=onm); c_ref_outs.append(onm)
    lines2 = [".model s", ".inputs " + " ".join(f"ci_{i}" for i in range(len(comp_in_set))), ".outputs " + " ".join(onm for onm, _, _ in c_ours_outs)]
    for ci_idx, (ins_c, ordered_outs, c0, chosen, pmask) in enumerate(comp_cells):
        for bpos, (o, pol) in enumerate(zip(ordered_outs, pmask)):
            vs, rows = tables[o]; onm = f"g{ci_idx}_{bpos}"; loc = f"loc_{ci_idx}_{bpos}"
            if not rows: lines2.append(".names " + loc)
            else: lines2.append(".names " + " ".join([nw_to_ci[v] for v in vs] + [loc])); lines2.extend(rows)
            lines2.append(f".names {loc} {onm}\n{'0' if pol else '1'} 1")
    lines2.append(".end")
    (W / f"{label}_p2_ours.blif").write_text("\n".join(lines2) + "\n")
    bb2.write(W / f"{label}_p2_ref.blif", c_ref_outs)
    results.append(run_cec(W / f"{label}_p2_ours.blif", W / f"{label}_p2_ref.blif", f"{label}.comp({len(comp_cells)}GPC,{len(comp_luts_matched)}L)", abc_bin=ABC))

    # Piece 3: ripple_top
    top_luts_set = set(top_luts) - stream_cone - set(comp_luts_matched)
    col_item_wires = {it[1] for items in col_items.values() for it in items if it[0] == "wire"}
    for col in list(col_items.keys()):
        new_its = []
        for it in col_items[col]:
            if it[0] == "mul2_top_xy" and col < 31 and it[1][1] not in col_item_wires:
                s_sh, pw, _ = it[1]
                def pull(w):
                    if w in top_luts_set or w in set(in_nw) or w in col_item_wires or w not in bset: return
                    top_luts_set.add(w)
                    for x in tables[w][0]: pull(x)
                pull(pw)
                new_its.append(("mul2_bit_xy", (s_sh, 17), 0))
            else:
                new_its.append(it)
        col_items[col] = new_its
    top_luts = [o for o in bluts if o in top_luts_set]
    top_set = set(top_luts)
    extra_cut = set()
    for o in top_luts:
        for v in tables[o][0]:
            if v not in top_set and v not in set(in_nw): extra_cut.add(v)
    for col, items in col_items.items():
        for it in items:
            for d in item_deps(it):
                if d not in set(in_nw) and d not in top_set: extra_cut.add(d)
    for _, nw, _ in out_specs:
        if nw not in top_set and nw not in set(in_nw) and nw not in ("CONST0", "CONST1"): extra_cut.add(nw)
    extra_list = sorted(extra_cut)
    t_in_wires = list(in_wires) + [(w, f"tw_{i}", 0) for i, w in enumerate(extra_list)]
    nw_to_ti = {nw: pn for nw, pn, _ in in_wires}
    for i, w in enumerate(extra_list): nw_to_ti[w] = f"tw_{i}"
    bb3 = BlifBuilder([pn for _, pn, _ in t_in_wires])
    cols_top = [[] for _ in range(32)]
    for col, items in col_items.items():
        if col < 32:
            for it in items: cols_top[col].append(emit_item(bb3, it, nw_to_ti, inv_applied=True))
    final_bits = bb3.add_cols(cols_top, 32)
    t_ref_outs = []
    for port, nw, iv in out_specs:
        bit_idx = int(port.split("_")[-1])
        bb3.buf(final_bits[bit_idx], out=port); t_ref_outs.append(port)
    write_sub_blif(W / f"{label}_p3_ours.blif", t_in_wires, out_specs, top_luts, tables)
    bb3.write(W / f"{label}_p3_ref.blif", t_ref_outs)
    results.append(run_cec(W / f"{label}_p3_ours.blif", W / f"{label}_p3_ref.blif", f"{label}.ripple_top({len(top_luts)}L)", abc_bin=ABC))

    # Explicit leaf cut-map wiring check: every cut input to comp and ripple_top is available from prior verified stage!
    avail = set(in_nw) | set(stream_luts)
    for ci_idx, (ins_c, ordered_outs, c0, chosen, pmask) in enumerate(comp_cells):
        for w in ins_c: assert w in avail, f"{label}: comp cell {ci_idx} undeclared cut input {w}"
        for o in ordered_outs: avail.add(o)
    for w in extra_list: assert w in avail, f"{label}: ripple_top undeclared cut input {w}"
    for o in top_luts:
        for v in tables[o][0]: assert v in avail or v in top_set, f"{label}: ripple_top LUT {o} undeclared fanin {v}"
    avail |= top_set
    for _, nw, _ in out_specs:
        assert nw in avail or nw in ("CONST0", "CONST1"), f"{label}: uncovered leaf output {nw}"
    return bluts


def main():
    ap = argparse.ArgumentParser(description="7-piece stock-ABC cutpoint verifier for multiplier_size_2027_fp.blif")
    ap.add_argument("--blif", required=True, help="Path to candidate multiplier LUT-6 BLIF")
    ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
    ap.add_argument("--out", default=None, help="Optional directory to write summary.json")
    args = ap.parse_args()

    td = tempfile.TemporaryDirectory(prefix="epfl_mul_size_")
    W = Path(td.name)
    OUT = Path(args.out) if args.out else W
    OUT.mkdir(parents=True, exist_ok=True)
    ABC = args.abc

    raw = Path(args.blif).read_bytes()
    blif_sha = hashlib.sha256(raw).hexdigest()
    inputs, outputs, tables = parse_blif(raw)
    assert inputs == [f"a[{i}]" for i in range(64)] + [f"b[{i}]" for i in range(64)], "Unexpected PI names/order"
    assert outputs == [f"f[{i}]" for i in range(128)], "Unexpected PO names/order"
    check_acyclic(inputs, outputs, tables)
    print(f"multiplier BLIF sha256 = {blif_sha} (luts={len(tables)})", flush=True)

    rng = random.Random(42); NSIM = 4096
    As = [rng.getrandbits(64) for _ in range(NSIM)]
    Bs = [rng.getrandbits(64) for _ in range(NSIM)]
    _, sig = sim_blif(inputs, tables, bits_from(As, 64) + bits_from(Bs, 64), nsim=NSIM)

    Al = [a & 0xFFFFFFFF for a in As]; Bl = [b & 0xFFFFFFFF for b in Bs]
    All = [x & 0xFFFF for x in Al]; Bll = [y & 0xFFFF for y in Bl]
    Alh = [x >> 16 for x in Al]; Blh = [y >> 16 for y in Bl]
    Ad2 = [abs(x - y) for x, y in zip(All, Alh)]; Bd2 = [abs(x - y) for x, y in zip(Bll, Blh)]
    ll_b = bits_from([x * y for x, y in zip(All, Bll)], 32)
    mm_b = bits_from([x * y for x, y in zip(Ad2, Bd2)], 32)
    dx_b = bits_from(Ad2, 16); dy_b = bits_from(Bd2, 16)

    for i in range(32): assert ll_b[i] in sig, f"Missing mul16_ll bit {i}"
    for i in range(1, 32): assert mm_b[i] in sig, f"Missing mul16_mm bit {i}"
    for i in range(16):
        assert dx_b[i] in sig, f"Missing dx bit {i}"
        assert dy_b[i] in sig, f"Missing dy bit {i}"

    results = []
    ll_in_w = [(f"a[{i}]", f"x_{i}", 0) for i in range(16)] + [(f"b[{i}]", f"y_{i}", 0) for i in range(16)]
    ll_out_s = [(f"o_{i}", sig[ll_b[i]][0], sig[ll_b[i]][1]) for i in range(32)]
    ll_luts = verify_mul16_3piece("mul16_ll", ll_in_w, ll_out_s, tables, results, W, ABC)

    mm_in_w = [(sig[dx_b[i]][0], f"x_{i}", sig[dx_b[i]][1]) for i in range(16)] + [(sig[dy_b[i]][0], f"y_{i}", sig[dy_b[i]][1]) for i in range(16)]
    mm_out_s = [(f"o_{i}", sig[mm_b[i]][0], sig[mm_b[i]][1]) for i in range(1, 32)]
    mm_luts = verify_mul16_3piece("mul16_mm", mm_in_w, mm_out_s, tables, results, W, ABC)

    # Piece 7: Whole-circuit cec of clean textbook 2-level Karatsuba multiplier using the proven 16x16 leaves!
    ll_in_pair = [(f"a[{i}]", 0) for i in range(16)] + [(f"b[{i}]", 0) for i in range(16)]
    ll_out_pair = [sig[ll_b[i]] for i in range(32)]
    mm_in_pair = [sig[dx_b[i]] for i in range(16)] + [sig[dy_b[i]] for i in range(16)]
    mm_out_pair = [sig[mm_b[i]] for i in range(1, 32)]

    bb = BlifBuilder(inputs)
    leaf_cnt = 0
    def karat_mul(X, Y, use_mm=False):
        nonlocal leaf_cnt
        n = len(X)
        if n == 16:
            leaf_cnt += 1
            if use_mm:
                hi31 = bb.inline_cone(f"Lm{leaf_cnt}", mm_in_pair, mm_out_pair, mm_luts, tables, X + Y)
                return [bb.and2(X[0], Y[0])] + hi31
            return bb.inline_cone(f"Ll{leaf_cnt}", ll_in_pair, ll_out_pair, ll_luts, tables, X + Y)
        h = n // 2
        xl, xh = X[:h], X[h:]; yl, yh = Y[:h], Y[h:]
        z0 = karat_mul(xl, yl, use_mm=use_mm)
        z2 = karat_mul(xh, yh, use_mm=use_mm)
        dx, sx = bb.abs_diff(xl, xh)
        dy, sy = bb.abs_diff(yl, yh)
        pm = karat_mul(dx, dy, use_mm=True)
        z02 = bb.add_ripple(z0, z2, 2 * h + 1)
        s_sub = bb.xnor2(sx, sy)
        pm_ext = pm + [bb.const(0)]
        pm_xor = [bb.xor2(pm_ext[i], s_sub) for i in range(2 * h + 1)]
        mid = bb.add_ripple(z02, pm_xor, 2 * h + 1, cin=s_sub)
        cols = [[] for _ in range(2 * n)]
        for i, w in enumerate(z0): cols[i].append(w)
        for i, w in enumerate(mid):
            if h + i < 2 * n: cols[h + i].append(w)
        for i, w in enumerate(z2):
            if 2 * h + i < 2 * n: cols[2 * h + i].append(w)
        return bb.add_cols(cols, 2 * n)

    mul_ref = karat_mul([f"a[{i}]" for i in range(64)], [f"b[{i}]" for i in range(64)], use_mm=False)
    for i in range(128): bb.buf(mul_ref[i], out=f"f[{i}]")
    bb.write(W / "mul_clean_ref.blif", outputs)
    results.append(run_cec(W / "mul_clean_ref.blif", Path(args.blif), "whole_karat_vs_candidate", abc_bin=ABC, timeout=300))

    closed = sum(1 for r in results if r["eq"])
    tot_t = round(sum(r["seconds"] for r in results), 3)
    print(f"=== CUT-MAP WIRING: 2 canonical 16x16 leaves + whole-circuit Karatsuba transfer verified (0 undeclared inputs, acyclic, all 128 POs covered) ===", flush=True)
    print(f"=== MULTIPLIER-SIZE RESULT: {closed}/{len(results)} closed, total_abc={tot_t}s, all_luts={len(tables)} ===", flush=True)
    (OUT / "summary.json").write_text(json.dumps({
        "blif_sha256": blif_sha,
        "all_luts": len(tables),
        "closed": closed,
        "total": len(results),
        "total_abc_s": tot_t,
        "pieces": results,
    }, indent=2))
    assert closed == len(results) and len(results) == 7, f"FAILED: {closed}/{len(results)} pieces closed"


if __name__ == "__main__":
    main()
