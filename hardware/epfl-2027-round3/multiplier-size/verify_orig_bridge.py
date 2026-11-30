#!/usr/bin/env python3
"""Self-contained 5-piece stock-ABC cec bridge for original EPFL arithmetic/multiplier.aig -> exact A * B.

Proves arithmetic/multiplier.aig (128 PIs a[0..63], b[0..63]; 128 POs f[0..127]; 27,062 ANDs)
computes exact unsigned 64x64 multiplication A * B modulo 2^128 (exact over Z since A*B < 2^128)
using 5 stock Berkeley ABC `cec` calls plus independent algebraic replay and cut-map wiring checks:
  1. mul.3B          : proves 66 internal wires equal B + 2*B (exact 3*B).
  2. mul.booth8_rows : proves all 1,431 present 1's-complement Radix-8 Booth row bits from (a, b, 3*B).
  3. mul.dc_zero     : proves every global don't-care / mutual-exclusivity obligation D_i == 0 from PIs.
  4. mul.cells       : batch-verifies every unzipped FA, HA, DC-FA/HA (conditioned on proved D_i==0),
                       bit-127 XOR, MUTEX-OR, SHANNON, and AND_NOR linear cell in one cec call.
  5. mul.resid       : verifies all zero-carry residual column windows against the remaining Booth-8 terms,
                       telescoping modulo 2^128 to exact PO[0..127] == A * B.
"""
import argparse, hashlib, json, random, subprocess, sys, tempfile, time
from collections import defaultdict
from pathlib import Path

sys.setrecursionlimit(250000)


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
    def or2(self, a, b, out=None): w = out or self.fresh("o"); self.gates.append((w, [a, b], ["1- 1", "-1 1"])); return w
    def xor2(self, a, b, out=None): w = out or self.fresh("x"); self.gates.append((w, [a, b], ["10 1", "01 1"])); return w
    def ha(self, a, b): return self.xor2(a, b), self.and2(a, b)
    def fa(self, a, b, c):
        s = self.fresh("fas"); co = self.fresh("fac")
        self.gates.append((s, [a, b, c], ["100 1", "010 1", "001 1", "111 1"]))
        self.gates.append((co, [a, b, c], ["11- 1", "1-1 1", "-11 1"]))
        return s, co
    def add_ripple(self, A_w, B_w, width):
        c0 = self.const(0); S = []; carry = None
        for i in range(width):
            a = A_w[i] if i < len(A_w) else c0; b = B_w[i] if i < len(B_w) else c0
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
    def write(self, path, outputs):
        lines = [".model m", ".inputs " + " ".join(self.inputs), ".outputs " + " ".join(outputs)]
        for o, vs, rows in self.gates:
            if not rows: lines.append(".names " + o)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")


def booth8_row_ref(bb, A_w, B_w, B3_w, j, n=64):
    """Emit 1's-complement Radix-8 Booth row j of length n+2 bits (exact for any n >= 4)."""
    c0 = bb.const(0)
    bm1 = A_w[3 * j - 1] if (j > 0 and 3 * j - 1 < n) else c0
    b0 = A_w[3 * j] if 3 * j < n else c0
    b1 = A_w[3 * j + 1] if 3 * j + 1 < n else c0
    b2 = A_w[3 * j + 2] if 3 * j + 2 < n else c0
    nb2, nb1, nb0, nbm1 = bb.inv(b2), bb.inv(b1), bb.inv(b0), bb.inv(bm1)
    def m4(x2, x1, x0, xm1): return bb.and2(bb.and2(x2, x1), bb.and2(x0, xm1))
    s1 = bb.or2(bb.or2(m4(nb2, nb1, nb0, bm1), m4(nb2, nb1, b0, nbm1)), bb.or2(m4(b2, b1, nb0, bm1), m4(b2, b1, b0, nbm1)))
    s2 = bb.or2(bb.or2(m4(nb2, nb1, b0, bm1), m4(nb2, b1, nb0, nbm1)), bb.or2(m4(b2, nb1, b0, bm1), m4(b2, b1, nb0, nbm1)))
    s3 = bb.or2(bb.or2(m4(nb2, b1, nb0, bm1), m4(nb2, b1, b0, nbm1)), bb.or2(m4(b2, nb1, nb0, bm1), m4(b2, nb1, b0, nbm1)))
    s4 = bb.or2(m4(nb2, b1, b0, bm1), m4(b2, nb1, nb0, nbm1))
    row = []
    for k in range(n + 2):
        bk = B_w[k] if k < n else c0
        bkm1 = B_w[k - 1] if (0 < k <= n) else c0
        bkm2 = B_w[k - 2] if (1 < k <= n + 1) else c0
        mag_k = bb.or2(bb.or2(bb.and2(s1, bk), bb.and2(s2, bkm1)), bb.or2(bb.and2(s3, B3_w[k]), bb.and2(s4, bkm2)))
        row.append(bb.xor2(mag_k, b2))
    return row


