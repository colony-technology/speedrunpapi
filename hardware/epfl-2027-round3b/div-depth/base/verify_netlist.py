#!/usr/bin/env python3
"""100% stock-ABC cec cutpoint verifier for newton-div-depth-v1 (div-depth-54, 25,593 LUTs).
Every live LUT in the netlist (25,498 multi-input + 95 single-input) is claimed once,
cut-map wiring is checked, and every piece is verified by stock Berkeley ABC `cec`.
"""
import argparse, gzip, hashlib, json, re, subprocess, tempfile, time
from collections import defaultdict
from itertools import permutations
from pathlib import Path

_ap = argparse.ArgumentParser(description="Stock-ABC cutpoint verifier for div_depth_2027_fp.blif.gz")
_ap.add_argument("--blif", required=True, help="Path to div_depth_2027_fp.blif.gz (or uncompressed .blif)")
_ap.add_argument("--derivation", required=True, help="Path to div_depth_2027_fp.derivation.json")
_ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
_ap.add_argument("--out", default=None, help="Optional directory to write summary.json")
_args = _ap.parse_args()

_td = tempfile.TemporaryDirectory(prefix="epfl_div_depth54_")
WORK = Path(_td.name)
OUT = Path(_args.out) if _args.out else WORK
OUT.mkdir(parents=True, exist_ok=True)
ABC = _args.abc

file_bytes = Path(_args.blif).read_bytes()
file_sha = hashlib.sha256(file_bytes).hexdigest()
raw = gzip.decompress(file_bytes) if file_bytes[:2] == b"\x1f\x8b" else file_bytes
blif_sha = hashlib.sha256(raw).hexdigest()
cert = json.loads(Path(_args.derivation).read_text())
print(f"Target: div_depth_2027_fp (schema={cert['schema']}) gz_sha={file_sha} blif_sha={blif_sha}", flush=True)

def _expand_blif_cover(k: int, raw_rows, out_name: str):
    """Expand BLIF .names cover rows (honouring on-set '1', off-set '0', '-' don't-cares,
    and 0-input constants) into the exact canonical set of on-set minterm strings."""
    if not raw_rows:
        return set()
    pol = raw_rows[0][1]
    if pol not in ("0", "1"):
        raise ValueError(f"BLIF LUT {out_name}: invalid cover output polarity {pol!r}")
    if k == 0:
        for pat, p in raw_rows:
            if p != pol or pat != "":
                raise ValueError(f"BLIF LUT {out_name}: invalid constant cover row {(pat, p)!r}")
        return {""} if pol == "1" else set()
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
    ons = set()
    m = mask
    while m:
        lsb = m & -m
        r = lsb.bit_length() - 1
        ons.add("".join("1" if (r >> i) & 1 else "0" for i in range(k)))
        m ^= lsb
    return ons

def parse_blif(raw_bytes: bytes):
    text = raw_bytes.decode("ascii").replace("\\\n", " ")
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

inputs, outputs, tables = parse_blif(raw)
in_set = set(inputs)
safe = lambda v: re.sub(r"[\[\]!]", "_", v)

n_total_luts = len(tables)
n2_luts = sum(1 for _, (ins, _) in tables.items() if len(ins) >= 2)
n1_luts = sum(1 for _, (ins, _) in tables.items() if len(ins) == 1)
n0_luts = sum(1 for _, (ins, _) in tables.items() if len(ins) == 0)
print(f"Parsed BLIF: total_luts={n_total_luts} (multi_in={n2_luts}, single_in={n1_luts}, const={n0_luts})", flush=True)

def wire_of(a):
    if a in (0, 1, None): return None
    return a[1:] if a.startswith("!") else a

def pol_of(a):
    return 1 if isinstance(a, str) and a.startswith("!") else 0

def is_live_atom(a):
    if a in (0, 1, None): return True
    w = wire_of(a)
    return (w in tables) or (w in in_set)

def eval_atom(a, env):
    if a in (0, None): return 0
    if a == 1: return 1
    return (1 - env[a[1:]]) if a.startswith("!") else env[a]

def tt_of_lut(ins, ons, order):
    k = len(order); perm = [order.index(v) for v in ins]; tt = 0
    for r in range(1 << k):
        if "".join("1" if (r >> perm[i]) & 1 else "0" for i in range(len(ins))) in ons:
            tt |= (1 << r)
    return tt

def essential_canon(sv, tt):
    k = len(sv); ess = []
    for i in range(k):
        step = 1 << i; dep = False
        for r in range(1 << k):
            if not (r & step):
                if ((tt >> r) & 1) != ((tt >> (r | step)) & 1): dep = True; break
        if dep: ess.append(i)
    if len(ess) == k: return sv, tt
    new_sv = tuple(sv[i] for i in ess); new_tt = 0
    for r in range(1 << len(ess)):
        old_r = 0
        for j, i in enumerate(ess):
            if (r >> j) & 1: old_r |= (1 << i)
        if (tt >> old_r) & 1: new_tt |= (1 << r)
    return new_sv, new_tt

class BlifBuilder:
    def __init__(self, pis):
        self.inputs = list(pis); self.gates = []; self.cnt = 0; self._c0 = None; self._c1 = None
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
    def or2(self, a, b, out=None): w = out or self.fresh("or"); self.gates.append((w, [a, b], ["1- 1", "-1 1"])); return w
    def xor2(self, a, b, out=None): w = out or self.fresh("x"); self.gates.append((w, [a, b], ["10 1", "01 1"])); return w
    def mux2(self, s, t, f, out=None): w = out or self.fresh("m"); self.gates.append((w, [s, t, f], ["11- 1", "0-1 1"])); return w
    def mux4(self, d0, d1, s0, s1, s2, s3, out=None):
        w = out or self.fresh("m4")
        self.gates.append((w, [d0, d1, s0, s1, s2, s3], ["001--- 1", "10-1-- 1", "01--1- 1", "11---1 1"]))
        return w
    def ha(self, a, b): return self.xor2(a, b), self.and2(a, b)
    def fa(self, a, b, c):
        s = self.fresh("fas"); co = self.fresh("fac")
        self.gates.append((s, [a, b, c], ["100 1", "010 1", "001 1", "111 1"]))
        self.gates.append((co, [a, b, c], ["11- 1", "1-1 1", "-11 1"]))
        return s, co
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
    def add_lut_tt(self, vs, tt, out=None):
        k = len(vs); w = out or self.fresh("l")
        if tt == 0: self.gates.append((w, [], [])); return w
        if tt == (1 << (1 << k)) - 1: self.gates.append((w, [], ["1"])); return w
        rows = ["".join("1" if (r >> i) & 1 else "0" for i in range(k)) + " 1" for r in range(1 << k) if (tt >> r) & 1]
        self.gates.append((w, list(vs), rows)); return w
    def emit_rom12(self, ix12, vals_4096, n_bits):
        lo6 = ix12[:6]; hi6 = ix12[6:12]; outs = []
        for b in range(n_bits):
            cofs = []
            for hi in range(64):
                tt = 0
                for lo in range(64):
                    if (vals_4096[(hi << 6) | lo] >> b) & 1: tt |= (1 << lo)
                cofs.append(self.add_lut_tt(lo6, tt))
            l1 = [self.mux4(hi6[0], hi6[1], cofs[4*i], cofs[4*i+1], cofs[4*i+2], cofs[4*i+3]) for i in range(16)]
            l2 = [self.mux4(hi6[2], hi6[3], l1[4*i], l1[4*i+1], l1[4*i+2], l1[4*i+3]) for i in range(4)]
            outs.append(self.mux4(hi6[4], hi6[5], l2[0], l2[1], l2[2], l2[3]))
        return outs
    def write(self, path, outs):
        lines = [".model m", ".inputs " + " ".join(self.inputs), ".outputs " + " ".join(outs)]
        for o, vs, rows in self.gates:
            if not rows: lines.append(".names " + o)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")

