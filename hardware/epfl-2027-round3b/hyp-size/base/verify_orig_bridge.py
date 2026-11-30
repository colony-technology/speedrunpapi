#!/usr/bin/env python3
"""100% stock-ABC cec verification of lsils/benchmarks@master arithmetic/hyp.aig!
Pieces:
  1. hyp_a2:
     - hyp_a2.cells   (~7,875 exact FA/HA cells: upper structural + Layer-1 PI-supp)
     - hyp_a2.top3    (5-input 20-AND cell for a2[253..255] cut at col-252 carry)
     - hyp_a2.resid   (residual ~336 lvl<=7 vars vs ~510 unused PPs, ~1,500 ANDs)
  2. hyp_b2:
     - hyp_b2.cells, hyp_b2.top3, hyp_b2.resid
  3. hyp_rad:  (a2 + b2) mod 2^256 (cut at a[0..2], b[0..2], a2[4..255], b2[4..255])
  4. hyp_sqrt: 128-step restoring sqrt (cut at a[0..2], b[0..2], rad[4..255])
"""
import argparse, hashlib, json, os, random, shutil, subprocess, sys, tempfile, time
from collections import defaultdict
from itertools import combinations
from pathlib import Path

_ap = argparse.ArgumentParser(description="8-piece stock-ABC cec bridge for lsils/benchmarks@master arithmetic/hyp.aig")
_ap.add_argument("--aig", required=True, help="Path to original EPFL hyp.aig")
_ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
_ap.add_argument("--out", default=None, help="Optional directory to write hyp_orig_summary.json")
_args = _ap.parse_args()

_td = tempfile.TemporaryDirectory(prefix="epfl_hyp_orig_")
W = Path(_td.name)
OUT = Path(_args.out) if _args.out else W
OUT.mkdir(parents=True, exist_ok=True)
sys.setrecursionlimit(300000)

ABC = _args.abc
shutil.copy2(_args.aig, W / "hyp.aig")
hyp_sha = hashlib.sha256((W / "hyp.aig").read_bytes()).hexdigest()
print(f"hyp.aig sha256 = {hyp_sha}", flush=True)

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
    def mux(self, s, t, f, out=None): w = out or self.fresh("m"); self.gates.append((w, [s, t, f], ["11- 1", "0-1 1"])); return w
    def ha(self, a, b): return self.xor2(a, b), self.and2(a, b)
    def fa(self, a, b, c):
        s = self.fresh("fas"); co = self.fresh("fac")
        self.gates.append((s, [a, b, c], ["100 1", "010 1", "001 1", "111 1"]))
        self.gates.append((co, [a, b, c], ["11- 1", "1-1 1", "-11 1"]))
        return s, co
    def add_ripple(self, A, B, width):
        c0 = self.const(0); S = []; carry = None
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
        """Ripple-reduce a list of bit-columns modulo 2^width."""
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
    def sub_borrow(self, A, B, n):
        c0 = self.const(0); D = []; bw = c0
        for i in range(n):
            a = A[i] if i < len(A) else c0; b = B[i] if i < len(B) else c0
            if bw == c0:
                d = self.xor2(a, b)
                na = self.inv(a); bw = self.and2(na, b)
            else:
                d = self.fresh("sd"); nbw = self.fresh("sb")
                self.gates.append((d, [a, b, bw], ["100 1", "010 1", "001 1", "111 1"]))
                self.gates.append((nbw, [a, b, bw], ["01- 1", "0-1 1", "-11 1"]))
                bw = nbw
            D.append(d)
        return D, bw
    def write(self, path, outputs):
        lines = [".model m", ".inputs " + " ".join(self.inputs), ".outputs " + " ".join(outputs)]
        for o, vs, rows in self.gates:
            if not rows: lines.append(".names " + o)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")

araw = (W / "hyp.aig").read_bytes()
nl = araw.index(b"\n")
M, I, L, O, A = map(int, araw[:nl].decode().split()[1:6])
pos = nl + 1; outs = []
for _ in range(O):
    nl2 = araw.index(b"\n", pos); outs.append(int(araw[pos:nl2])); pos = nl2 + 1
ands = []
def get_u():
    global pos
    x = 0; sh = 0
    while True:
        b = araw[pos]; pos += 1; x |= (b & 0x7f) << sh
        if not (b & 0x80): return x
        sh += 7
for i in range(A):
    lhs = 2 * (I + 1 + i); d0 = get_u(); d1 = get_u(); r0 = lhs - d0; r1 = r0 - d1
    ands.append((lhs, r0, r1))
and_map = {lhs >> 1: (r0, r1) for lhs, r0, r1 in ands}