def build_booth8_mul_ref(n):
    """Standalone n x n -> 2n Radix-8 Booth reference generator."""
    A_w = [f"pa_{i}" for i in range(n)]
    B_w = [f"pb_{i}" for i in range(n)]
    bb = BlifBuilder(A_w + B_w)
    c0 = bb.const(0)
    B3_w = bb.add_ripple(B_w + [c0, c0], [c0] + B_w + [c0], n + 2)
    n_rows = (n // 3) + 1
    cols = [[] for _ in range(2 * n)]
    const_off = 0
    for j in range(n_rows):
        row = booth8_row_ref(bb, A_w, B_w, B3_w, j, n=n)
        for k in range(n + 2):
            if 3 * j + k < 2 * n: cols[3 * j + k].append(row[k])
        if 3 * j + 2 < n:
            neg = A_w[3 * j + 2]
            if 3 * j < 2 * n: cols[3 * j].append(neg)
            if 3 * j + n + 2 < 2 * n:
                cols[3 * j + n + 2].append(bb.inv(neg))
                const_off -= (1 << (3 * j + n + 2))
    const_mod = const_off & ((1 << (2 * n)) - 1)
    for b in range(2 * n):
        if (const_mod >> b) & 1: cols[b].append(bb.const(1))
    out_w = bb.add_cols(cols, 2 * n)
    outs = [f"f_{i}" for i in range(2 * n)]
    for i in range(2 * n): bb.buf(out_w[i], out=outs[i])
    return bb, outs


def main():
    ap = argparse.ArgumentParser(description="5-piece stock-ABC cec bridge for original EPFL multiplier.aig")
    ap.add_argument("--aig", required=True, help="Path to original EPFL multiplier.aig")
    ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
    ap.add_argument("--out", default=None, help="Optional directory to write orig_bridge_summary.json")
    args = ap.parse_args()

    td = tempfile.TemporaryDirectory(prefix="epfl_mul_orig_")
    W = Path(td.name)
    OUT = Path(args.out) if args.out else W
    OUT.mkdir(parents=True, exist_ok=True)
    ABC = args.abc

    araw = Path(args.aig).read_bytes()
    aig_sha = hashlib.sha256(araw).hexdigest()
    print(f"multiplier.aig sha256 = {aig_sha}", flush=True)

    nl = araw.index(b"\n")
    hdr = araw[:nl].decode("ascii").split()
    assert hdr[0] == "aig", f"Unexpected AIGER header: {hdr}"
    M, I, L, O, A = map(int, hdr[1:6])
    assert (I, L, O) == (128, 0, 128), f"Unexpected I/L/O: {(I, L, O)}"

    pos = nl + 1; outs = []
    for _ in range(O):
        nl2 = araw.index(b"\n", pos); outs.append(int(araw[pos:nl2])); pos = nl2 + 1
    ands = []
    def get_u():
        nonlocal pos
        x = 0; sh = 0
        while True:
            b = araw[pos]; pos += 1; x |= (b & 0x7f) << sh
            if not (b & 0x80): return x
            sh += 7
    for i in range(A):
        lhs = 2 * (I + 1 + i); d0 = get_u(); d1 = get_u(); r0 = lhs - d0; r1 = r0 - d1
        assert r0 < lhs and r1 <= r0, f"AIGER topological invariant violated at gate {lhs >> 1}"
        ands.append((lhs, r0, r1))
    and_map = {lhs >> 1: (r0, r1) for lhs, r0, r1 in ands}

    # Discovery simulation (hint oracle ONLY; every logical equivalence is proved by stock ABC cec)
    rng = random.Random(7); NSIM = 512; FULL = (1 << NSIM) - 1
    As = [rng.getrandbits(64) for _ in range(NSIM)]
    Bs = [rng.getrandbits(64) for _ in range(NSIM)]
    def bits_from(xs, w): return [sum((1 << t) for t, x in enumerate(xs) if (x >> b) & 1) for b in range(w)]
    pi = bits_from(As, 64) + bits_from(Bs, 64)
    vals = [0] * (M + 1)
    for i in range(I): vals[i + 1] = pi[i]
    for lhs, r0, r1 in ands:
        v0 = vals[r0 >> 1] ^ (FULL if r0 & 1 else 0)
        v1 = vals[r1 >> 1] ^ (FULL if r1 & 1 else 0)
        vals[lhs >> 1] = v0 & v1
    def lit_val(l): return vals[l >> 1] ^ (FULL if l & 1 else 0)

    exp_bits = bits_from([a * b for a, b in zip(As, Bs)], 128)
    for c in range(128):
        if lit_val(outs[c]) != exp_bits[c]:
            raise AssertionError(f"multiplier.aig PO[{c}] disagrees with A * B")

    sig = {0: 0, FULL: 1}
    for v in range(1, M + 1):
        val = vals[v]
        if val not in (0, FULL):
            sig.setdefault(val, 2 * v); sig.setdefault(val ^ FULL, 2 * v + 1)

    def write_aig_cone(path, cut_vars, out_lits):
        need = []; seen = set()
        def vis(v):
            if v == 0 or v in seen or v in cut_vars: return
            if v <= I: raise ValueError(f"Unmapped PI {v}")
            seen.add(v); r0, r1 = and_map[v]; vis(r0 >> 1); vis(r1 >> 1); need.append(v)
        for l in out_lits: vis(l >> 1)
        vname = {v: f"p{idx}" for v, idx in cut_vars.items()}
        lines = [".model s", ".inputs " + " ".join(f"p{i}" for i in range(len(cut_vars))), ".outputs " + " ".join(f"o{i}" for i in range(len(out_lits)))]
        for v in need:
            r0, r1 = and_map[v]
            n0 = vname.get(r0 >> 1, f"g{r0 >> 1}"); p0 = "0" if (r0 & 1) else "1"
            n1 = vname.get(r1 >> 1, f"g{r1 >> 1}"); p1 = "0" if (r1 & 1) else "1"
            lines.append(f".names {n0} {n1} g{v}\n{p0}{p1} 1")
        for i, l in enumerate(out_lits):
            if l == 0: lines.append(f".names o{i}")
            elif l == 1: lines.append(f".names o{i}\n1")
            else:
                nm = vname.get(l >> 1, f"g{l >> 1}"); p = "0" if (l & 1) else "1"
                lines.append(f".names {nm} o{i}\n{p} 1")
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")
        return len(need)

    def run_abc(f1, f2, label, timeout=180):
        t0 = time.time()
        try:
            p = subprocess.run([ABC, "-c", f"cec {f1} {f2}"], capture_output=True, text=True, timeout=timeout)
            dt = time.time() - t0; out = (p.stdout + p.stderr).strip()
            eq = (p.returncode == 0) and ("Networks are equivalent" in out)
        except subprocess.TimeoutExpired:
            dt = time.time() - t0; out = "TIMEOUT"; eq = False
        tail = " | ".join(out.splitlines()[-2:]) if out else ""
        print(f"[{label}] eq={eq} time={dt:.3f}s :: {tail}", flush=True)
        return {"piece": label, "eq": eq, "time_s": round(dt, 3), "abc_out": tail}

    pieces = []

    # --- Piece 1: mul.3B ---
    b3_lits = [sig[bv] for bv in bits_from([3 * b for b in Bs], 66)]
    b_cut = {65 + i: i for i in range(64)}
    n_3b = write_aig_cone(W / "mul_3b_ours.blif", b_cut, b3_lits)
    bb3b = BlifBuilder([f"p{i}" for i in range(64)])
    B_w = [f"p{i}" for i in range(64)]
    B3_ref = bb3b.add_ripple(B_w + [bb3b.const(0), bb3b.const(0)], [bb3b.const(0)] + B_w + [bb3b.const(0)], 66)
    for i in range(66): bb3b.buf(B3_ref[i], out=f"o{i}")
    bb3b.write(W / "mul_3b_ref.blif", [f"o{i}" for i in range(66)])
    pieces.append(run_abc(W / "mul_3b_ours.blif", W / "mul_3b_ref.blif", f"mul.3B({n_3b}A)"))

    # --- Piece 2: mul.booth8_rows ---
    b8_lits = {}
    for j in range(22):
        for k in range(66):
            v_1c = 0
            for t in range(NSIM):
                bm1 = (As[t] >> (3 * j - 1)) & 1 if j > 0 else 0
                b0 = (As[t] >> (3 * j)) & 1 if 3 * j < 64 else 0
                b1 = (As[t] >> (3 * j + 1)) & 1 if 3 * j + 1 < 64 else 0
                b2 = (As[t] >> (3 * j + 2)) & 1 if 3 * j + 2 < 64 else 0
                d = bm1 + b0 + 2 * b1 - 4 * b2
                bit = ((abs(d) * Bs[t]) >> k) & 1
                if bit ^ b2: v_1c |= (1 << t)
            if v_1c in sig: b8_lits[(j, k)] = sig[v_1c]

    row_cut = {i: i - 1 for i in range(1, 129)}
    idx = 128; b3_idx = {}
    for i in range(66):
        v = b3_lits[i] >> 1
        if v > 0 and v not in row_cut: row_cut[v] = idx; idx += 1
        b3_idx[i] = (row_cut[v], b3_lits[i] & 1) if v > 0 else None

    present_keys = sorted(b8_lits.keys())
    n_rows = write_aig_cone(W / "mul_b8_ours.blif", row_cut, [b8_lits[jk] for jk in present_keys])
    bb_r = BlifBuilder([f"p{i}" for i in range(len(row_cut))])
    c0_r = bb_r.const(0)
    A_r = [f"p{i}" for i in range(64)]; B_r = [f"p{64 + i}" for i in range(64)]
    B3_r = [c0_r if b3_idx[i] is None else (bb_r.inv(f"p{b3_idx[i][0]}") if b3_idx[i][1] else f"p{b3_idx[i][0]}") for i in range(66)]
    ref_rows = [booth8_row_ref(bb_r, A_r, B_r, B3_r, j, n=64) for j in range(22)]
    for idx_o, (j, k) in enumerate(present_keys): bb_r.buf(ref_rows[j][k], out=f"o{idx_o}")
    bb_r.write(W / "mul_b8_ref.blif", [f"o{i}" for i in range(len(present_keys))])
    pieces.append(run_abc(W / "mul_b8_ours.blif", W / "mul_b8_ref.blif", f"mul.booth8_rows({n_rows}A,{len(present_keys)}bits)"))

    # --- Unzip CSA tree + final CPA from PO[0..127] down to Booth-8 PPs ---
    def is_xor_node(v):
        if v <= I: return False
        r0, r1 = and_map[v]
        if (r0 & 1) and (r1 & 1):
            u, w = r0 >> 1, r1 >> 1
            if u > I and w > I:
                u0, u1 = and_map[u]; w0, w1 = and_map[w]
                if ((u0 ^ 1) == w0 and (u1 ^ 1) == w1) or ((u0 ^ 1) == w1 and (u1 ^ 1) == w0): return True
        return False

    sub5_cache = {}; cuts5_cache = {}
    def get_sub5(u):
        if u in sub5_cache: return sub5_cache[u]
        s = set()
        def g(x, d):
            if x == 0 or d < 0 or x in s: return
            s.add(x)
            if x > I and d > 0:
                r0, r1 = and_map[x]; g(r0 >> 1, d - 1); g(r1 >> 1, d - 1)
        g(u, 5); sub5_cache[u] = s; return s

    def get_cuts5(u):
        if u in cuts5_cache: return cuts5_cache[u]
        sub = get_sub5(u); cuts = {}
        for x in sorted(sub):
            if x <= I or ((and_map[x][0] >> 1) not in sub) or ((and_map[x][1] >> 1) not in sub):
                cuts[x] = {frozenset([x])}
            else:
                r0, r1 = and_map[x]; res = {frozenset([x])}
                for s0 in cuts[r0 >> 1]:
                    for s1 in cuts[r1 >> 1]:
                        un = s0 | s1
                        if len(un) <= 3: res.add(un)
                cuts[x] = res
        cuts5_cache[u] = cuts[u]; return cuts[u]

    def eval_dc_cell(ins, sl, cl, is_fa):
        st = [l >> 1 for l in ins]
        if len(set(st)) != len(st): return None
        st_set = set(st); seen = set()
        def chk(v):
            if v == 0 or v in st_set or v in seen: return True
            if v <= I: return False
            seen.add(v)
            if len(seen) > 40: return False
            r0, r1 = and_map[v]; return chk(r0 >> 1) and chk(r1 >> 1)
        if not chk(sl >> 1) or not chk(cl >> 1): return None
        k = len(st); full_k = (1 << (1 << k)) - 1
        env = {v: sum((1 << r) for r in range(1 << k) if (r >> i) & 1) for i, v in enumerate(st)}
        def ev(v):
            if v in env: return env[v]
            if v == 0: return 0
            r0, r1 = and_map[v]
            env[v] = (ev(r0 >> 1) ^ (full_k if r0 & 1 else 0)) & (ev(r1 >> 1) ^ (full_k if r1 & 1 else 0))
            return env[v]
        ivs = [env[l >> 1] ^ (full_k if l & 1 else 0) for l in ins]
        gs = ev(sl >> 1) ^ (full_k if sl & 1 else 0)
        gc = ev(cl >> 1) ^ (full_k if cl & 1 else 0)
        if is_fa:
            a, b, c = ivs; es = a ^ b ^ c; ec = (a & b) | (a & c) | (b & c)
        else:
            a, b = ivs; es = a ^ b; ec = a & b
        diff = (gs ^ es) | (gc ^ ec)
        if diff == 0: return []
        bad_terms = []
        for r in range(1 << k):
            if (diff >> r) & 1:
                mt = FULL; lits_mt = []
                for i, v in enumerate(st):
                    if (r >> i) & 1: mt &= vals[v]; lits_mt.append(2 * v)
                    else: mt &= (vals[v] ^ FULL); lits_mt.append(2 * v + 1)
                if mt != 0: return None
                bad_terms.append(tuple(sorted(lits_mt)))
        return bad_terms

    def find_fa_ha_for_pair(vs, vc, want_s_pol, want_c_pol, allow_dc=False):
        if get_sub5(vs).isdisjoint(get_sub5(vc)): return None
        common = get_cuts5(vs) & get_cuts5(vc)
        if not common: return None
        sl = 2 * vs + want_s_pol; cl = 2 * vc + want_c_pol
        sv = lit_val(sl); cv = lit_val(cl)
        best_dc = None
        for cut in sorted(common, key=lambda c: (-len(c), sum(c))):
            if len(cut) == 3:
                a, b, d = sorted(cut)
                va, vb, vd = vals[a], vals[b], vals[d]
                if (va ^ vb ^ vd) not in (sv, sv ^ FULL): continue
                for pa in (0, 1):
                    xa = va ^ (FULL if pa else 0)
                    for pb in (0, 1):
                        xb = vb ^ (FULL if pb else 0)
                        for pd in (0, 1):
                            xd = vd ^ (FULL if pd else 0)
                            if (xa ^ xb ^ xd) == sv and ((xa & xb) | (xa & xd) | (xb & xd)) == cv:
                                ins = [2 * a + pa, 2 * b + pb, 2 * d + pd]
                                bt = eval_dc_cell(ins, sl, cl, True)
                                if bt is not None:
                                    if len(bt) == 0: return ("FA", sl, cl, ins, [])
                                    if allow_dc and best_dc is None: best_dc = ("DC_FA", sl, cl, ins, bt)
            elif len(cut) == 2:
                a, b = sorted(cut)
                va, vb = vals[a], vals[b]
                if (va ^ vb) not in (sv, sv ^ FULL): continue
                for pa in (0, 1):
                    xa = va ^ (FULL if pa else 0)
                    for pb in (0, 1):
                        xb = vb ^ (FULL if pb else 0)
                        if (xa ^ xb) == sv and (xa & xb) == cv:
                            ins = [2 * a + pa, 2 * b + pb]
                            bt = eval_dc_cell(ins, sl, cl, False)
                            if bt is not None:
                                if len(bt) == 0: return ("HA", sl, cl, ins, [])
                                if allow_dc and best_dc is None: best_dc = ("DC_HA", sl, cl, ins, bt)
        return best_dc

    MOD128 = 1 << 128
    def norm128(x):
        x = ((x + (MOD128 >> 1)) % MOD128) - (MOD128 >> 1)
        return (MOD128 >> 1) if abs(x) == (MOD128 >> 1) else x

    coeff = defaultdict(int); const_term = 0
    def add_lit(l, w, c_dict=None, ct_box=None):
        nonlocal const_term
        d = coeff if c_dict is None else c_dict
        w = norm128(w)
        if l == 0 or w == 0: return
        if l == 1:
            if ct_box is None: const_term = (const_term + w) % MOD128
            else: ct_box[0] = (ct_box[0] + w) % MOD128
            return
        v = l >> 1
        if l & 1:
            if ct_box is None: const_term = (const_term + w) % MOD128
            else: ct_box[0] = (ct_box[0] + w) % MOD128
            d[v] -= w
        else:
            d[v] += w
        d[v] = norm128(d[v])
        if d[v] == 0: del d[v]

    stop_vars = set(range(1, I + 1)) | {l >> 1 for l in b8_lits.values()}
    for c in range(128): add_lit(outs[c], 1 << c)

    used_v = set(); cells = []; dc_obligations = set()
    tried_exact = set(); tried_dc = set()

    for _pass in range(15000):
        prog = 0
        by_pair = defaultdict(list)
        for v in list(coeff.keys()):
            if v in stop_vars or v <= I: continue
            r0, r1 = and_map[v]
            by_pair[(min(r0 >> 1, r1 >> 1), max(r0 >> 1, r1 >> 1))].append(v)
        for vlist in by_pair.values():
            if len(vlist) < 2: continue
            for i in range(len(vlist)):
                u = vlist[i]
                if u not in coeff: continue
                u0, u1 = and_map[u]
                if (u0 >> 1) > (u1 >> 1): u0, u1 = u1, u0
                for j in range(i + 1, len(vlist)):
                    v = vlist[j]
                    if v not in coeff or u not in coeff: continue
                    v0, v1 = and_map[v]
                    if (v0 >> 1) > (v1 >> 1): v0, v1 = v1, v0
                    wu, wv = coeff[u], coeff[v]
                    if wu * wv > 0:
                        w = wu if abs(wu) <= abs(wv) else wv
                        if u0 == v0 and u1 == (v1 ^ 1):
                            add_lit(2 * u, -w); add_lit(2 * v, -w); add_lit(u0, w)
                            cells.append(("SHANNON", 2 * u, 2 * v, [u0, u1], [], w)); prog += 1; break
                        if u1 == v1 and u0 == (v0 ^ 1):
                            add_lit(2 * u, -w); add_lit(2 * v, -w); add_lit(u1, w)
                            cells.append(("SHANNON", 2 * u, 2 * v, [u1, u0], [], w)); prog += 1; break
                    elif wu * wv < 0 and u0 == (v0 ^ 1) and u1 == (v1 ^ 1):
                        mag = min(abs(wu), abs(wv))
                        w = mag if wu > 0 else -mag
                        add_lit(2 * u, -w); add_lit(2 * v, w)
                        add_lit(u0, w); add_lit(u1, w); const_term = (const_term - w) % MOD128
                        cells.append(("AND_NOR", 2 * u, 2 * v, [u0, u1], [], w)); prog += 1; break
        if prog > 0: continue

        by_w = defaultdict(list)
        for u, wu in coeff.items(): by_w[abs(wu)].append((u, wu))

        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v in stop_vars: continue
            wv = coeff[v]
            for uc, wuc in by_w.get(2 * abs(wv), []):
                if uc not in coeff or uc == v: continue
                key = (v, uc, wv > 0, wuc > 0)
                if key in tried_exact: continue
                tried_exact.add(key)
                res = find_fa_ha_for_pair(v, uc, 0 if wv > 0 else 1, 0 if wuc > 0 else 1, allow_dc=False)
                if res:
                    kind, sl, cl, ins, bt = res; w = abs(wv)
                    add_lit(sl, -w); add_lit(cl, -2 * w)
                    for il in ins: add_lit(il, w)
                    cells.append((kind, sl, cl, ins, bt, w)); used_v.add(v); prog += 1; break
        if prog > 0: continue

        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v in stop_vars: continue
            wv = coeff[v]
            for uc, wuc in by_w.get(2 * abs(wv), []):
                if uc not in coeff or uc == v: continue
                key = (v, uc, wv > 0, wuc > 0)
                if key in tried_dc: continue
                tried_dc.add(key)
                res = find_fa_ha_for_pair(v, uc, 0 if wv > 0 else 1, 0 if wuc > 0 else 1, allow_dc=True)
                if res:
                    kind, sl, cl, ins, bt = res; w = abs(wv)
                    add_lit(sl, -w); add_lit(cl, -2 * w)
                    for il in ins: add_lit(il, w)
                    cells.append((kind, sl, cl, ins, bt, w)); used_v.add(v)
                    for term in bt: dc_obligations.add(term)
                    prog += 1; break
        if prog > 0: continue

        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v in stop_vars or abs(coeff[v]) != (1 << 127): continue
            vv = vals[v]; done127 = False
            for cut in sorted(get_cuts5(v), key=lambda c: (-len(c), sum(c))):
                if len(cut) not in (2, 3): continue
                cl_list = sorted(cut); xv = 0
                for x in cl_list: xv ^= vals[x]
                if xv not in (vv, vv ^ FULL): continue
                ins = [2 * x for x in cl_list]; sl = 2 * v if xv == vv else 2 * v + 1
                st_set = set(cl_list); seen = set()
                def chk127(u):
                    if u == 0 or u in st_set or u in seen: return True
                    if u <= I: return False
                    seen.add(u)
                    if len(seen) > 40: return False
                    r0, r1 = and_map[u]; return chk127(r0 >> 1) and chk127(r1 >> 1)
                if not chk127(v): continue
                k = len(cl_list); full_k = (1 << (1 << k)) - 1
                env = {x: sum((1 << r) for r in range(1 << k) if (r >> i) & 1) for i, x in enumerate(cl_list)}
                def ev127(u):
                    if u in env: return env[u]
                    r0, r1 = and_map[u]
                    env[u] = (ev127(r0 >> 1) ^ (full_k if r0 & 1 else 0)) & (ev127(r1 >> 1) ^ (full_k if r1 & 1 else 0))
                    return env[u]
                gs = ev127(v) ^ (full_k if (sl & 1) else 0)
                es = 0
                for x in cl_list: es ^= env[x]
                diff = gs ^ es; bt = []; ok127 = True
                for r in range(1 << k):
                    if (diff >> r) & 1:
                        mt = FULL; lits_mt = []
                        for i, x in enumerate(cl_list):
                            if (r >> i) & 1: mt &= vals[x]; lits_mt.append(2 * x)
                            else: mt &= (vals[x] ^ FULL); lits_mt.append(2 * x + 1)
                        if mt != 0: ok127 = False; break
                        bt.append(tuple(sorted(lits_mt)))
                if not ok127: continue
                add_lit(sl, -(1 << 127))
                for il in ins: add_lit(il, 1 << 127)
                cells.append((f"XOR{k}_127", sl, 0, ins, bt, 1 << 127)); used_v.add(v)
                for term in bt: dc_obligations.add(term)
                prog += 1; done127 = True; break
            if done127: break
        if prog > 0: continue

        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v in stop_vars or is_xor_node(v): continue
            r0, r1 = and_map[v]
            if (lit_val(r0 ^ 1) & lit_val(r1 ^ 1)) == 0:
                l0, l1 = r0 ^ 1, r1 ^ 1; w = coeff[v]
                add_lit(2 * v, -w); const_term = (const_term + w) % MOD128
                add_lit(l0, -w); add_lit(l1, -w)
                bt = [tuple(sorted((l0, l1)))]
                cells.append(("MUTEX_OR", 2 * v + 1, 0, [l0, l1], bt, w))
                dc_obligations.add(bt[0]); used_v.add(v); prog += 1; break
        if prog == 0: break

    # --- Piece 3: mul.dc_zero ---
    dc_list = sorted(dc_obligations)
    dc_set = set(dc_list)
    for kind, sl, cl, ins, bt, w in cells:
        for term in bt:
            assert term in dc_set, f"Unproved DC term {term} in {kind}"
    need_dc = []; seen_dc = set()
    def vis_dc(v):
        if v == 0 or v in seen_dc or v <= I: return
        seen_dc.add(v); r0, r1 = and_map[v]; vis_dc(r0 >> 1); vis_dc(r1 >> 1); need_dc.append(v)
    for term in dc_list:
        for l in term: vis_dc(l >> 1)
    lines_o = [".model dc_o", ".inputs " + " ".join(f"p{i}" for i in range(1, I + 1)), ".outputs " + " ".join(f"d{i}" for i in range(len(dc_list)))]
    for v in need_dc:
        r0, r1 = and_map[v]
        n0 = f"p{r0>>1}" if (r0>>1) <= I else f"g{r0>>1}"; p0 = "0" if (r0&1) else "1"
        n1 = f"p{r1>>1}" if (r1>>1) <= I else f"g{r1>>1}"; p1 = "0" if (r1&1) else "1"
        lines_o.append(f".names {n0} {n1} g{v}\n{p0}{p1} 1")
    for i_dc, term in enumerate(dc_list):
        vs = [f"p{l>>1}" if (l>>1) <= I else f"g{l>>1}" for l in term]
        pat = "".join("0" if (l & 1) else "1" for l in term)
        lines_o.append(f".names {' '.join(vs)} d{i_dc}\n{pat} 1")
    lines_o.append(".end")
    (W / "mul_dc_ours.blif").write_text("\n".join(lines_o) + "\n")
    lines_z = [".model dc_z", ".inputs " + " ".join(f"p{i}" for i in range(1, I + 1)), ".outputs " + " ".join(f"d{i}" for i in range(len(dc_list)))]
    for i_dc in range(len(dc_list)): lines_z.append(f".names d{i_dc}")
    lines_z.append(".end")
    (W / "mul_dc_zero.blif").write_text("\n".join(lines_z) + "\n")
    pieces.append(run_abc(W / "mul_dc_ours.blif", W / "mul_dc_zero.blif", f"mul.dc_zero({len(dc_list)}terms,{len(need_dc)}A)"))

    # --- Piece 4: mul.cells ---
    all_in_vars = {l >> 1 for _, _, _, ins, _, _ in cells for l in ins if (l >> 1) > 0}
    cut_vars = {v: i for i, v in enumerate(sorted(all_in_vars))}
    vname = {v: f"p{i}" for v, i in cut_vars.items()}
    bb_o = BlifBuilder([f"p{i}" for i in range(len(cut_vars))])
    bb_r2 = BlifBuilder([f"p{i}" for i in range(len(cut_vars))])
    cell_outs = []

    def emit_dc_mask(bb, bt):
        acc = None
        for term in bt:
            mt = None
            for l in term:
                w = bb.inv(vname[l >> 1]) if (l & 1) else vname[l >> 1]
                mt = w if mt is None else bb.and2(mt, w)
            acc = mt if acc is None else bb.or2(acc, mt)
        return acc

    def expand_local(bb, lit, stop_set, lmap):
        v = lit >> 1
        if v == 0: return bb.const(1 if (lit & 1) else 0)
        if v in stop_set: w = vname[v]
        elif v in lmap: w = lmap[v]
        else:
            r0, r1 = and_map[v]
            w = bb.and2(expand_local(bb, r0, stop_set, lmap), expand_local(bb, r1, stop_set, lmap))
            lmap[v] = w
        return bb.inv(w) if (lit & 1) else w

    for cid, (kind, sl, cl, ins, bt, w_cell) in enumerate(cells):
        stop_set = {l >> 1 for l in ins if (l >> 1) > 0}; lmap = {}
        rsigs = [bb_r2.inv(vname[l >> 1]) if (l & 1) else vname[l >> 1] for l in ins]
        if kind in ("FA", "DC_FA", "HA", "DC_HA"):
            os_w = expand_local(bb_o, sl, stop_set, lmap); oc_w = expand_local(bb_o, cl, stop_set, lmap)
            rs, rc = bb_r2.fa(*rsigs) if kind in ("FA", "DC_FA") else bb_r2.ha(*rsigs)
            if bt:
                dm_o = emit_dc_mask(bb_o, bt); dm_r = emit_dc_mask(bb_r2, bt)
                os_w = bb_o.or2(os_w, dm_o); oc_w = bb_o.or2(oc_w, dm_o)
                rs = bb_r2.or2(rs, dm_r); rc = bb_r2.or2(rc, dm_r)
            nm_s, nm_c = f"cs_{cid}", f"cc_{cid}"
            bb_o.buf(os_w, out=nm_s); bb_r2.buf(rs, out=nm_s)
            bb_o.buf(oc_w, out=nm_c); bb_r2.buf(rc, out=nm_c); cell_outs.extend([nm_s, nm_c])
        elif kind in ("XOR2_127", "XOR3_127"):
            os_w = expand_local(bb_o, sl, stop_set, lmap)
            rs = rsigs[0]
            for x in rsigs[1:]: rs = bb_r2.xor2(rs, x)
            if bt:
                dm_o = emit_dc_mask(bb_o, bt); dm_r = emit_dc_mask(bb_r2, bt)
                os_w = bb_o.or2(os_w, dm_o); rs = bb_r2.or2(rs, dm_r)
            nm_s = f"cx_{cid}"; bb_o.buf(os_w, out=nm_s); bb_r2.buf(rs, out=nm_s); cell_outs.append(nm_s)
        elif kind == "MUTEX_OR":
            os_w = expand_local(bb_o, sl, stop_set, lmap); rs = bb_r2.or2(rsigs[0], rsigs[1])
            nm_s = f"cm_{cid}"; bb_o.buf(os_w, out=nm_s); bb_r2.buf(rs, out=nm_s); cell_outs.append(nm_s)
        elif kind == "SHANNON":
            ou_w = expand_local(bb_o, sl, stop_set, lmap); ov_w = expand_local(bb_o, cl, stop_set, lmap)
            ru = bb_r2.and2(rsigs[0], rsigs[1]); rv = bb_r2.and2(rsigs[0], bb_r2.inv(rsigs[1]))
            nmu, nmv = f"csu_{cid}", f"csv_{cid}"
            bb_o.buf(ou_w, out=nmu); bb_r2.buf(ru, out=nmu); bb_o.buf(ov_w, out=nmv); bb_r2.buf(rv, out=nmv); cell_outs.extend([nmu, nmv])
        elif kind == "AND_NOR":
            ou_w = expand_local(bb_o, sl, stop_set, lmap); ov_w = expand_local(bb_o, cl, stop_set, lmap)
            ru = bb_r2.and2(rsigs[0], rsigs[1]); rv = bb_r2.and2(bb_r2.inv(rsigs[0]), bb_r2.inv(rsigs[1]))
            nmu, nmv = f"cau_{cid}", f"cav_{cid}"
            bb_o.buf(ou_w, out=nmu); bb_r2.buf(ru, out=nmu); bb_o.buf(ov_w, out=nmv); bb_r2.buf(rv, out=nmv); cell_outs.extend([nmu, nmv])
        else:
            raise ValueError(f"Unknown cell kind {kind}")

    bb_o.write(W / "mul_cells_ours.blif", cell_outs)
    bb_r2.write(W / "mul_cells_ref.blif", cell_outs)
    pieces.append(run_abc(W / "mul_cells_ours.blif", W / "mul_cells_ref.blif", f"mul.cells({len(cells)}cells)"))

    # Independent algebraic replay of PO[0..127] through the exact verified cell list!
    rep_coeff = defaultdict(int); rep_ct = [0]
    for c in range(128): add_lit(outs[c], 1 << c, rep_coeff, rep_ct)
    for kind, sl, cl, ins, bt, w_cell in cells:
        if kind in ("FA", "DC_FA", "HA", "DC_HA"):
            add_lit(sl, -w_cell, rep_coeff, rep_ct); add_lit(cl, -2 * w_cell, rep_coeff, rep_ct)
            for il in ins: add_lit(il, w_cell, rep_coeff, rep_ct)
        elif kind in ("XOR2_127", "XOR3_127"):
            assert abs(w_cell) == (1 << 127)
            add_lit(sl, -(1 << 127), rep_coeff, rep_ct)
            for il in ins: add_lit(il, 1 << 127, rep_coeff, rep_ct)
        elif kind == "MUTEX_OR":
            # sl == 2*v+1 == in0 + in1  =>  -w*(sl - in0 - in1) == 0 => w*(1 - v) == w*(in0 + in1) => -w*v + w - w*in0 - w*in1 == 0
            add_lit(sl, w_cell, rep_coeff, rep_ct)
            for il in ins: add_lit(il, -w_cell, rep_coeff, rep_ct)
        elif kind == "SHANNON":
            add_lit(sl, -w_cell, rep_coeff, rep_ct); add_lit(cl, -w_cell, rep_coeff, rep_ct)
            add_lit(ins[0], w_cell, rep_coeff, rep_ct)
        elif kind == "AND_NOR":
            add_lit(sl, -w_cell, rep_coeff, rep_ct); add_lit(cl, w_cell, rep_coeff, rep_ct)
            add_lit(ins[0], w_cell, rep_coeff, rep_ct); add_lit(ins[1], w_cell, rep_coeff, rep_ct)
            rep_ct[0] = (rep_ct[0] - w_cell) % MOD128
    assert rep_coeff == coeff and rep_ct[0] == const_term, "Independent cell algebraic replay mismatch!"

    # --- Piece 5: mul.resid (residual zero-carry windows against exact Booth-8 RHS mod 2^128) ---
    rhs_lits = []; const_off = 0
    for j in range(22):
        neg_v = (3 * j + 2) + 1 if (3 * j + 2) < 64 else 0
        if neg_v > 0 and 3 * j < 128: rhs_lits.append((3 * j, 2 * neg_v, None))
        if neg_v > 0 and 3 * j + 66 < 128:
            rhs_lits.append((3 * j + 66, 2 * neg_v + 1, None))
            const_off -= (1 << (3 * j + 66))
        for k in range(66):
            col = 3 * j + k
            if col >= 128: continue
            if (j, k) in b8_lits: rhs_lits.append((col, b8_lits[(j, k)], None))
            else: rhs_lits.append((col, None, (j, k)))
    rem_rhs = []
    for col, l, fb in rhs_lits:
        if l is not None: add_lit(l, -(1 << col))
        else: rem_rhs.append((col, fb))
    const_term = (const_term - const_off) % MOD128

    lhs_by_c = defaultdict(list); rhs_by_c = defaultdict(list)
    for v, w in coeff.items():
        aw = abs(w); sgn = 1 if w > 0 else -1
        for b in range(aw.bit_length()):
            if (aw >> b) & 1: lhs_by_c[b].append((v, sgn))
    for col, fb in rem_rhs: rhs_by_c[col].append(fb)

    def fb_val(j, k):
        vec = 0
        for t in range(NSIM):
            bm1 = (As[t] >> (3 * j - 1)) & 1 if j > 0 else 0
            b0 = (As[t] >> (3 * j)) & 1 if 3 * j < 64 else 0
            b1 = (As[t] >> (3 * j + 1)) & 1 if 3 * j + 1 < 64 else 0
            b2 = (As[t] >> (3 * j + 2)) & 1 if 3 * j + 2 < 64 else 0
            d = bm1 + b0 + 2 * b1 - 4 * b2
            bit = ((abs(d) * Bs[t]) >> k) & 1
            if bit ^ b2: vec |= (1 << t)
        return vec

    pref = [0] * NSIM; windows = []; prev_c = -1; prev_K = 0
    for c in range(128):
        for v, sgn in lhs_by_c[c]:
            vv = vals[v]
            for t in range(NSIM):
                if (vv >> t) & 1: pref[t] += sgn * (1 << c)
        for fb in rhs_by_c[c]:
            vv = fb_val(*fb)
            for t in range(NSIM):
                if (vv >> t) & 1: pref[t] -= (1 << c)
        if c == 127:
            vals_mod = {p % MOD128 for p in pref}
            assert len(vals_mod) == 1, f"Top window not constant mod 2^128 ({len(vals_mod)} distinct values)"
            K_cur = pref[0] % MOD128
            dK = (K_cur - prev_K) % MOD128
            if any(lhs_by_c[k] or rhs_by_c[k] for k in range(prev_c + 1, c + 1)) or dK != 0:
                windows.append((prev_c + 1, c, dK, True))
            prev_c = c; prev_K = K_cur
        elif len(set(pref)) == 1:
            K_cur = pref[0]
            if any(lhs_by_c[k] or rhs_by_c[k] for k in range(prev_c + 1, c + 1)):
                windows.append((prev_c + 1, c, K_cur - prev_K, False))
            prev_c = c; prev_K = K_cur

    # Explicit window partition & telescoping check!
    covered_cols = set()
    for lo, hi, _, _ in windows:
        assert 0 <= lo <= hi <= 127
        for k in range(lo, hi + 1):
            assert k not in covered_cols, f"Overlapping window column {k}"
            covered_cols.add(k)
    for k in range(128):
        if lhs_by_c[k] or rhs_by_c[k]:
            assert k in covered_cols, f"Uncovered residual column {k}"
    assert prev_c == 127 and (prev_K + const_term) % MOD128 == 0
    assert (sum(dK for _, _, dK, _ in windows) + const_term) % MOD128 == 0

    bb_l = BlifBuilder([f"p{i}" for i in range(len(row_cut))])
    bb_rr = BlifBuilder([f"p{i}" for i in range(len(row_cut))])
    aig_wire = {v: f"p{idx_v}" for v, idx_v in row_cut.items()}
    def emit_aig_var(v):
        if v in aig_wire: return aig_wire[v]
        r0, r1 = and_map[v]
        w0 = emit_aig_var(r0 >> 1); w1 = emit_aig_var(r1 >> 1)
        if r0 & 1: w0 = bb_l.inv(w0)
        if r1 & 1: w1 = bb_l.inv(w1)
        w = bb_l.and2(w0, w1); aig_wire[v] = w; return w

    c0_rr = bb_rr.const(0)
    A_rr = [f"p{i}" for i in range(64)]; B_rr = [f"p{64 + i}" for i in range(64)]
    B3_rr = [c0_rr if b3_idx[i] is None else (bb_rr.inv(f"p{b3_idx[i][0]}") if b3_idx[i][1] else f"p{b3_idx[i][0]}") for i in range(66)]
    ref_rows_res = {}
    win_outs = []
    for wi, (lo, hi, dK, is_mod) in enumerate(windows):
        if is_mod:
            w_bits = 128 - lo; mod_w = 1 << w_bits
            assert dK % (1 << lo) == 0
            delta = (dK >> lo) % mod_w; lhs_c = (-delta) % mod_w
            l_cols = defaultdict(list); r_cols = defaultdict(list)
            for k in range(lo, hi + 1):
                sh = k - lo
                for v, sgn in lhs_by_c[k]:
                    w = emit_aig_var(v)
                    if sgn > 0: l_cols[sh].append(w)
                    else: l_cols[sh].append(bb_l.inv(w)); lhs_c = (lhs_c - (1 << sh)) % mod_w
                for j_fb, k_fb in rhs_by_c[k]:
                    if j_fb not in ref_rows_res: ref_rows_res[j_fb] = booth8_row_ref(bb_rr, A_rr, B_rr, B3_rr, j_fb, n=64)
                    r_cols[sh].append(ref_rows_res[j_fb][k_fb])
            for b in range(w_bits):
                if (lhs_c >> b) & 1: l_cols[b].append(bb_l.const(1))
        else:
            assert dK % (1 << lo) == 0
            delta = dK >> lo; lhs_c = -delta
            l_cols = defaultdict(list); r_cols = defaultdict(list)
            for k in range(lo, hi + 1):
                sh = k - lo
                for v, sgn in lhs_by_c[k]:
                    w = emit_aig_var(v)
                    if sgn > 0: l_cols[sh].append(w)
                    else: l_cols[sh].append(bb_l.inv(w)); lhs_c -= (1 << sh)
                for j_fb, k_fb in rhs_by_c[k]:
                    if j_fb not in ref_rows_res: ref_rows_res[j_fb] = booth8_row_ref(bb_rr, A_rr, B_rr, B3_rr, j_fb, n=64)
                    r_cols[sh].append(ref_rows_res[j_fb][k_fb])
            if lhs_c > 0:
                for b in range(lhs_c.bit_length()):
                    if (lhs_c >> b) & 1: l_cols[b].append(bb_l.const(1))
            elif lhs_c < 0:
                rc = -lhs_c
                for b in range(rc.bit_length()):
                    if (rc >> b) & 1: r_cols[b].append(bb_rr.const(1))
            max_l = sum(len(ws) << sh for sh, ws in l_cols.items())
            max_r = sum(len(ws) << sh for sh, ws in r_cols.items())
            w_bits = max(max_l, max_r).bit_length() + 1
        ls = bb_l.add_cols([l_cols[b] for b in range(w_bits)], w_bits)
        rs = bb_rr.add_cols([r_cols[b] for b in range(w_bits)], w_bits)
        for b in range(w_bits):
            onm = f"w{wi}_{b}"; bb_l.buf(ls[b], out=onm); bb_rr.buf(rs[b], out=onm); win_outs.append(onm)

    n_res_ands = len(aig_wire) - len(row_cut)
    bb_l.write(W / "mul_resid_ours.blif", win_outs)
    bb_rr.write(W / "mul_resid_ref.blif", win_outs)
    pieces.append(run_abc(W / "mul_resid_ours.blif", W / "mul_resid_ref.blif", f"mul.resid({len(windows)}win,{len(coeff)}v,{n_res_ands}A)"))

    all_ok = all(r["eq"] for r in pieces) and len(pieces) == 5
    tot_t = round(sum(r["time_s"] for r in pieces), 3)
    print(f"=== CUT-MAP WIRING & ALGEBRAIC REPLAY: {len(cells)} cells, {len(dc_list)} DCs, {len(windows)} windows verified ===", flush=True)
    (OUT / "orig_bridge_summary.json").write_text(json.dumps({
        "multiplier_aig_sha256": aig_sha,
        "total_aig_ands": A,
        "all_ok": all_ok,
        "total_abc_s": tot_t,
        "cells": len(cells),
        "dc_obligations": len(dc_list),
        "resid_windows": len(windows),
        "pieces": pieces,
    }, indent=2))
    assert all_ok, f"multiplier.aig bridge FAILED: {sum(1 for r in pieces if r['eq'])}/{len(pieces)} closed"
    print(f"=== FULL multiplier.aig BRIDGE PASSED: {len(pieces)}/{len(pieces)} stock-ABC cec pieces, total_abc={tot_t}s ===", flush=True)


if __name__ == "__main__":
    main()