results = []
used_luts = set()
cec_covered_luts = set()
available_wires = set(inputs)
wired_blocks = 0

def check_block_wiring(name, luts, declared_in_wires, declared_out_atoms):
    global wired_blocks
    decl_in = {w for w in declared_in_wires if w is not None}
    missing = decl_in - available_wires
    assert not missing, f"{name}: cut input(s) not in earlier block outputs or PIs: {sorted(missing)[:5]}"
    lset = set(luts)
    allowed = decl_in | lset
    for o in luts:
        for v in tables[o][0]:
            assert v in allowed, f"{name}: LUT {o} reads wire {v} outside declared cut inputs"
    state = {}
    def dfs(u):
        st = state.get(u, 0)
        if st == 2: return
        assert st == 0, f"{name}: cycle detected at {u}"
        state[u] = 1
        for v in tables[u][0]:
            if v in lset: dfs(v)
        state[u] = 2
    for o in luts: dfs(o)
    out_wires = {wire_of(a) for a in declared_out_atoms if wire_of(a) and is_live_atom(a)}
    bad_out = out_wires - allowed
    assert not bad_out, f"{name}: output(s) outside block/inputs: {sorted(bad_out)[:5]}"
    available_wires.update(out_wires)
    wired_blocks += 1

def claim_live(lut_list, label):
    live = [o for o in lut_list if o in tables]
    for o in live:
        assert o not in used_luts, f"Duplicate claim of {o} in {label}"
        used_luts.add(o)
    return live

def run_cec(f1, f2, label, timeout=300):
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
    results.append({"piece": label, "eq": eq, "seconds": round(dt, 3), "abc_out": tail})
    return eq

def write_ours_blif(path, pi_wires, out_atoms, luts):
    pi_map = {w: f"pi_{i}" for i, w in enumerate(pi_wires)}
    lines = [".model m", ".inputs " + " ".join(f"pi_{i}" for i in range(len(pi_wires))),
             ".outputs " + " ".join(nm for nm, _ in out_atoms)]
    for w, pn in pi_map.items():
        lines.append(f".names {pn} {safe(w)}\n1 1")
    for o in luts:
        vs, ons = tables[o]
        if not ons: lines.append(".names " + safe(o))
        else:
            lines.append(".names " + " ".join([safe(v) for v in vs] + [safe(o)]))
            lines.extend((r + " 1" if vs else "1") for r in sorted(ons))
    for nm, a in out_atoms:
        if a is None or a == 0: lines.append(f".names {nm}")
        elif a == 1: lines.append(f".names {nm}\n1")
        elif a.startswith("!"): lines.append(f".names {safe(a[1:])} {nm}\n0 1")
        else: lines.append(f".names {safe(a)} {nm}\n1 1")
    lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")
    return pi_map

def mat_atom(bb, pi_map, a):
    if a is None or a == 0: return bb.const(0)
    if a == 1: return bb.const(1)
    w = pi_map[wire_of(a)]
    return bb.inv(w) if pol_of(a) else w

def make_add_fn(out_w, items, const_box):
    mod = 1 << out_w
    def add_fn(col, sgn, atom_list, fn, desc):
        if not (0 <= col < out_w): return
        vs = []
        for a in atom_list:
            w = wire_of(a)
            if w and w not in vs: vs.append(w)
        sv = tuple(sorted(vs)); k = len(sv); tt = 0
        for r in range(1 << k):
            env = {sv[i]: (r >> i) & 1 for i in range(k)}
            if fn([eval_atom(a, env) for a in atom_list]): tt |= (1 << r)
        esv, ett = essential_canon(sv, tt)
        if ett == 0: return
        if len(esv) == 0 and ett == 1:
            const_box[0] = (const_box[0] + sgn * (1 << col)) % mod; return
        items.append((col, sgn, esv, ett, desc, atom_list, fn))
    return add_fn

def b_rows_terms(T, X, X3, shift, width, col_lo=0, neg=False):
    """Radix-4 unsigned partial products using 3x pre-multiple X3 (= 3*X):
    digit (t0, t1) selects 0, X, 2*X, or X3 at column c = shift + j + k >= col_lo."""
    out_w = width - col_lo
    sgn = -1 if neg else 1
    items = []; cbox = [0]
    add_fn = make_add_fn(out_w, items, cbox)
    for j in range(0, len(T), 2):
        t0 = T[j]
        t1 = T[j + 1] if j + 1 < len(T) else 0
        if t0 in (0, None) and t1 in (0, None):
            continue
        for k in range(len(X3)):
            c = shift + j + k
            if c < col_lo:
                continue
            col = c - col_lo
            if col >= out_w:
                break
            xk = X[k] if k < len(X) else 0
            xkm1 = X[k - 1] if 1 <= k <= len(X) else 0
            x3k = X3[k]
            def brows_pp(v):
                d = v[0] + 2 * v[1]
                if d == 0: return 0
                if d == 1: return v[2]
                if d == 2: return v[3]
                return v[4]
            add_fn(col, sgn, [t0, t1, xk, xkm1, x3k], brows_pp, ("brows_pp",))
    return items, cbox[0]

def booth_terms(X, Y, shift, width, col_lo=0, neg=False):
    out_w = width - col_lo; mod = 1 << out_w
    xw = list(X) + [0]
    if len(xw) % 2 == 1: xw.append(0)
    items = []; cbox = [0]
    add_fn = make_add_fn(out_w, items, cbox)
    for j in range(0, len(xw), 2):
        bm1 = xw[j - 1] if j > 0 else 0; b0 = xw[j]; b1 = xw[j + 1]
        if bm1 == 0 and b0 == 0 and b1 == 0: continue
        row_pos = shift + j
        if row_pos >= width: continue
        cut_j = max(0, col_lo - row_pos)
        if cut_j >= len(Y):
            if not neg: cbox[0] = (cbox[0] - 2) % mod
            continue
        sh_out = row_pos + cut_j - col_lo
        if cut_j > 0 and not neg: cbox[0] = (cbox[0] - 2) % mod
        def bd(a, b, c, _neg=neg): return (2 * c - b - a) if _neg else (a + b - 2 * c)
        Ys = Y[cut_j:]; L = len(Ys)
        add_fn(sh_out, 1, [bm1, b0, b1], lambda v, _bd=bd: 1 if _bd(*v) < 0 else 0, ("booth_neg", neg))
        for k in range(L + 1):
            yk = Ys[k] if k < L else 0; ykm1 = Ys[k - 1] if k > 0 else 0
            def pp(v, _bd=bd):
                d = _bd(v[0], v[1], v[2])
                if d == 0: return 0
                if d == 1: return v[3]
                if d == 2: return v[4]
                if d == -1: return 1 - v[3]
                if d == -2: return 1 - v[4]
            add_fn(sh_out + k, 1, [bm1, b0, b1, yk, ykm1], pp, ("booth_pp", neg))
        top_col = sh_out + L + 1
        if top_col < out_w:
            add_fn(top_col, 1, [bm1, b0, b1], lambda v, _bd=bd: 0 if _bd(*v) < 0 else 1, ("booth_sext", neg))
            cbox[0] = (cbox[0] - (1 << top_col)) % mod
    return items, cbox[0]