rng = random.Random(7); NSIM = 256; FULL = (1 << NSIM) - 1
As = [rng.getrandbits(128) for _ in range(NSIM)]
Bs = [rng.getrandbits(128) for _ in range(NSIM)]
def bits_from(xs, w): return [sum((1 << t) for t, x in enumerate(xs) if (x >> b) & 1) for b in range(w)]
pi = bits_from(As, 128) + bits_from(Bs, 128)
vals = [0] * (M + 1)
for i in range(I): vals[i + 1] = pi[i]
for lhs, r0, r1 in ands:
    v0 = vals[r0 >> 1] ^ (FULL if r0 & 1 else 0)
    v1 = vals[r1 >> 1] ^ (FULL if r1 & 1 else 0)
    vals[lhs >> 1] = v0 & v1
global_sig = {0: 0, FULL: 1}
for idx in range(1, M + 1):
    v = vals[idx]; global_sig.setdefault(v, 2 * idx); global_sig.setdefault(v ^ FULL, 2 * idx + 1)
def lit_val(l): return vals[l >> 1] ^ (FULL if l & 1 else 0)

results = []
def run_abc(f1, f2, label, timeout=180):
    t0 = time.time()
    try:
        p = subprocess.run([ABC, "-c", f"cec {f1} {f2}"], capture_output=True, text=True, timeout=timeout)
        dt = time.time() - t0
        out = (p.stdout + p.stderr).strip()
        eq = (p.returncode == 0) and ("Networks are equivalent" in out)
    except subprocess.TimeoutExpired:
        dt = time.time() - t0
        out = "TIMEOUT"
        eq = False
    tail = " | ".join(out.splitlines()[-2:]) if out else ""
    print(f"[{label}] eq={eq} time={dt:.3f}s :: {tail}", flush=True)
    results.append({"piece": label, "eq": eq, "time_s": round(dt, 3), "abc_out": tail})
    return eq, dt

def is_xor(v):
    if v <= I: return None
    r0, r1 = and_map[v]
    if (r0 & 1) and (r1 & 1):
        u, w = r0 >> 1, r1 >> 1
        if u > I and w > I:
            u0, u1 = and_map[u]; w0, w1 = and_map[w]
            if (u0 ^ 1) == w0 and (u1 ^ 1) == w1: return (u0, u1)
            if (u0 ^ 1) == w1 and (u1 ^ 1) == w0: return (u0, u1)
    return None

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