def sym_booth_sq_terms(X, shift, width, neg=False):
    mod = 1 << width; sgn = -1 if neg else 1
    xw = list(X) + [0]
    if len(xw) % 2 == 1: xw.append(0)
    items = []; cbox = [0]
    add_fn = make_add_fn(width, items, cbox)
    for j in range(0, len(xw), 2):
        bm1 = xw[j - 1] if j > 0 else 0; b0 = xw[j]; b1 = xw[j + 1]
        if bm1 == 0 and b0 == 0 and b1 == 0: continue
        base = shift + 2 * j
        if base >= width: continue
        def bd(a, b, c): return a + b - 2 * c
        add_fn(base, sgn, [bm1, b0, b1], lambda v: 1 if (bd(*v) & 1) else 0, ("sq_odd",))
        add_fn(base + 2, sgn, [bm1, b0, b1], lambda v: 0 if abs(bd(*v)) == 2 else 1, ("sq_n2",))
        add_fn(base + 3, sgn, [bm1, b0, b1], lambda v: 1 if bd(*v) in (0, 1) else 0, ("sq_n3",))
        add_fn(base + 4, sgn, [bm1, b0, b1], lambda v: 1 if bd(*v) == 2 else 0, ("sq_n4",))
        add_fn(base + 3, sgn, [b1], lambda v: v[0], ("sq_b1",))
        cbox[0] = (cbox[0] - sgn * (12 << base)) % mod
        Ys = X[j + 2:]; L = len(Ys)
        for k in range(L + 1):
            yk = Ys[k] if k < L else 0; ykm1 = Ys[k - 1] if k > 0 else 0
            if k == 0:
                def pp0(v):
                    d = bd(v[0], v[1], v[2])
                    if d == 0: return v[2]
                    if d == 1: return v[3]
                    if d == -1: return 1 - v[3]
                    if d == 2: return 0
                    return 1
                add_fn(base + 3, sgn, [bm1, b0, b1, yk], pp0, ("sq_pp0",))
            else:
                def ppk(v):
                    d = bd(v[0], v[1], v[2])
                    if d == 0: return v[2]
                    if d == 1: return v[3]
                    if d == 2: return v[4]
                    if d == -1: return 1 - v[3]
                    if d == -2: return 1 - v[4]
                add_fn(base + 3 + k, sgn, [bm1, b0, b1, yk, ykm1], ppk, ("sq_ppk",))
        top_col = base + 3 + L + 1
        if top_col < width:
            add_fn(top_col, -sgn, [b1], lambda v: v[0], ("sq_sext",))
    return items, cbox[0]

def word_terms(X, shift, width, neg=False):
    mod = 1 << width; sgn = -1 if neg else 1; items = []; c_acc = 0
    for i, a in enumerate(X):
        col = shift + i
        if not (0 <= col < width) or a in (0, None): continue
        if a == 1: c_acc = (c_acc + sgn * (1 << col)) % mod; continue
        w = wire_of(a); p = pol_of(a)
        items.append((col, sgn, (w,), 1 if p else 2, ("word",), [a], lambda v: v[0]))
    return items, c_acc

def mul_word_1bit(bit_atom, Y, shift, width, neg=False):
    mod = 1 << width; sgn = -1 if neg else 1; items = []; cbox = [0]
    add_fn = make_add_fn(width, items, cbox)
    for i, y in enumerate(Y):
        add_fn(shift + i, sgn, [bit_atom, y], lambda v: v[0] & v[1], ("and1",))
    return items, cbox[0]

def build_gate_for_l0_item(bb, pi_map, desc, atom_list):
    sigs = [mat_atom(bb, pi_map, a) for a in atom_list]
    kind = desc[0]
    if kind == "and1": return bb.and2(sigs[0], sigs[1])
    if kind == "brows_pp":
        return bb.mux4(sigs[0], sigs[1], bb.const(0), sigs[2], sigs[3], sigs[4])
    if kind in ("booth_neg", "booth_sext", "booth_pp"):
        neg = desc[1]; bm1, b0, b1 = sigs[0], sigs[1], sigs[2]
        eq01 = bb.inv(bb.xor2(bm1, b0))
        all_eq = bb.and2(eq01, bb.inv(bb.xor2(b0, b1)))
        is_two = bb.and2(eq01, bb.xor2(b0, b1))
        is_one = bb.xor2(bm1, b0)
        is_neg = bb.and2(bb.inv(b1) if neg else b1, bb.inv(all_eq))
        if kind == "booth_neg": return is_neg
        if kind == "booth_sext": return bb.inv(is_neg)
        yk, ykm1 = sigs[3], sigs[4]
        mag = bb.or2(bb.and2(is_one, yk), bb.and2(is_two, ykm1))
        return bb.and2(bb.inv(all_eq), bb.xor2(mag, is_neg))
    if kind in ("sq_odd", "sq_n2", "sq_n3", "sq_n4", "sq_pp0", "sq_ppk"):
        bm1, b0, b1 = sigs[0], sigs[1], sigs[2]
        is_one = bb.xor2(bm1, b0); eq01 = bb.inv(is_one); is_two = bb.and2(eq01, bb.xor2(b0, b1))
        if kind == "sq_odd": return is_one
        if kind == "sq_n2": return bb.inv(is_two)
        if kind == "sq_n3": return bb.or2(bb.and2(bb.inv(b1), bb.inv(bb.and2(bm1, b0))), bb.and2(bb.and2(bm1, b0), b1))
        if kind == "sq_n4": return bb.and2(bb.and2(bm1, b0), bb.inv(b1))
        if kind == "sq_pp0": return bb.xor2(bb.and2(is_one, sigs[3]), b1)
        mag = bb.or2(bb.and2(is_one, sigs[3]), bb.and2(is_two, sigs[4]))
        return bb.xor2(mag, b1)
    raise ValueError(kind)

def detect_gpc_linear(ins, outs):
    k = len(ins); m_out = len(outs)
    vecs = []
    for o in outs:
        vs, ons = tables[o]; perm = [ins.index(v) if v in ins else -1 for v in vs]
        vecs.append([1 if "".join("1" if (perm[j] >= 0 and (r >> perm[j]) & 1) else "0" for j in range(len(vs))) in ons else 0 for r in range(1 << k)])
    for perm in permutations(range(m_out)):
        for pm in range(1 << m_out):
            vals = [sum(((vecs[perm[b]][r] ^ ((pm >> b) & 1)) << b) for b in range(m_out)) for r in range(1 << k)]
            ws = []; ok = True
            for i in range(k):
                step = 1 << i
                ds = {vals[r | step] - vals[r] for r in range(1 << k) if not (r & step)}
                if len(ds) == 1 and abs(next(iter(ds))) in (0, 1, 2, 4): ws.append(next(iter(ds)))
                else: ok = False; break
            if ok: return vals[0], ws, [(b, outs[perm[b]], (pm >> b) & 1) for b in range(m_out)], m_out
    for w_mode in ("all1", "one2", "two2"):
        abs_ws = [(1,) * k] if w_mode == "all1" else (
            [tuple(2 if j == i else 1 for j in range(k)) for i in range(k)] if w_mode == "one2" else
            [tuple(2 if j in (i, i2) else 1 for j in range(k)) for i in range(k) for i2 in range(i + 1, k)]
        )
        for aw in abs_ws:
            for sm in range(1 << k):
                ws = [-aw[i] if ((sm >> i) & 1) else aw[i] for i in range(k)]
                base_off = sum(aw[i] for i in range(k) if ((sm >> i) & 1))
                S0 = [base_off + sum(ws[i] for i in range(k) if (r >> i) & 1) for r in range(1 << k)]
                for c_cell in range(4):
                    maxv = max(S0) + c_cell; m_tot = max(1, maxv.bit_length())
                    if m_tot > 4: continue
                    mapping = []; used_b = set(); ok_all = True
                    for j in range(m_out):
                        hit = None
                        for b in range(m_tot):
                            if b in used_b: continue
                            tv = [((S0[r] + c_cell) >> b) & 1 for r in range(1 << k)]
                            if vecs[j] == tv: hit = (b, outs[j], 0); break
                            if all(vecs[j][r] == (1 ^ tv[r]) for r in range(1 << k)): hit = (b, outs[j], 1); break
                        if hit is None: ok_all = False; break
                        used_b.add(hit[0]); mapping.append(hit)
                    if ok_all: return base_off + c_cell, ws, mapping, m_tot
    return None