def verify_squarer_aig(label, Xs, pi_off):
    a2_lits = [global_sig[m] for m in bits_from([(x * x) & ((1 << 256) - 1) for x in Xs], 256)]
    cone_vars = set()
    def vc(v):
        if v == 0 or v in cone_vars: return
        cone_vars.add(v)
        if v > I: r0, r1 = and_map[v]; vc(r0 >> 1); vc(r1 >> 1)
    for l in a2_lits: vc(l >> 1)

    sig_list = {}
    for v in sorted(cone_vars):
        val = vals[v]
        if val not in (0, FULL):
            sig_list.setdefault(val, []).append(2 * v)
            sig_list.setdefault(val ^ FULL, []).append(2 * v + 1)
    xors = {v: is_xor(v) for v in cone_vars if is_xor(v) is not None}

    def is_local_fn(in_lits, out_lit, fn, max_nodes=24):
        stop = list(dict.fromkeys(l >> 1 for l in in_lits if (l >> 1) > 0))
        stop_set = set(stop); seen = set()
        def chk(v):
            if v == 0 or v in stop_set or v in seen: return True
            if v <= I: return False
            seen.add(v)
            if len(seen) > max_nodes: return False
            r0, r1 = and_map[v]
            return chk(r0 >> 1) and chk(r1 >> 1)
        if not chk(out_lit >> 1): return False
        k = len(stop); full_k = (1 << (1 << k)) - 1
        env = {v: sum((1 << r) for r in range(1 << k) if (r >> i) & 1) for i, v in enumerate(stop)}
        def ev(v):
            if v in env: return env[v]
            if v == 0: return 0
            r0, r1 = and_map[v]
            env[v] = (ev(r0 >> 1) ^ (full_k if r0 & 1 else 0)) & (ev(r1 >> 1) ^ (full_k if r1 & 1 else 0))
            return env[v]
        ivs = [env[l >> 1] ^ (full_k if l & 1 else 0) for l in in_lits]
        got = ev(out_lit >> 1) ^ (full_k if out_lit & 1 else 0)
        return got == fn(*ivs)

    supp_cache = {}
    def pi_supp(v):
        if v in supp_cache: return supp_cache[v]
        if v == 0: return frozenset()
        if v <= I: return frozenset([v])
        r0, r1 = and_map[v]
        res = pi_supp(r0 >> 1) | pi_supp(r1 >> 1)
        supp_cache[v] = res
        return res

    cands_by_v = defaultdict(list)
    for v in sorted(xors):
        c0, c1 = xors[v]
        for inner_l, z in ((c0, c1), (c1, c0)):
            iv = inner_l >> 1
            if iv not in xors: continue
            a, b = xors[iv]
            for pa in (0, 1):
                va = lit_val(a ^ pa)
                for pb in (0, 1):
                    vb = lit_val(b ^ pb)
                    for pz in (0, 1):
                        if pa == 1 and pb == 1 and pz == 1: continue
                        vz = lit_val(z ^ pz)
                        mv = (va & vb) | (va & vz) | (vb & vz)
                        if mv in sig_list:
                            for cl in sig_list[mv]:
                                if is_local_fn([a ^ pa, b ^ pb, z ^ pz], cl, lambda x, y, w: (x & y) | (x & w) | (y & w)):
                                    sl = 2 * v if lit_val(2 * v) == (va ^ vb ^ vz) else 2 * v + 1
                                    cands_by_v[v].append(("FA", sl, cl, [a ^ pa, b ^ pb, z ^ pz]))
        a, b = c0, c1
        for pa in (0, 1):
            va = lit_val(a ^ pa)
            for pb in (0, 1):
                vb = lit_val(b ^ pb)
                cv = va & vb
                if cv in sig_list:
                    for cl in sig_list[cv]:
                        if is_local_fn([a ^ pa, b ^ pb], cl, lambda x, y: x & y):
                            sl = 2 * v if lit_val(2 * v) == (va ^ vb) else 2 * v + 1
                            cands_by_v[v].append(("HA", sl, cl, [a ^ pa, b ^ pb]))

    v252 = a2_lits[252] >> 1
    c252 = next(cl for kind, sl, cl, ins in cands_by_v[v252] if sl == a2_lits[252])

    def find_local_fa_ha_for_pair(vs, vc, want_s_pol, want_c_pol):
        sub = set()
        def gather(u, d):
            if u == 0 or d < 0 or u in sub: return
            sub.add(u)
            if u > I and d > 0:
                r0, r1 = and_map[u]; gather(r0 >> 1, d - 1); gather(r1 >> 1, d - 1)
        gather(vs, 5); gather(vc, 5)
        cuts = {}
        for u in sorted(sub):
            if u <= I or ((and_map[u][0] >> 1) not in sub) or ((and_map[u][1] >> 1) not in sub):
                cuts[u] = {frozenset([u])}
            else:
                r0, r1 = and_map[u]
                res = {frozenset([u])}
                for s0 in cuts[r0 >> 1]:
                    for s1 in cuts[r1 >> 1]:
                        un = s0 | s1
                        if len(un) <= 3: res.add(un)
                cuts[u] = res
        sl = 2 * vs + want_s_pol; cl = 2 * vc + want_c_pol
        sv = lit_val(sl); cv = lit_val(cl)
        for cut in sorted(cuts[vs] & cuts[vc], key=len, reverse=True):
            if len(cut) == 3:
                a, b, d = sorted(cut)
                va, vb, vd = vals[a], vals[b], vals[d]
                for pa in (0, 1):
                    xa = va ^ (FULL if pa else 0)
                    for pb in (0, 1):
                        xb = vb ^ (FULL if pb else 0)
                        for pd in (0, 1):
                            xd = vd ^ (FULL if pd else 0)
                            if (xa ^ xb ^ xd) == sv and ((xa & xb) | (xa & xd) | (xb & xd)) == cv:
                                ins = [2 * a + pa, 2 * b + pb, 2 * d + pd]
                                if is_local_fn(ins, sl, lambda x, y, z: x ^ y ^ z, 32) and is_local_fn(ins, cl, lambda x, y, z: (x & y) | (x & z) | (y & z), 32):
                                    return ("FA", sl, cl, ins)
            elif len(cut) == 2:
                a, b = sorted(cut)
                va, vb = vals[a], vals[b]
                for pa in (0, 1):
                    xa = va ^ (FULL if pa else 0)
                    for pb in (0, 1):
                        xb = vb ^ (FULL if pb else 0)
                        if (xa ^ xb) == sv and (xa & xb) == cv:
                            ins = [2 * a + pa, 2 * b + pb]
                            if is_local_fn(ins, sl, lambda x, y: x ^ y, 24) and is_local_fn(ins, cl, lambda x, y: x & y, 24):
                                return ("HA", sl, cl, ins)
        return None

    coeff = defaultdict(int); const_term = 0
    def add_lit(l, w):
        nonlocal const_term
        if l == 0 or w == 0: return
        if l == 1: const_term += w; return
        v = l >> 1
        if l & 1: const_term += w; coeff[v] -= w
        else: coeff[v] += w
        if coeff[v] == 0: del coeff[v]

    for c in range(253): add_lit(a2_lits[c], 1 << c)
    add_lit(c252, 1 << 253)

    used_v = set(); upper_cells = []; tried_pairs = set()
    for _pass in range(400):
        prog = 0
        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v <= I or v not in cands_by_v: continue
            for kind, sl, cl, ins in cands_by_v[v]:
                sgn_s = -1 if (sl & 1) else 1
                sgn_c = -1 if (cl & 1) else 1
                w = coeff[v] * sgn_s
                want_c = 2 * w * sgn_c
                if coeff.get(cl >> 1, 0) == want_c:
                    add_lit(sl, -w); add_lit(cl, -2 * w)
                    for il in ins: add_lit(il, w)
                    upper_cells.append((kind, sl, cl, ins)); used_v.add(v); prog += 1; break
        if prog > 0: continue
        by_w = defaultdict(list)
        for u, wu in coeff.items(): by_w[abs(wu)].append((u, wu))
        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v <= I: continue
            wv = coeff[v]
            for uc, wuc in by_w.get(2 * abs(wv), []):
                if uc not in coeff or uc == v: continue
                key = (v, uc, wv > 0, wuc > 0)
                if key in tried_pairs: continue
                tried_pairs.add(key)
                res = find_local_fa_ha_for_pair(v, uc, 0 if wv > 0 else 1, 0 if wuc > 0 else 1)
                if res:
                    kind, sl, cl, ins = res; w = abs(wv)
                    add_lit(sl, -w); add_lit(cl, -2 * w)
                    for il in ins: add_lit(il, w)
                    upper_cells.append((kind, sl, cl, ins)); used_v.add(v); prog += 1; break
        if prog == 0: break

    def is_pp_or_pi(v):
        if v <= I: return True
        r0, r1 = and_map[v]
        return (r0 >> 1) <= I and (r1 >> 1) <= I

    def eval_lits_on_pis(lits, pis):
        k = len(pis); full_k = (1 << (1 << k)) - 1
        env = {v: sum((1 << r) for r in range(1 << k) if (r >> i) & 1) for i, v in enumerate(pis)}
        def ev(v):
            if v in env: return env[v]
            if v == 0: return 0
            r0, r1 = and_map[v]
            env[v] = (ev(r0 >> 1) ^ (full_k if r0 & 1 else 0)) & (ev(r1 >> 1) ^ (full_k if r1 & 1 else 0))
            return env[v]
        return [ev(l >> 1) ^ (full_k if l & 1 else 0) for l in lits], env, full_k

    used_pps = set()
    by_col_supp = defaultdict(list)
    for v in list(coeff.keys()):
        if not is_pp_or_pi(v):
            w = coeff[v]; c = abs(w).bit_length() - 1
            by_col_supp[(c, pi_supp(v))].append((v, w))

    l1_cells = []
    for (c, supp), vs_list in list(by_col_supp.items()):
        if len(supp) > 6: continue
        vc_list = by_col_supp.get((c + 1, supp), [])
        if not vc_list: continue
        pis = sorted(supp)
        pps = []
        for i_idx in range(len(pis)):
            vi = pis[i_idx]; bi = vi - 1 - pi_off
            if 2 * bi == c: pps.append((vi,))
            for j_idx in range(i_idx + 1, len(pis)):
                vj = pis[j_idx]; bj = vj - 1 - pi_off
                if bi + bj + 1 == c: pps.append((vi, vj))
        for vs, wvs in vs_list:
            if vs not in coeff: continue
            for vc, wvc in vc_list:
                if vc not in coeff: continue
                sl = 2 * vs + (0 if wvs > 0 else 1)
                cl = 2 * vc + (0 if wvc > 0 else 1)
                (gs, gc), env, full_k = eval_lits_on_pis([sl, cl], pis)
                found_sub = None
                for sz in (3, 2):
                    for sub in combinations(pps, sz):
                        in_vecs = [env[t[0]] if len(t) == 1 else (env[t[0]] & env[t[1]]) for t in sub]
                        if sz == 3:
                            a, b, d = in_vecs
                            ok = (gs == (a ^ b ^ d)) and (gc == ((a & b) | (a & d) | (b & d)))
                        else:
                            a, b = in_vecs
                            ok = (gs == (a ^ b)) and (gc == (a & b))
                        if ok: found_sub = sub; break
                    if found_sub: break
                if found_sub:
                    w = 1 << c
                    add_lit(sl, -w); add_lit(cl, -2 * w)
                    l1_cells.append((c, sl, cl, found_sub))
                    for t in found_sub: used_pps.add((c, t))
                    break

    pp_coeff = defaultdict(int)
    for i in range(128):
        pp_coeff[(2 * i, (pi_off + i + 1,))] += 1
        for j in range(i + 1, 128):
            if i + j + 1 < 256:
                pp_coeff[(i + j + 1, (pi_off + i + 1, pi_off + j + 1))] += 1
    for c, t in used_pps: pp_coeff[(c, t)] -= 1
    for v in list(coeff.keys()):
        w = coeff[v]
        if v <= I:
            c = abs(w).bit_length() - 1
            if w == (1 << c) and pp_coeff.get((c, (v,)), 0) == 1:
                del coeff[v]; pp_coeff[(c, (v,))] = 0
        else:
            r0, r1 = and_map[v]
            if (r0 >> 1) <= I and (r1 >> 1) <= I and (r0 & 1) == 0 and (r1 & 1) == 0:
                c = abs(w).bit_length() - 1
                t = tuple(sorted((r0 >> 1, r1 >> 1)))
                if w == (1 << c) and pp_coeff.get((c, t), 0) == 1:
                    del coeff[v]; pp_coeff[(c, t)] = 0

    # --- Piece A: Batch-verify ALL upper_cells + l1_cells in ONE stock ABC cec call! ---
    all_in_vars = {pi_off + i + 1 for i in range(128)}
    for kind, sl, cl, ins in upper_cells:
        for l in ins:
            if (l >> 1) > 0: all_in_vars.add(l >> 1)
    cut_vars = {v: idx for idx, v in enumerate(sorted(all_in_vars))}
    vname = {v: f"p{idx}" for v, idx in cut_vars.items()}

    ours_gates = []; ours_outs = []
    bb_ref = BlifBuilder([f"p{i}" for i in range(len(cut_vars))])
    ref_outs = []
    cell_gid = 0
    cid = 0
    for kind, sl, cl, ins in upper_cells:
        rsigs = [bb_ref.inv(vname[l >> 1]) if (l & 1) else vname[l >> 1] for l in ins]
        rs, rc = bb_ref.fa(*rsigs) if kind == "FA" else bb_ref.ha(*rsigs)
        os_nm = f"cs_{cid}"; oc_nm = f"cc_{cid}"; cid += 1
        bb_ref.buf(rs, out=os_nm); bb_ref.buf(rc, out=oc_nm); ref_outs.extend([os_nm, oc_nm])
        stop_set = {l >> 1 for l in ins if (l >> 1) > 0}
        local_map = {}
        def expand(v):
            if v in local_map: return local_map[v]
            if v in stop_set: return vname[v]
            r0, r1 = and_map[v]
            n0 = expand(r0 >> 1); p0 = "0" if (r0 & 1) else "1"
            n1 = expand(r1 >> 1); p1 = "0" if (r1 & 1) else "1"
            nonlocal cell_gid; cell_gid += 1
            gn = f"k_{cell_gid}"; ours_gates.append((gn, [n0, n1], [p0 + p1 + " 1"]))
            local_map[v] = gn; return gn
        for out_nm, l in ((os_nm, sl), (oc_nm, cl)):
            gn = vname[l >> 1] if (l >> 1) in stop_set else expand(l >> 1)
            ours_gates.append((out_nm, [gn], [("0" if (l & 1) else "1") + " 1"])); ours_outs.append(out_nm)

    for col, sl, cl, sub in l1_cells:
        rsigs = [vname[t[0]] if len(t) == 1 else bb_ref.and2(vname[t[0]], vname[t[1]]) for t in sub]
        rs, rc = bb_ref.fa(*rsigs) if len(sub) == 3 else bb_ref.ha(*rsigs)
        os_nm = f"cs_{cid}"; oc_nm = f"cc_{cid}"; cid += 1
        bb_ref.buf(rs, out=os_nm); bb_ref.buf(rc, out=oc_nm); ref_outs.extend([os_nm, oc_nm])
        stop_set = {v for t in sub for v in t}
        local_map = {}
        def expand2(v):
            if v in local_map: return local_map[v]
            if v in stop_set: return vname[v]
            r0, r1 = and_map[v]
            n0 = expand2(r0 >> 1); p0 = "0" if (r0 & 1) else "1"
            n1 = expand2(r1 >> 1); p1 = "0" if (r1 & 1) else "1"
            nonlocal cell_gid; cell_gid += 1
            gn = f"k_{cell_gid}"; ours_gates.append((gn, [n0, n1], [p0 + p1 + " 1"]))
            local_map[v] = gn; return gn
        for out_nm, l in ((os_nm, sl), (oc_nm, cl)):
            gn = vname[l >> 1] if (l >> 1) in stop_set else expand2(l >> 1)
            ours_gates.append((out_nm, [gn], [("0" if (l & 1) else "1") + " 1"])); ours_outs.append(out_nm)

    lines = [".model m", ".inputs " + " ".join(f"p{i}" for i in range(len(cut_vars))), ".outputs " + " ".join(ours_outs)]
    for o, vs, rows in ours_gates:
        lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
    lines.append(".end")
    (W / f"{label}_cells_ours.blif").write_text("\n".join(lines) + "\n")
    bb_ref.write(W / f"{label}_cells_ref.blif", ref_outs)
    eq1, t1 = run_abc(W / f"{label}_cells_ours.blif", W / f"{label}_cells_ref.blif", f"{label}.cells({cid} cells)")

    # --- Piece B: Top 3 bits a2[253..255] cut at c252 ---
    # Exact identity: a2[253] + 2*a2[254] + 4*a2[255] = c252 + (a125&a127) + 2*a127 + 2*(a126&a127) + maj(a126, a125&a126, a124&a127)
    p124, p125, p126, p127 = pi_off + 125, pi_off + 126, pi_off + 127, pi_off + 128
    top_cut = {p124: 0, p125: 1, p126: 2, p127: 3, c252 >> 1: 4}
    n_top = write_aig_cone(W / f"{label}_top3_ours.blif", top_cut, [a2_lits[253], a2_lits[254], a2_lits[255]])
    bb_top = BlifBuilder(["p0", "p1", "p2", "p3", "p4"])
    a124, a125, a126, a127, pc = "p0", "p1", "p2", "p3", (bb_top.inv("p4") if (c252 & 1) else "p4")
    p_57 = bb_top.and2(a125, a127); p_67 = bb_top.and2(a126, a127)
    p_56 = bb_top.and2(a125, a126); p_47 = bb_top.and2(a124, a127)
    _, extra_c = bb_top.fa(a126, p_56, p_47)
    top_bits = bb_top.add_cols([[pc, p_57, extra_c], [a127, p_67], []], 3)
    for i in range(3): bb_top.buf(top_bits[i], out=f"o{i}")
    bb_top.write(W / f"{label}_top3_ref.blif", ["o0", "o1", "o2"])
    eq2, t2 = run_abc(W / f"{label}_top3_ours.blif", W / f"{label}_top3_ref.blif", f"{label}.top3({n_top}A)")

    # Remove the 3 top PPs (col 253: (125,127), col 254: (127,), (126,127)) from pp_coeff,
    # and add extra_c = maj(a126, a125&a126, a124&a127) to LHS at col 253 (since top3 proved top_out - c252 = top_pps + extra_c)!
    pp_coeff[(253, (p125, p127))] -= 1
    pp_coeff[(254, (p127,))] -= 1
    pp_coeff[(254, (p126, p127))] -= 1

    # --- Piece C: Residual split into ~66 exact zero-carry column windows (max width 12 bits!) ---
    # Each window [lo..hi] satisfies an exact integer identity (over Z, not just mod 2^w):
    #   adj_const_w + sum_{k in [lo..hi]} (positive LHS bits)*2^{k-lo} == sum_{k in [lo..hi]} (RHS PPs)*2^{k-lo}
    # Summing all windows telescopes to: const_term + sum(coeff) + extra_c*2^253 == sum(rem_pps)!
    lhs_by_c = defaultdict(list); rhs_by_c = defaultdict(list)
    for v, w in coeff.items():
        c = abs(w).bit_length() - 1
        assert abs(w) == (1 << c)
        lhs_by_c[c].append((v, 1 if w > 0 else -1))
    n_rem_pps = 0
    for (c, t), cnt in sorted(pp_coeff.items()):
        assert cnt >= 0
        for _ in range(cnt):
            rhs_by_c[c].append(t); n_rem_pps += 1

    # Detect exact zero-carry column boundaries via simulation
    pref = [0] * NSIM; windows = []; prev_c = -1; prev_K = 0
    a124_v, a125_v, a126_v, a127_v = vals[p124], vals[p125], vals[p126], vals[p127]
    ex_v = a126_v & (a125_v | (a124_v & a127_v))
    for c in range(256):
        for v, sgn in lhs_by_c[c]:
            vv = vals[v]
            for t in range(NSIM):
                if (vv >> t) & 1: pref[t] += sgn * (1 << c)
        for tup in rhs_by_c[c]:
            vv = vals[tup[0]] if len(tup) == 1 else (vals[tup[0]] & vals[tup[1]])
            for t in range(NSIM):
                if (vv >> t) & 1: pref[t] -= (1 << c)
        if c == 253:
            for t in range(NSIM):
                if (ex_v >> t) & 1: pref[t] += (1 << 253)
        if len(set(pref)) == 1:
            K_cur = pref[0]
            if any(lhs_by_c[k] or rhs_by_c[k] or k == 253 for k in range(prev_c + 1, c + 1)):
                windows.append((prev_c + 1, c, K_cur - prev_K))
            prev_c = c; prev_K = K_cur
    assert prev_c == 255 and prev_K == -const_term, f"Telescope mismatch: prev_c={prev_c}, prev_K+const={prev_K + const_term}"

    bb_l = BlifBuilder([f"p{i}" for i in range(128)])
    bb_r = BlifBuilder([f"p{i}" for i in range(128)])
    aig_node_wire = {pi_off + i + 1: f"p{i}" for i in range(128)}
    def emit_aig_var(v):
        if v in aig_node_wire: return aig_node_wire[v]
        r0, r1 = and_map[v]
        w0 = emit_aig_var(r0 >> 1); w1 = emit_aig_var(r1 >> 1)
        if r0 & 1: w0 = bb_l.inv(w0)
        if r1 & 1: w1 = bb_l.inv(w1)
        w = bb_l.and2(w0, w1); aig_node_wire[v] = w; return w

    win_outs = []
    for wi, (lo, hi, dK) in enumerate(windows):
        assert dK % (1 << lo) == 0
        delta = dK >> lo # sum(LHS - RHS) = delta  =>  sum(LHS) - delta = sum(RHS)
        # Convert negative LHS terms -v -> (!v) - 1, accumulating neg_shift into lhs_c = -delta - neg_shift
        lhs_c = -delta
        l_cols = defaultdict(list); r_cols = defaultdict(list)
        for k in range(lo, hi + 1):
            sh = k - lo
            for v, sgn in lhs_by_c[k]:
                w = emit_aig_var(v)
                if sgn > 0: l_cols[sh].append(w)
                else: l_cols[sh].append(bb_l.inv(w)); lhs_c -= (1 << sh)
            if k == 253:
                _, exc = bb_l.fa("p126", bb_l.and2("p125", "p126"), bb_l.and2("p124", "p127"))
                l_cols[sh].append(exc)
            for t in rhs_by_c[k]:
                if len(t) == 1: r_cols[sh].append(f"p{t[0] - 1 - pi_off}")
                else: r_cols[sh].append(bb_r.and2(f"p{t[0] - 1 - pi_off}", f"p{t[1] - 1 - pi_off}"))
        # Make constants non-negative: if lhs_c >= 0 add to LHS, else add (-lhs_c) to RHS!
        if lhs_c > 0:
            for b in range(lhs_c.bit_length()):
                if (lhs_c >> b) & 1: l_cols[b].append(bb_l.const(1))
        elif lhs_c < 0:
            rc = -lhs_c
            for b in range(rc.bit_length()):
                if (rc >> b) & 1: r_cols[b].append(bb_r.const(1))
        # Exact integer width: upper bound on max possible value of LHS or RHS
        max_l = sum(len(ws) << sh for sh, ws in l_cols.items())
        max_r = sum(len(ws) << sh for sh, ws in r_cols.items())
        w_bits = max(max_l, max_r).bit_length() + 1
        ls = bb_l.add_cols([l_cols[b] for b in range(w_bits)], w_bits)
        rs = bb_r.add_cols([r_cols[b] for b in range(w_bits)], w_bits)
        for b in range(w_bits):
            onm = f"w{wi}_{b}"; bb_l.buf(ls[b], out=onm); bb_r.buf(rs[b], out=onm); win_outs.append(onm)

    n_res_ands = len(aig_node_wire) - 128
    bb_l.write(W / f"{label}_res_ours.blif", win_outs)
    bb_r.write(W / f"{label}_res_ref.blif", win_outs)
    eq3, t3 = run_abc(W / f"{label}_res_ours.blif", W / f"{label}_res_ref.blif", f"{label}.resid({len(windows)}win,{len(coeff)}v,{n_res_ands}A,{n_rem_pps}pp)")
    return eq1 and eq2 and eq3, t1 + t2 + t3, a2_lits