def verify_heap_abc(name, h, W, l0_items, c0_init, lo_use, hi_use):
    mod = 1 << W
    live = claim_live(h["luts"], name); lset = set(live)
    decl_in = {wire_of(a) for _, _, _, _, _, al, _ in l0_items for a in al if wire_of(a) and is_live_atom(a)}
    decl_out = [a for c in range(lo_use, hi_use + 1) for a in h["rows"][c]]
    check_block_wiring(name, live, decl_in, decl_out)
    lev = {}
    def get_lev(u):
        if u not in lev:
            lev[u] = 1 + max((get_lev(v) for v in tables[u][0] if v in lset), default=0)
        return lev[u]
    for o in live: get_lev(o)
    l1_cand = [o for o in live if lev[o] == 1]

    l1_by_tt = defaultdict(list)
    for o in l1_cand:
        ins, ons = tables[o]; sv = tuple(sorted(ins))
        esv, ett = essential_canon(sv, tt_of_lut(ins, ons, sv))
        full = (1 << (1 << len(esv))) - 1
        l1_by_tt[(esv, ett)].append((o, 0)); l1_by_tt[(esv, ett ^ full)].append((o, 1))

    coeff_l0 = defaultdict(int); const_l0 = c0_init % mod
    used_l1 = {}; unmat_l0 = []
    for col, sgn, esv, ett, desc, atom_list, fn in l0_items:
        w_val = (sgn * (1 << col)) % mod
        if len(esv) == 1:
            if ett == 2: coeff_l0[esv[0]] = (coeff_l0[esv[0]] + w_val) % mod
            else: const_l0 = (const_l0 + w_val) % mod; coeff_l0[esv[0]] = (coeff_l0[esv[0]] - w_val) % mod
        elif (esv, ett) in l1_by_tt:
            o, pol = l1_by_tt[(esv, ett)][0]
            if o not in used_l1: used_l1[o] = (pol, desc, atom_list)
            if pol == 0: coeff_l0[o] = (coeff_l0[o] + w_val) % mod
            else: const_l0 = (const_l0 + w_val) % mod; coeff_l0[o] = (coeff_l0[o] - w_val) % mod
        else:
            unmat_l0.append((col, sgn, esv, ett, desc, atom_list))

    # --- ABC Piece 1: <name>.lev1 ---
    if used_l1:
        l1_luts = sorted(used_l1.keys())
        pi_w = sorted({v for o in l1_luts for v in tables[o][0]} |
                      {wire_of(a) for _, (_, _, al) in used_l1.items() for a in al if wire_of(a)})
        outs_l1 = [(f"b_{i}", ("!" + o) if used_l1[o][0] else o) for i, o in enumerate(l1_luts)]
        pi_map = write_ours_blif(WORK / f"{safe(name)}_l1_ours.blif", pi_w, outs_l1, l1_luts)
        bb = BlifBuilder([f"pi_{i}" for i in range(len(pi_w))])
        for i, o in enumerate(l1_luts):
            _, desc, atom_list = used_l1[o]
            bb.buf(build_gate_for_l0_item(bb, pi_map, desc, atom_list), out=f"b_{i}")
        bb.write(WORK / f"{safe(name)}_l1_ref.blif", [f"b_{i}" for i in range(len(l1_luts))])
        assert run_cec(WORK / f"{safe(name)}_l1_ours.blif", WORK / f"{safe(name)}_l1_ref.blif", f"{name}.lev1({len(l1_luts)}L)")

    # --- Group non-L0 live LUTs (multi-input GPCs + 1-input buffers/inverters) ---
    gpc_luts = [o for o in live if o not in used_l1]
    ess_in = {o: essential_canon(tuple(sorted(tables[o][0])), tt_of_lut(tables[o][0], tables[o][1], tuple(sorted(tables[o][0])))) for o in gpc_luts}
    buf_luts = [o for o in gpc_luts if len(ess_in[o][0]) <= 1]
    multi_luts = [o for o in gpc_luts if len(ess_in[o][0]) >= 2]
    by_in = defaultdict(list)
    for o in multi_luts: by_in[ess_in[o][0]].append(o)
    keys = sorted(by_in.keys(), key=len, reverse=True)
    # Partition each key's LUTs (in live order) into disjoint valid GPC sub-groups
    sub_by_k = {}
    for k in keys:
        ks_sorted = sorted(k)
        full_k = (1 << (1 << len(k))) - 1
        subs = []
        for o in by_in[k]:
            tt_o = min(ess_in[o][1], ess_in[o][1] ^ full_k)
            placed = False
            for sg in subs:
                if len(sg) < 4 and lev[o] == lev[sg[0]]:
                    if all(min(ess_in[u][1], ess_in[u][1] ^ full_k) != tt_o for u in sg):
                        if detect_gpc_linear(ks_sorted, sorted(sg + [o])) is not None:
                            sg.append(o); placed = True; break
            if not placed:
                subs.append([o])
        sub_by_k[k] = subs
    groups = []
    consumed = set()
    for k in keys:
        ks = set(k); ks_sorted = sorted(ks)
        for si, sg in enumerate(sub_by_k[k]):
            if (k, si) in consumed: continue
            consumed.add((k, si))
            outs = list(sg)
            det = detect_gpc_linear(ks_sorted, sorted(outs))
            if det is not None and len(outs) < det[3]:
                for k2 in keys:
                    if set(k2) < ks:
                        for si2, sg2 in enumerate(sub_by_k[k2]):
                            if (k2, si2) in consumed: continue
                            if lev[sg2[0]] == lev[outs[0]]:
                                cand = sorted(outs + sg2)
                                det2 = detect_gpc_linear(ks_sorted, cand)
                                if det2 is not None and det2[3] == det[3]:
                                    outs = cand; consumed.add((k2, si2))
                                    if len(outs) == det[3]: break
                    if len(outs) == det[3]: break
            groups.append((ks_sorted, sorted(outs)))
    for o in buf_luts: groups.append((list(ess_in[o][0]), [o]))

    out_to_g = {o: idx for idx, (_, outs) in enumerate(groups) for o in outs}
    order = []; seen = set()
    def vis(idx):
        if idx in seen: return
        seen.add(idx)
        for v in groups[idx][0]:
            if v in out_to_g: vis(out_to_g[v])
        order.append(idx)
    for i in range(len(groups)): vis(i)

    rows = h["rows"]
    coeff = defaultdict(int); const_cur = 0
    for c in range(lo_use, hi_use + 1):
        for a in rows[c]:
            if a in (0, None): continue
            if a == 1: const_cur = (const_cur + (1 << c)) % mod; continue
            w = wire_of(a); p = pol_of(a)
            if p == 0: coeff[w] = (coeff[w] + (1 << c)) % mod
            else: const_cur = (const_cur + (1 << c)) % mod; coeff[w] = (coeff[w] - (1 << c)) % mod
            if coeff[w] == 0: del coeff[w]

    gpc_specs = []; pruned_terms = []
    for idx in reversed(order):
        ins, outs = groups[idx]
        if not any(o in coeff for o in outs): continue
        if len(outs) == 1 and len(ins) <= 1:
            o = outs[0]; w = coeff.pop(o); esv, ett = ess_in[o]
            if len(esv) == 0:
                if ett == 1: const_cur = (const_cur + w) % mod
                gpc_specs.append((ins, 1 if ett == 1 else 0, [], [(0, o, 0)], 1))
            else:
                x = esv[0]
                if ett == 2:
                    coeff[x] = (coeff[x] + w) % mod
                    gpc_specs.append((ins, 0, [1], [(0, o, 0)], 1))
                else:
                    const_cur = (const_cur + w) % mod; coeff[x] = (coeff[x] - w) % mod
                    gpc_specs.append((ins, 1, [-1], [(0, o, 0)], 1))
                if coeff[x] == 0: del coeff[x]
            continue
        det = detect_gpc_linear(ins, outs)
        assert det is not None, f"{name}: non-GPC group {ins} -> {outs}"
        val0, ws, mapping, m_tot = det
        mapping.sort(key=lambda x: x[0])
        cands_W = []
        for b, o, p in mapping:
            if o not in coeff: continue
            sc = (coeff[o] * (-1 if p else 1)) % mod
            if sc >= (1 << (W - 1)): sc -= mod
            if sc != 0 and sc % (1 << b) == 0:
                wb = sc // (1 << b)
                if wb != 0 and (abs(wb) & (abs(wb) - 1)) == 0: cands_W.append(wb)
        if not cands_W:
            b0, o0, p0 = next(x for x in mapping if x[1] in coeff)
            sc = (coeff[o0] * (-1 if p0 else 1)) % mod
            if sc >= (1 << (W - 1)): sc -= mod
            W_base = sc // (1 << b0)
        else:
            W_base = max(set(cands_W), key=lambda wb: sum(1 for b, o, p in mapping if coeff.get(o, 0) == ((wb * (1 << b) * (-1 if p else 1)) % mod)))
        for b, o, p in mapping:
            wb = (W_base * (1 << b)) % mod
            if p == 0: coeff[o] = (coeff[o] - wb) % mod
            else: const_cur = (const_cur - wb) % mod; coeff[o] = (coeff[o] + wb) % mod
            if coeff[o] == 0: del coeff[o]
        const_cur = (const_cur + W_base * val0) % mod
        for w_in, wi in zip(ins, ws):
            if wi != 0:
                coeff[w_in] = (coeff[w_in] + W_base * wi) % mod
                if coeff[w_in] == 0: del coeff[w_in]
        live_bs = {b for b, _, _ in mapping}
        for b in range(m_tot):
            if b not in live_bs:
                wb = W_base * (1 << b)
                if abs(wb) < (1 << W): pruned_terms.append(wb)
        gpc_specs.append((ins, val0, ws, mapping, m_tot))

    # --- ABC Piece 2: <name>.comp ---
    comp_luts_list = [o for _, _, _, mp, _ in gpc_specs for _, o, _ in mp]
    if gpc_specs:
        pi_w = sorted({v for o in comp_luts_list for v in tables[o][0]})
        pi_map = {w: f"pi_{i}" for i, w in enumerate(pi_w)}
        ours_lines = [".model m", ".inputs " + " ".join(f"pi_{i}" for i in range(len(pi_w)))]
        ours_outs = []; ours_gates = []
        bb_r = BlifBuilder([f"pi_{i}" for i in range(len(pi_w))])
        ref_outs = []
        for gi, (ins, val0, ws, mapping, m_tot) in enumerate(gpc_specs):
            c_rem = val0; cols = [[] for _ in range(m_tot)]
            for w_in, wi in zip(ins, ws):
                if wi == 0: continue
                a = abs(wi); sh = a.bit_length() - 1; assert a == (1 << sh)
                sig = pi_map[w_in]
                if wi > 0: cols[sh].append(sig)
                else: cols[sh].append(bb_r.inv(sig)); c_rem -= a
            assert c_rem >= 0
            for b in range(m_tot):
                if (c_rem >> b) & 1: cols[b].append(bb_r.const(1))
            ref_bits = bb_r.add_cols(cols, m_tot)
            for b, o, pol in mapping:
                onm = f"g{gi}_{b}"; vs, ons = tables[o]; vsm = [pi_map[v] for v in vs]
                if pol == 0: ours_gates.append((onm, vsm, [(r + " 1" if vs else "1") for r in sorted(ons)]))
                else:
                    tmp = f"t_{onm}"
                    ours_gates.append((tmp, vsm, [(r + " 1" if vs else "1") for r in sorted(ons)]))
                    ours_gates.append((onm, [tmp], ["0 1"]))
                ours_outs.append(onm); bb_r.buf(ref_bits[b], out=onm); ref_outs.append(onm)
        ours_lines.append(".outputs " + " ".join(ours_outs))
        for o, vs, rows_g in ours_gates:
            if not rows_g: ours_lines.append(".names " + o)
            else: ours_lines.append(".names " + " ".join(vs + [o])); ours_lines.extend(rows_g)
        ours_lines.append(".end")
        (WORK / f"{safe(name)}_comp_ours.blif").write_text("\n".join(ours_lines) + "\n")
        bb_r.write(WORK / f"{safe(name)}_comp_ref.blif", ref_outs)
        assert run_cec(WORK / f"{safe(name)}_comp_ours.blif", WORK / f"{safe(name)}_comp_ref.blif", f"{name}.comp({len(gpc_specs)}g,{len(comp_luts_list)}L)")

    # Verify every live LUT in the heap was actually checked by a stock-ABC cec piece
    checked_luts = set(used_l1.keys()) | set(comp_luts_list)
    assert checked_luts == lset, f"{name}: unchecked live LUTs: {len(lset - checked_luts)} {sorted(lset - checked_luts)[:5]}"
    cec_covered_luts.update(checked_luts)

    # Exact telescoping check (mod 2^(hi_use+1))
    mod_live = 1 << (hi_use + 1)
    dc_m = (const_cur - const_l0) % mod_live
    if dc_m >= (mod_live >> 1): dc_m -= mod_live
    lo_min = dc_m; lo_max = dc_m
    for w in set(coeff) | set(coeff_l0):
        dm = (coeff.get(w, 0) - coeff_l0.get(w, 0)) % mod_live
        if dm == 0: continue
        if dm >= (mod_live >> 1): dm -= mod_live
        assert (abs(dm) & -abs(dm)) < (1 << lo_use), f"{name}: live diff on {w}: {dm} (lo_use={lo_use})"
        if dm > 0: lo_max += dm
        else: lo_min += dm
    for col, sgn, _, _, _, _ in unmat_l0:
        if col <= hi_use:
            assert col < lo_use, f"{name}: unmat L0 at col {col} >= lo_use={lo_use}"
            v = -sgn * (1 << col)
            if v > 0: lo_max += v
            else: lo_min += v
    for wb in pruned_terms:
        wm = (-wb) % mod_live
        if wm >= (mod_live >> 1): wm -= mod_live
        if wm > 0: lo_max += wm
        else: lo_min += wm
    if lo_use == 0:
        assert lo_min == 0 and lo_max == 0, f"{name}: non-zero residual [{lo_min}, {lo_max}]"
    else:
        assert -(2 << lo_use) < lo_min and lo_max <= 0, f"{name}: drop [{lo_min/(1<<lo_use):.3f}, {lo_max/(1<<lo_use):.3f}]"
    n1_in_heap = sum(1 for o in live if len(tables[o][0]) == 1)
    print(f"  -> {name} telescoping EXACT (rows[{lo_use}..{hi_use}], live={len(live)}, single_in={n1_in_heap}, drop/2^lo=[{lo_min/(1<<lo_use):.3f}, {lo_max/(1<<lo_use):.3f}])", flush=True)

def verify_adder_abc(name, blk, rows, width, out_indices=None):
    luts = claim_live(blk["luts"], name)
    if out_indices is None: out_indices = list(range(width))
    live_idx = [c for c in out_indices if is_live_atom(blk["out"][c])]
    assert live_idx
    max_c = max(live_idx)
    pi_w = sorted({wire_of(a) for r in rows[:max_c + 1] for a in r if wire_of(a) and is_live_atom(a)})
    check_block_wiring(name, luts, pi_w, [blk["out"][c] for c in live_idx])
    outs_a = [(f"o{c}", blk["out"][c]) for c in live_idx]
    pi_map = write_ours_blif(WORK / f"{safe(name)}_ours.blif", pi_w, outs_a, luts)
    bb = BlifBuilder([f"pi_{i}" for i in range(len(pi_w))])
    cols = [[mat_atom(bb, pi_map, a) for a in rows[c] if a not in (0, None) and is_live_atom(a)] for c in range(max_c + 1)]
    s_bits = bb.add_cols(cols, max_c + 1)
    for c in live_idx: bb.buf(s_bits[c], out=f"o{c}")
    bb.write(WORK / f"{safe(name)}_ref.blif", [f"o{c}" for c in live_idx])
    assert run_cec(WORK / f"{safe(name)}_ours.blif", WORK / f"{safe(name)}_ref.blif", f"{name}({len(luts)}L,live={len(live_idx)}/{len(out_indices)})")
    cec_covered_luts.update(luts)
    return blk["out"]

def verify_digits_abc(name, blk, src_words, n):
    luts = claim_live(blk["luts"], name)
    digs = blk["out"]; j = len(digs); wd = 4 ** j
    pi_w = sorted({wire_of(a) for a in src_words if wire_of(a)})
    outs_d = [(f"s{2*(j-1-tix)+h}", digs[tix][h]) for tix in range(j) for h in (0, 1)]
    check_block_wiring(name, luts, pi_w, [a for _, a in outs_d])
    pi_map = write_ours_blif(WORK / f"{safe(name)}_ours.blif", pi_w, outs_d, luts)
    bb = BlifBuilder([f"pi_{i}" for i in range(len(pi_w))])
    seen = None; therm = {}
    for q in range(1, wd):
        src = wd - q - (wd - n)
        a = src_words[src] if 0 <= src < n else 0
        is_z = bb.const(1) if a in (0, None) else bb.inv(mat_atom(bb, pi_map, a))
        seen = is_z if seen is None else bb.and2(seen, is_z)
        therm[q] = seen
    for bit in range(2 * j):
        acc = None
        for q in range(1 << bit, wd, 1 << bit):
            acc = therm[q] if acc is None else bb.xor2(acc, therm[q])
        bb.buf(acc, out=f"s{bit}")
    bb.write(WORK / f"{safe(name)}_ref.blif", [nm for nm, _ in outs_d])
    assert run_cec(WORK / f"{safe(name)}_ours.blif", WORK / f"{safe(name)}_ref.blif", f"{name}({len(luts)}L)")
    cec_covered_luts.update(luts)
    return digs

def verify_shift_left_abc(name, blk, src, digs, width, step_mult):
    luts = claim_live(blk["luts"], name)
    j = len(digs); out_word = blk["stages"][-1]
    live_idx = [c for c in range(width) if is_live_atom(out_word[c])]
    pi_w = sorted({wire_of(a) for a in list(src) + [d for dg in digs for d in dg] if wire_of(a) and is_live_atom(a)})
    check_block_wiring(name, luts, pi_w, [out_word[c] for c in live_idx])
    pi_map = write_ours_blif(WORK / f"{safe(name)}_ours.blif", pi_w, [(f"o{c}", out_word[c]) for c in live_idx], luts)
    bb = BlifBuilder([f"pi_{i}" for i in range(len(pi_w))])
    cur = [mat_atom(bb, pi_map, a) if is_live_atom(a) else bb.const(0) for a in src]; c0 = bb.const(0)
    for tix, dg in enumerate(digs):
        step = step_mult * (4 ** (j - 1 - tix))
        d0, d1 = mat_atom(bb, pi_map, dg[0]), mat_atom(bb, pi_map, dg[1])
        nxt = []
        for c in range(width):
            s = [cur[c - q * step] if 0 <= c - q * step < len(cur) else c0 for q in range(4)]
            nxt.append(bb.mux4(d0, d1, s[0], s[1], s[2], s[3]))
        cur = nxt
    for c in live_idx: bb.buf(cur[c], out=f"o{c}")
    bb.write(WORK / f"{safe(name)}_ref.blif", [f"o{c}" for c in live_idx])
    assert run_cec(WORK / f"{safe(name)}_ours.blif", WORK / f"{safe(name)}_ref.blif", f"{name}({len(luts)}L,live={len(live_idx)}/{width})")
    cec_covered_luts.update(luts)
    return out_word