eq_a, ta, a2_lits = verify_squarer_aig("hyp_a2", As, 0)
eq_b, tb, b2_lits = verify_squarer_aig("hyp_b2", Bs, 128)

# --- Piece 3: hyp_rad (a^2 + b^2 mod 2^256) ---
Rads = [(a * a + b * b) & ((1 << 256) - 1) for a, b in zip(As, Bs)]
rad_lits = [global_sig.get(m) for m in bits_from(Rads, 256)]
# Cut inputs: a[0..2], b[0..2], a2[4..255], b2[4..255]
rad_cut = {}
idx = 0
for i in range(3): rad_cut[i + 1] = idx; idx += 1
for i in range(3): rad_cut[128 + i + 1] = idx; idx += 1
for c in range(4, 256): rad_cut[a2_lits[c] >> 1] = idx; idx += 1
for c in range(4, 256): rad_cut[b2_lits[c] >> 1] = idx; idx += 1
rad_outs = [rad_lits[c] for c in range(2, 256)]
n_rad = write_aig_cone(W / "hyp_rad_ours.blif", rad_cut, rad_outs)

bb_rad = BlifBuilder([f"p{i}" for i in range(len(rad_cut))])
a0, a1, a2_ = "p0", "p1", "p2"
b0, b1, b2_ = "p3", "p4", "p5"
def sq3(x0, x1, x2):
    # low 4 bits of (x0 + 2*x1 + 4*x2)^2: bit0=x0, bit1=0, bit2=x1&!x0, bit3=x0&(x1^x2)
    b0_ = x0; b1_ = bb_rad.const(0)
    b2_ = bb_rad.and2(x1, bb_rad.inv(x0))
    b3_ = bb_rad.and2(x0, bb_rad.xor2(x1, x2))
    return [b0_, b1_, b2_, b3_]