def verify_anyof_abc(name, blk, src_atoms):
    luts = claim_live(blk["luts"], name)
    pi_w = sorted({wire_of(a) for a in src_atoms if wire_of(a)})
    check_block_wiring(name, luts, pi_w, [blk["out"]])
    pi_map = write_ours_blif(WORK / f"{safe(name)}_ours.blif", pi_w, [("nz", blk["out"])], luts)
    bb = BlifBuilder([f"pi_{i}" for i in range(len(pi_w))])
    acc = None
    for a in src_atoms:
        if a in (0, None): continue
        s = mat_atom(bb, pi_map, a)
        acc = s if acc is None else bb.or2(acc, s)
    bb.buf(acc if acc else bb.const(0), out="nz")
    bb.write(WORK / f"{safe(name)}_ref.blif", ["nz"])
    assert run_cec(WORK / f"{safe(name)}_ours.blif", WORK / f"{safe(name)}_ref.blif", f"{name}({len(luts)}L)")
    cec_covered_luts.update(luts)
    return blk["out"]

def triple_rows(word):
    """Column rows for 3 * word = word + 2 * word (width = len(word) + 2)."""
    w = len(word) + 2
    rows = []
    for c in range(w):
        r = []
        if c < len(word): r.append(word[c])
        if 1 <= c <= len(word): r.append(word[c - 1])
        rows.append(r)
    return rows

# === RUN FULL newton-div-depth-v1 VERIFICATION ===
n = 64
A = [f"a[{i}]" for i in range(n)]; B = [f"b[{i}]" for i in range(n)]
assert inputs == A + B and outputs == [f"quotient[{i}]" for i in range(n)] + [f"remainder[{i}]" for i in range(n)]

digs = verify_digits_abc("digits", cert["digits"], B, n)

d3_hl = claim_live(cert["d3"]["heap"]["luts"], "d3.heap"); assert len(d3_hl) == 0
d3 = verify_adder_abc("d3.adder", cert["d3"], triple_rows(B), 66)

dn = verify_shift_left_abc("dn", cert["dn"], B, digs, 64, 1)
dn3 = verify_shift_left_abc("dn3", cert["dn3"], d3, digs, 66, 1)
x_full = verify_shift_left_abc("x_full", cert["x_full"], A, digs, 127, 1)
x_hi = x_full[57:127]

xhi3_hl = claim_live(cert["x_hi3"]["heap"]["luts"], "x_hi3.heap"); assert len(xhi3_hl) == 0
x_hi3 = verify_adder_abc("x_hi3.adder", cert["x_hi3"], triple_rows(x_hi), 72)

# Seed 12-input ROM (M0[0..13]) + exact integer 4,096-bin sanity checks
sd = cert["seed"]; assert sd["ix"] == dn[51:63]
sd_luts = claim_live(sd["luts"], "seed"); M0 = sd["M0"]
pi_w = [wire_of(a) for a in sd["ix"]]; assert len(set(pi_w)) == 12
check_block_wiring("seed_rom12", sd_luts, pi_w, M0[:14])
m0_tbl = []
for idx in range(4096):
    d_min = (4096 + idx) << 51; d_max = ((4096 + idx + 1) << 51) - 1
    m0_e = ((1 << 77) - 1) // d_max; m0_tbl.append(m0_e)
    eps0_min = (1 << 77) - m0_e * d_max; eps0_max = (1 << 77) - m0_e * d_min
    assert 0 < eps0_min and eps0_max < (1 << 66)
    assert ((m0_e << 72) + m0_e * (eps0_max >> 5)) >> 14 < (1 << 73)
    assert (eps0_max ** 6) < (1 << 392)
pi_map = write_ours_blif(WORK / "seed_ours.blif", pi_w, [(f"m_{q}", M0[q]) for q in range(14)], sd_luts)
bb = BlifBuilder([f"pi_{i}" for i in range(12)])
r_m0 = bb.emit_rom12([mat_atom(bb, pi_map, sd["ix"][q]) for q in range(12)], m0_tbl, 14)
for q in range(14): bb.buf(r_m0[q], out=f"m_{q}")
bb.write(WORK / "seed_ref.blif", [f"m_{q}" for q in range(14)])
assert run_cec(WORK / "seed_ours.blif", WORK / "seed_ref.blif", f"seed_rom12({len(sd_luts)}L)")
cec_covered_luts.update(sd_luts)

# eps0_heap (92-bit, radix-4 3x b_rows) + eps0_add + c_e5
it1, c1 = b_rows_terms(M0, dn, dn3, 0, 92, col_lo=0, neg=True)
verify_heap_abc("eps0_heap", cert["eps0_heap"], 92, it1, (c1 + (1 << 77)) % (1 << 92), 0, 91)
e0_rows = cert["eps0_heap"]["rows"]
eps0 = verify_adder_abc("eps0_add", cert["eps0_add"], e0_rows[:66], 66)
c_e5 = verify_adder_abc("c_e5", cert["c_e5"], e0_rows[:5] + [[]], 6, [5])[5]
E0a_5 = [e0_rows[5 + k][0] if len(e0_rows[5 + k]) >= 1 else 0 for k in range(87)]
E0b_5 = [e0_rows[5 + k][1] if len(e0_rows[5 + k]) >= 2 else 0 for k in range(87)]

# P1 (87-bit exact heap, no Booth truncation)
it1, c1 = word_terms(M0, 72, 87)
it2, c2 = booth_terms(M0, E0a_5, 0, 87, col_lo=0, neg=False)
it3, c3 = booth_terms(M0, E0b_5, 0, 87, col_lo=0, neg=False)
it4, c4 = mul_word_1bit(c_e5, M0, 0, 87, neg=False)
verify_heap_abc("P1.heap", cert["P1"]["heap"], 87, it1+it2+it3+it4, (c1+c2+c3+c4)%(1<<87), 0, 86)
P1 = verify_adder_abc("P1.adder", cert["P1"], cert["P1"]["heap"]["rows"], 87)[14:87]

# W1 (91-bit heap, radix-4 3x b_rows sliced at col_lo=50)
it1, c1 = b_rows_terms(P1[2:73], x_hi, x_hi3, 0, 141, col_lo=50, neg=False)
verify_heap_abc("W1.heap", cert["W1"]["heap"], 91, it1, c1, 0, 90)
W1 = verify_adder_abc("W1.adder", cert["W1"], cert["W1"]["heap"]["rows"], 91)[16:91]

# u1 (86-bit exact SymBoothSq)
it1, c1 = sym_booth_sq_terms(eps0[23:66], 0, 86, neg=False)
verify_heap_abc("u1.heap", cert["u1"]["heap"], 86, it1, c1, 0, 85)
u1 = verify_adder_abc("u1.adder", cert["u1"], cert["u1"]["heap"]["rows"], 86)[40:86]

# u2 (48-bit exact SymBoothSq, zero pruned low columns)
it1, c1 = sym_booth_sq_terms(u1[22:46], 0, 48, neg=False)
verify_heap_abc("u2.heap", cert["u2"]["heap"], 48, it1, c1, 0, 47)
u2 = verify_adder_abc("u2.adder", cert["u2"], cert["u2"]["heap"]["rows"], 48)[24:48]

# Q0_heap (144-bit exact heap) + Q0_add + c_q78 + carry-save Q0a/Q0b
it1, c1 = word_terms(W1, 68, 144)
it2, c2 = booth_terms(u1, W1, 0, 144, col_lo=0, neg=False)
it3, c3 = booth_terms(u2, W1, 0, 144, col_lo=0, neg=False)
verify_heap_abc("Q0_heap", cert["Q0_heap"], 144, it1+it2+it3, (c1+c2+c3)%(1<<144), 0, 143)
q0_rows = cert["Q0_heap"]["rows"]
Q0 = verify_adder_abc("Q0_add", cert["Q0_add"], q0_rows[:142], 142, list(range(78, 142)))[78:142]
c_q78 = verify_adder_abc("c_q78", cert["c_q78"], q0_rows[:78] + [[]], 79, [78])[78]
Q0a = [q0_rows[78 + k][0] if len(q0_rows[78 + k]) >= 1 else 0 for k in range(66)]
Q0b = [q0_rows[78 + k][1] if len(q0_rows[78 + k]) >= 2 else 0 for k in range(66)]

# Q1 = Q0 + 1
q1_hl = claim_live(cert["Q1"]["heap"]["luts"], "Q1.heap"); assert len(q1_hl) == 0
Q1 = verify_adder_abc("Q1.adder", cert["Q1"], [[Q0[0], 1]] + [[Q0[c]] for c in range(1, 64)], 64)

# R_early_heap (66-bit, A - Q0a*B - Q0b*B via radix-4 3x b_rows)
it1, c1 = word_terms(A, 0, 66)
it2, c2 = b_rows_terms(Q0a, B, d3, 0, 66, col_lo=0, neg=True)
it3, c3 = b_rows_terms(Q0b, B, d3, 0, 66, col_lo=0, neg=True)
verify_heap_abc("R_early_heap", cert["R_early_heap"], 66, it1+it2+it3, (c1+c2+c3)%(1<<66), 0, 65)
re_rows = cert["R_early_heap"]["rows"]

# R0 = (re_rows - c_q78 * B) mod 2^64 (R0.heap col 64 unused; exact mod 2^64 on rows[0..63])
it1, c1 = word_terms([r[0] if len(r) >= 1 else 0 for r in re_rows[:64]], 0, 65)
it2, c2 = word_terms([r[1] if len(r) >= 2 else 0 for r in re_rows[:64]], 0, 65)
it3, c3 = mul_word_1bit(c_q78, B, 0, 65, neg=True)
verify_heap_abc("R0.heap", cert["R0"]["heap"], 65, it1+it2+it3, (c1+c2+c3)%(1<<65), 0, 63)
R0 = verify_adder_abc("R0.adder", cert["R0"], cert["R0"]["heap"]["rows"][:64], 64, list(range(64)))[:64]

# R1 = (re_rows - (1 + c_q78) * B) mod 2^66
it1, c1 = word_terms([r[0] if len(r) >= 1 else 0 for r in re_rows], 0, 66)
it2, c2 = word_terms([r[1] if len(r) >= 2 else 0 for r in re_rows], 0, 66)
it3, c3 = word_terms(B, 0, 66, neg=True)
it4, c4 = mul_word_1bit(c_q78, B, 0, 66, neg=True)
verify_heap_abc("R1.heap", cert["R1"]["heap"], 66, it1+it2+it3+it4, (c1+c2+c3+c4)%(1<<66), 0, 65)
R1 = verify_adder_abc("R1.adder", cert["R1"], cert["R1"]["heap"]["rows"], 66)
n1 = R1[65]; assert n1 == cert["select"]["n1"]

# nzd = (B != 0)
nzd = verify_anyof_abc("nzd", cert["nzd"], B)

# Output selection muxes
sel_luts = claim_live(cert["select"]["luts"], "select")
sel_pi = sorted({wire_of(a) for a in A + list(Q0) + list(Q1) + list(R0) + list(R1[:64]) + [n1, nzd] if wire_of(a)})
sel_outs = [(f"q_{i}", f"quotient[{i}]") for i in range(64)] + [(f"r_{i}", f"remainder[{i}]") for i in range(64)]
check_block_wiring("select", sel_luts, sel_pi, [a for _, a in sel_outs])
pi_map = write_ours_blif(WORK / "sel_ours.blif", sel_pi, sel_outs, sel_luts)
bb = BlifBuilder([f"pi_{i}" for i in range(len(sel_pi))])
s_n1 = mat_atom(bb, pi_map, n1); s_nz = mat_atom(bb, pi_map, nzd)
c1_b = bb.const(1)
for i in range(64):
    q_sel = bb.mux2(s_n1, mat_atom(bb, pi_map, Q0[i]), mat_atom(bb, pi_map, Q1[i]))
    bb.buf(bb.mux2(s_nz, q_sel, c1_b), out=f"q_{i}")
    r_sel = bb.mux2(s_n1, mat_atom(bb, pi_map, R0[i]), mat_atom(bb, pi_map, R1[i]))
    bb.buf(bb.mux2(s_nz, r_sel, mat_atom(bb, pi_map, A[i])), out=f"r_{i}")
bb.write(WORK / "sel_ref.blif", [nm for nm, _ in sel_outs])
assert run_cec(WORK / "sel_ours.blif", WORK / "sel_ref.blif", f"select({len(sel_luts)}L)")
cec_covered_luts.update(sel_luts)

assert set(outputs) <= available_wires, f"Unwired POs: {sorted(set(outputs) - available_wires)[:5]}"
unclaimed = set(tables) - used_luts
assert not unclaimed, f"Unclaimed live LUTs: {len(unclaimed)} {sorted(unclaimed)[:10]}"
uncec = set(tables) - cec_covered_luts
assert not uncec, f"Live LUTs missing from ABC cec miters: {len(uncec)} {sorted(uncec)[:10]}"
closed = sum(1 for r in results if r["eq"])
tot_t = round(sum(r["seconds"] for r in results), 3)
print(f"\n=== CUT-MAP WIRING: {wired_blocks} blocks verified (0 undeclared inputs, acyclic, POs covered) ===", flush=True)
print(f"=== DIV-DEPTH-54 RESULT: {closed}/{len(results)} closed, total_abc={tot_t}s, all_live_luts={len(used_luts)} (multi_in={n2_luts}, single_in={n1_luts}, cec_covered={len(cec_covered_luts)}) ===", flush=True)
(OUT / "summary.json").write_text(json.dumps({
    "target": "div_depth_2027_fp", "gz_sha256": file_sha, "blif_sha256": blif_sha,
    "closed": closed, "total": len(results), "seconds": tot_t,
    "live_luts": len(used_luts), "multi_in_luts": n2_luts, "single_in_luts": n1_luts,
    "cec_covered_luts": len(cec_covered_luts), "wired_blocks": wired_blocks, "pieces": results
}, indent=2) + "\n")
assert closed == len(results) and len(results) > 0, f"FAILED: {closed}/{len(results)} pieces closed"