A2_ref = sq3(a0, a1, a2_) + [bb_rad.inv(f"p{6 + c - 4}") if (a2_lits[c] & 1) else f"p{6 + c - 4}" for c in range(4, 256)]
B2_ref = sq3(b0, b1, b2_) + [bb_rad.inv(f"p{6 + 252 + c - 4}") if (b2_lits[c] & 1) else f"p{6 + 252 + c - 4}" for c in range(4, 256)]
rad_ref = bb_rad.add_ripple(A2_ref, B2_ref, 256)
for i in range(254): bb_rad.buf(rad_ref[i + 2], out=f"o{i}")
bb_rad.write(W / "hyp_rad_ref.blif", [f"o{i}" for i in range(254)])
eq_rad, t_rad = run_abc(W / "hyp_rad_ours.blif", W / "hyp_rad_ref.blif", f"hyp_rad({n_rad}A)")

# --- Piece 4: hyp_sqrt (128-step restoring sqrt from a[0..2], b[0..2], rad[4..255] -> hyp[0..127]) ---
sq_cut = {}
idx = 0
for i in range(3): sq_cut[i + 1] = idx; idx += 1
for i in range(3): sq_cut[128 + i + 1] = idx; idx += 1
for c in range(4, 256): sq_cut[rad_lits[c] >> 1] = idx; idx += 1
n_sq = write_aig_cone(W / "hyp_sqrt_ours.blif", sq_cut, outs)

bb_sq = BlifBuilder([f"p{i}" for i in range(len(sq_cut))])
def sq3_s(x0, x1, x2):
    return [x0, bb_sq.const(0), bb_sq.and2(x1, bb_sq.inv(x0)), bb_sq.and2(x0, bb_sq.xor2(x1, x2))]
low4 = bb_sq.add_ripple(sq3_s("p0", "p1", "p2"), sq3_s("p3", "p4", "p5"), 4)
R_in = low4 + [bb_sq.inv(f"p{6 + c - 4}") if (rad_lits[c] & 1) else f"p{6 + c - 4}" for c in range(4, 256)]
c0 = bb_sq.const(0); c1 = bb_sq.const(1)
rem = []; q_bits = []
for step in range(128):
    hi = 255 - 2 * step; lo = 254 - 2 * step
    R_cur = [R_in[lo], R_in[hi]] + rem
    T = [c1, c0] + q_bits
    w = len(R_cur)
    diff, bw = bb_sq.sub_borrow(R_cur, T, w)
    q = bb_sq.inv(bw)
    # After step (0-indexed), remainder < 2*(2^(step+1)) = 2^(step+2), so keep at most step+2 bits!
    rem = [bb_sq.mux(q, diff[i], R_cur[i]) for i in range(min(w, step + 2))]
    q_bits = [q] + q_bits
for i in range(128): bb_sq.buf(q_bits[i], out=f"o{i}")
bb_sq.write(W / "hyp_sqrt_ref.blif", [f"o{i}" for i in range(128)])
eq_sq, t_sq = run_abc(W / "hyp_sqrt_ours.blif", W / "hyp_sqrt_ref.blif", f"hyp_sqrt({n_sq}A)")

all_ok = eq_a and eq_b and eq_rad and eq_sq and all(r["eq"] for r in results) and len(results) == 8
tot_t = ta + tb + t_rad + t_sq
print(f"\n=== FULL hyp.aig BRIDGE: ALL_OK={all_ok}, total_abc_time={tot_t:.2f}s ===", flush=True)
(OUT / "hyp_orig_summary.json").write_text(json.dumps({"hyp_aig_sha256": hyp_sha, "all_ok": all_ok, "total_time_s": round(tot_t, 3), "pieces": results}, indent=2))
assert all_ok, f"hyp.aig bridge failed: {sum(1 for r in results if r['eq'])}/{len(results)} closed"
