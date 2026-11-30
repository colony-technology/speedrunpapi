#!/usr/bin/env python3
"""Self-contained 4-piece stock-ABC cec bridge for original EPFL arithmetic/square.aig -> exact A^2.

Proves arithmetic/square.aig (64 PIs a[0..63]; 128 POs asquared[0..127]; 18,484 ANDs)
computes exact unsigned 64-bit squaring A^2 over Z using 4 stock Berkeley ABC `cec` calls
plus independent algebraic replay and cut-map wiring checks:
  1. sq.top2    : proves PO[126] + 2*PO[127] == c126 + a[63] + (a[62] & a[63]) (exact over Z).
  2. sq.dc_zero : proves every global don't-care / mutual-exclusivity obligation D_i == 0 from PIs.
  3. sq.cells   : batch-verifies every unzipped FA, HA, DC-FA/HA (conditioned on proved D_i==0),
                  MUTEX-OR, SHANNON, and AND_NOR linear cell in one cec call.
  4. sq.resid   : decomposes the residual into small PI-support sub-identities and PI-disjoint
                  zero-carry window components (all exact over Z), verifying every component against
                  the symmetric squaring partial products in one stock ABC cec call.
"""
import argparse, hashlib, json, random, subprocess, sys, tempfile, time
from collections import Counter, defaultdict
from itertools import combinations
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


def build_sym_square_ref(n):
    """Standalone n -> 2n symmetric squarer reference generator."""
    A_w = [f"pa_{i}" for i in range(n)]
    bb = BlifBuilder(A_w)
    cols = [[] for _ in range(2 * n)]
    for i in range(n):
        cols[2 * i].append(A_w[i])
        for j in range(i + 1, n):
            cols[i + j + 1].append(bb.and2(A_w[i], A_w[j]))
    out_w = bb.add_cols(cols, 2 * n)
    outs = [f"asquared_{i}" for i in range(2 * n)]
    for i in range(2 * n): bb.buf(out_w[i], out=outs[i])
    return bb, outs


def main():
    ap = argparse.ArgumentParser(description="4-piece stock-ABC cec bridge for original EPFL square.aig")
    ap.add_argument("--aig", required=True, help="Path to original EPFL square.aig")
    ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
    ap.add_argument("--out", default=None, help="Optional directory to write orig_bridge_summary.json")
    args = ap.parse_args()

    td = tempfile.TemporaryDirectory(prefix="epfl_sq_orig_")
    W = Path(td.name)
    OUT = Path(args.out) if args.out else W
    OUT.mkdir(parents=True, exist_ok=True)
    ABC = args.abc

    araw = Path(args.aig).read_bytes()
    aig_sha = hashlib.sha256(araw).hexdigest()
    print(f"square.aig sha256 = {aig_sha}", flush=True)

    nl = araw.index(b"\n")
    hdr = araw[:nl].decode("ascii").split()
    assert hdr[0] == "aig", f"Unexpected AIGER header: {hdr}"
    M, I, L, O, A = map(int, hdr[1:6])
    assert (I, L, O) == (64, 0, 128), f"Unexpected I/L/O: {(I, L, O)}"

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
    def bits_from(xs, w): return [sum((1 << t) for t, x in enumerate(xs) if (x >> b) & 1) for b in range(w)]
    pi = bits_from(As, 64)
    vals = [0] * (M + 1)
    for i in range(I): vals[i + 1] = pi[i]
    for lhs, r0, r1 in ands:
        v0 = vals[r0 >> 1] ^ (FULL if r0 & 1 else 0)
        v1 = vals[r1 >> 1] ^ (FULL if r1 & 1 else 0)
        vals[lhs >> 1] = v0 & v1
    def lit_val(l): return vals[l >> 1] ^ (FULL if l & 1 else 0)

    exp_bits = bits_from([a * a for a in As], 128)
    for c in range(128):
        if lit_val(outs[c]) != exp_bits[c]:
            raise AssertionError(f"square.aig PO[{c}] disagrees with A^2")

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

    # --- Piece 1: sq.top2 — PO[126] + 2*PO[127] == c126 + a[63] + (a[62] & a[63]) ---
    want_c126 = 0
    for t in range(NSIM):
        v126 = ((lit_val(outs[126]) >> t) & 1) + 2 * ((lit_val(outs[127]) >> t) & 1)
        a62 = (As[t] >> 62) & 1; a63 = (As[t] >> 63) & 1
        cval = v126 - a63 - (a62 & a63)
        assert cval in (0, 1), f"Invalid c126 value {cval}"
        if cval: want_c126 |= (1 << t)
    c126 = None; top_cone = set()
    def gtop(u, d):
        if u == 0 or d < 0 or u in top_cone: return
        top_cone.add(u)
        if u > I and d > 0: r0, r1 = and_map[u]; gtop(r0 >> 1, d - 1); gtop(r1 >> 1, d - 1)
    gtop(outs[126] >> 1, 8)
    for u in sorted(top_cone, reverse=True):
        if vals[u] == want_c126: c126 = 2 * u; break
        if (vals[u] ^ FULL) == want_c126: c126 = 2 * u + 1; break
    assert c126 is not None, "Could not locate c126 carry wire in PO[126] cone"

    top_cut = {63: 0, 64: 1, c126 >> 1: 2}
    n_top = write_aig_cone(W / "sq_top2_ours.blif", top_cut, [outs[126], outs[127]])
    bb_top = BlifBuilder(["p0", "p1", "p2"])
    c126_w = bb_top.inv("p2") if (c126 & 1) else "p2"
    top_bits = bb_top.add_cols([[c126_w, "p1", bb_top.and2("p0", "p1")], []], 2)
    bb_top.buf(top_bits[0], out="o0"); bb_top.buf(top_bits[1], out="o1")
    bb_top.write(W / "sq_top2_ref.blif", ["o0", "o1"])
    pieces.append(run_abc(W / "sq_top2_ours.blif", W / "sq_top2_ref.blif", f"sq.top2({n_top}A)"))

    # --- Fast exact-priority unzip ---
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

    coeff = defaultdict(int); const_term = 0
    by_w_node = defaultdict(set); by_pair = defaultdict(set)
    stop_vars = set(range(1, I + 1))

    def _unindex(v):
        if v <= I: return
        old_aw = abs(coeff[v])
        for x in get_sub5(v): by_w_node[(old_aw, x)].discard(v)
        r0, r1 = and_map[v]
        by_pair[(min(r0 >> 1, r1 >> 1), max(r0 >> 1, r1 >> 1))].discard(v)

    def _index(v):
        if v <= I: return
        new_aw = abs(coeff[v])
        for x in get_sub5(v): by_w_node[(new_aw, x)].add(v)
        r0, r1 = and_map[v]
        by_pair[(min(r0 >> 1, r1 >> 1), max(r0 >> 1, r1 >> 1))].add(v)

    dirty_pairs = set(); dirty_nodes = set()
    def add_lit(l, w, c_dict=None, ct_box=None):
        nonlocal const_term
        if c_dict is not None:
            if l == 0 or w == 0: return
            if l == 1: ct_box[0] += w; return
            v = l >> 1
            if l & 1: ct_box[0] += w; c_dict[v] -= w
            else: c_dict[v] += w
            if c_dict[v] == 0: del c_dict[v]
            return
        if l == 0 or w == 0: return
        if l == 1: const_term += w; return
        v = l >> 1
        if v in coeff: _unindex(v)
        if l & 1: const_term += w; coeff[v] -= w
        else: coeff[v] += w
        if coeff[v] == 0: del coeff[v]
        else:
            _index(v)
            if v > I:
                r0, r1 = and_map[v]
                dirty_pairs.add((min(r0 >> 1, r1 >> 1), max(r0 >> 1, r1 >> 1)))
                dirty_nodes.add(v)

    for c in range(126): add_lit(outs[c], 1 << c)
    add_lit(c126, 1 << 126)

    used_v = set(); cells = []; dc_obligations = set()
    tried_exact = set(); tried_dc = set()

    def try_pair_merges():
        nonlocal const_term
        p_cnt = 0
        while dirty_pairs:
            pk = dirty_pairs.pop()
            vlist = sorted(by_pair.get(pk, ()))
            if len(vlist) < 2: continue
            merged_one = False
            for i in range(len(vlist)):
                u = vlist[i]
                if u not in coeff or u in stop_vars: continue
                u0, u1 = and_map[u]
                if (u0 >> 1) > (u1 >> 1): u0, u1 = u1, u0
                for j in range(i + 1, len(vlist)):
                    v = vlist[j]
                    if v not in coeff or u not in coeff or v in stop_vars: continue
                    v0, v1 = and_map[v]
                    if (v0 >> 1) > (v1 >> 1): v0, v1 = v1, v0
                    wu, wv = coeff[u], coeff[v]
                    if wu * wv > 0:
                        w = wu if abs(wu) <= abs(wv) else wv
                        if u0 == v0 and u1 == (v1 ^ 1):
                            add_lit(2 * u, -w); add_lit(2 * v, -w); add_lit(u0, w)
                            cells.append(("SHANNON", 2 * u, 2 * v, [u0, u1], [], w)); p_cnt += 1; merged_one = True; break
                        if u1 == v1 and u0 == (v0 ^ 1):
                            add_lit(2 * u, -w); add_lit(2 * v, -w); add_lit(u1, w)
                            cells.append(("SHANNON", 2 * u, 2 * v, [u1, u0], [], w)); p_cnt += 1; merged_one = True; break
                    elif wu * wv < 0 and u0 == (v0 ^ 1) and u1 == (v1 ^ 1):
                        mag = min(abs(wu), abs(wv))
                        w = mag if wu > 0 else -mag
                        add_lit(2 * u, -w); add_lit(2 * v, w)
                        add_lit(u0, w); add_lit(u1, w); const_term -= w
                        cells.append(("AND_NOR", 2 * u, 2 * v, [u0, u1], [], w)); p_cnt += 1; merged_one = True; break
                if merged_one: dirty_pairs.add(pk); break
        return p_cnt

    def try_fa_pass(allow_dc):
        tried = tried_dc if allow_dc else tried_exact
        cands = set()
        for dn in list(dirty_nodes):
            if dn not in coeff: continue
            aw = abs(coeff[dn]); cands.add(dn)
            if (aw & 1) == 0:
                half = aw >> 1
                for x in get_sub5(dn):
                    for u in by_w_node.get((half, x), ()): cands.add(u)
        p_cnt = 0
        for v in sorted(cands, reverse=True):
            if v not in coeff or v in used_v or v in stop_vars: continue
            wv = coeff[v]; want_w = 2 * abs(wv)
            cands_uc = set()
            for x in get_sub5(v):
                for uc in by_w_node.get((want_w, x), ()):
                    if uc != v and uc in coeff: cands_uc.add(uc)
            for uc in sorted(cands_uc, reverse=True):
                if uc not in coeff or v not in coeff: continue
                wuc = coeff[uc]
                if abs(wuc) != want_w: continue
                key = (v, uc, wv > 0, wuc > 0)
                if key in tried: continue
                tried.add(key)
                res = find_fa_ha_for_pair(v, uc, 0 if wv > 0 else 1, 0 if wuc > 0 else 1, allow_dc=allow_dc)
                if res:
                    kind, sl, cl, ins, bt = res; w = abs(wv)
                    add_lit(sl, -w); add_lit(cl, -2 * w)
                    for il in ins: add_lit(il, w)
                    cells.append((kind, sl, cl, ins, bt, w)); used_v.add(v)
                    for term in bt: dc_obligations.add(term)
                    p_cnt += 1; break
        return p_cnt

    while True:
        if try_pair_merges() > 0: continue
        if try_fa_pass(False) > 0: continue
        if try_fa_pass(True) > 0: continue
        dirty_nodes.clear()
        did_mo = False
        for v in sorted(list(coeff.keys()), reverse=True):
            if v not in coeff or v in used_v or v in stop_vars or is_xor_node(v): continue
            r0, r1 = and_map[v]
            if (lit_val(r0 ^ 1) & lit_val(r1 ^ 1)) == 0:
                l0, l1 = r0 ^ 1, r1 ^ 1; w = coeff[v]
                add_lit(2 * v, -w); const_term += w
                add_lit(l0, -w); add_lit(l1, -w)
                bt = [tuple(sorted((l0, l1)))]
                cells.append(("MUTEX_OR", 2 * v + 1, 0, [l0, l1], bt, w))
                dc_obligations.add(bt[0]); used_v.add(v); did_mo = True; break
        if not did_mo: break

    # --- Piece 2: sq.dc_zero ---
    dc_list = sorted(dc_obligations)
    dc_set = set(dc_list)
    for kind, sl, cl, ins, bt, w_cell in cells:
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
    (W / "sq_dc_ours.blif").write_text("\n".join(lines_o) + "\n")
    lines_z = [".model dc_z", ".inputs " + " ".join(f"p{i}" for i in range(1, I + 1)), ".outputs " + " ".join(f"d{i}" for i in range(len(dc_list)))]
    for i_dc in range(len(dc_list)): lines_z.append(f".names d{i_dc}")
    lines_z.append(".end")
    (W / "sq_dc_zero.blif").write_text("\n".join(lines_z) + "\n")
    pieces.append(run_abc(W / "sq_dc_ours.blif", W / "sq_dc_zero.blif", f"sq.dc_zero({len(dc_list)}terms,{len(need_dc)}A)"))

    # --- Piece 3: sq.cells ---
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

    bb_o.write(W / "sq_cells_ours.blif", cell_outs)
    bb_r2.write(W / "sq_cells_ref.blif", cell_outs)
    pieces.append(run_abc(W / "sq_cells_ours.blif", W / "sq_cells_ref.blif", f"sq.cells({len(cells)}cells)"))

    # Independent algebraic replay from PO[0..125] + c126*2^126 through the exact verified cell list!
    rep_coeff = defaultdict(int); rep_ct = [0]
    for c in range(126): add_lit(outs[c], 1 << c, rep_coeff, rep_ct)
    add_lit(c126, 1 << 126, rep_coeff, rep_ct)
    for kind, sl, cl, ins, bt, w_cell in cells:
        if kind in ("FA", "DC_FA", "HA", "DC_HA"):
            add_lit(sl, -w_cell, rep_coeff, rep_ct); add_lit(cl, -2 * w_cell, rep_coeff, rep_ct)
            for il in ins: add_lit(il, w_cell, rep_coeff, rep_ct)
        elif kind == "MUTEX_OR":
            add_lit(sl, w_cell, rep_coeff, rep_ct)
            for il in ins: add_lit(il, -w_cell, rep_coeff, rep_ct)
        elif kind == "SHANNON":
            add_lit(sl, -w_cell, rep_coeff, rep_ct); add_lit(cl, -w_cell, rep_coeff, rep_ct)
            add_lit(ins[0], w_cell, rep_coeff, rep_ct)
        elif kind == "AND_NOR":
            add_lit(sl, -w_cell, rep_coeff, rep_ct); add_lit(cl, w_cell, rep_coeff, rep_ct)
            add_lit(ins[0], w_cell, rep_coeff, rep_ct); add_lit(ins[1], w_cell, rep_coeff, rep_ct)
            rep_ct[0] -= w_cell
    assert rep_coeff == coeff and rep_ct[0] == const_term, "Independent cell algebraic replay mismatch!"

    # --- Piece 4: sq.resid — verbatim PP cancel + L1 PI-clusters + PI-disjoint window components ---
    pp_coeff = defaultdict(int)
    for i in range(64):
        pp_coeff[(2 * i, (i + 1,))] += 1
        for j in range(i + 1, 64):
            pp_coeff[(i + j + 1, (i + 1, j + 1))] += 1
    pp_coeff[(126, (64,))] -= 1
    pp_coeff[(126, (63, 64))] -= 1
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

    # Snapshot post-verbatim-cancel state for independent residual replay!
    orig_res_const = const_term
    orig_res_lhs = Counter()
    for v, w in coeff.items():
        aw = abs(w); sgn = 1 if w > 0 else -1
        for b in range(aw.bit_length()):
            if (aw >> b) & 1: orig_res_lhs[(v, sgn, b)] += 1
    orig_res_rhs = Counter()
    for (c, t), cnt in pp_coeff.items():
        assert cnt >= 0
        if cnt > 0: orig_res_rhs[(t, c)] += cnt

    supp_cache = {}
    def pi_supp(v):
        if v in supp_cache: return supp_cache[v]
        if v == 0: return frozenset()
        if v <= I: return frozenset([v])
        r0, r1 = and_map[v]
        res = pi_supp(r0 >> 1) | pi_supp(r1 >> 1)
        supp_cache[v] = res; return res

    sub_identities = []
    by_col_supp = defaultdict(list)
    for v, w in list(coeff.items()):
        aw = abs(w)
        if aw == (1 << (aw.bit_length() - 1)):
            c = aw.bit_length() - 1; sp = pi_supp(v)
            if len(sp) <= 6: by_col_supp[(c, sp)].append((v, 1 if w > 0 else -1))
    pp_by_c = defaultdict(list)
    for (c, t), cnt in list(pp_coeff.items()):
        if cnt > 0: pp_by_c[c].append(t)

    def eval_on_pis(nodes, pps, pis):
        k = len(pis); full_k = (1 << (1 << k)) - 1
        env = {p: sum((1 << r) for r in range(1 << k) if (r >> i) & 1) for i, p in enumerate(pis)}
        def ev(u):
            if u in env: return env[u]
            if u == 0: return 0
            r0, r1 = and_map[u]
            env[u] = (ev(r0 >> 1) ^ (full_k if r0 & 1 else 0)) & (ev(r1 >> 1) ^ (full_k if r1 & 1 else 0))
            return env[u]
        return [ev(v) for v in nodes], [env[t[0]] if len(t) == 1 else (env[t[0]] & env[t[1]]) for t in pps], 1 << k

    for (c, sp), vlist in sorted(by_col_supp.items()):
        vlist = [(v, sgn) for v, sgn in vlist if v in coeff]
        if not vlist: continue
        cand_pps = [t for t in pp_by_c[c] if pp_coeff.get((c, t), 0) > 0 and set(t) <= sp]
        if not cand_pps: continue
        pis = sorted(sp)
        nvals, pvals, nrows = eval_on_pis([v for v, _ in vlist], cand_pps, pis)
        lhs_rows = [sum(sgn * ((nv >> r) & 1) for (_, sgn), nv in zip(vlist, nvals)) for r in range(nrows)]
        matched_pps = None; matched_d = None
        for sz in [len(cand_pps)] + [s for s in range(1, min(7, len(cand_pps)))]:
            for sub_idx in combinations(range(len(cand_pps)), sz):
                d0 = lhs_rows[0] - sum((pvals[i] >> 0) & 1 for i in sub_idx)
                if all(lhs_rows[r] - sum((pvals[i] >> r) & 1 for i in sub_idx) == d0 for r in range(1, nrows)):
                    matched_pps = [cand_pps[i] for i in sub_idx]; matched_d = d0; break
            if matched_pps is not None: break
        if matched_pps is not None:
            for v, _ in vlist: del coeff[v]
            for t in matched_pps: pp_coeff[(c, t)] -= 1
            dK = matched_d << c; const_term += dK
            sub_identities.append((c, [(v, sgn, c) for v, sgn in vlist], [(t, c) for t in matched_pps], dK))

    lhs_by_c = defaultdict(list); rhs_by_c = defaultdict(list)
    for v, w in coeff.items():
        aw = abs(w); sgn = 1 if w > 0 else -1
        for b in range(aw.bit_length()):
            if (aw >> b) & 1: lhs_by_c[b].append((v, sgn))
    for (c, t), cnt in sorted(pp_coeff.items()):
        assert cnt >= 0
        for _ in range(cnt): rhs_by_c[c].append(t)

    pref = [0] * NSIM; windows = []; prev_c = -1; prev_K = 0
    for c in range(128):
        for v, sgn in lhs_by_c[c]:
            vv = vals[v]
            for t in range(NSIM):
                if (vv >> t) & 1: pref[t] += sgn * (1 << c)
        for tup in rhs_by_c[c]:
            vv = vals[tup[0]] if len(tup) == 1 else (vals[tup[0]] & vals[tup[1]])
            for t in range(NSIM):
                if (vv >> t) & 1: pref[t] -= (1 << c)
        if len(set(pref)) == 1:
            K_cur = pref[0]
            if any(lhs_by_c[k] or rhs_by_c[k] for k in range(prev_c + 1, c + 1)) or (K_cur != prev_K):
                windows.append((prev_c + 1, c, K_cur - prev_K))
            prev_c = c; prev_K = K_cur

    assert prev_c == 127 and prev_K == -const_term

    for lo, hi, dK in windows:
        w_lhs = [(v, sgn, k) for k in range(lo, hi + 1) for v, sgn in lhs_by_c[k]]
        w_rhs = [(t, k) for k in range(lo, hi + 1) for t in rhs_by_c[k]]
        parent = {}
        def find(x):
            while parent.get(x, x) != x:
                parent[x] = parent.get(parent[x], parent[x]); x = parent[x]
            return x
        def union_set(s):
            it = iter(s); r0 = find(next(it))
            for x in it: parent[find(x)] = r0
        for v, _, _ in w_lhs:
            sp = pi_supp(v)
            if sp: union_set(sp)
        for t, _ in w_rhs: union_set(t)
        comp_l = defaultdict(list); comp_r = defaultdict(list)
        for item in w_lhs:
            sp = pi_supp(item[0]); root = find(next(iter(sp))) if sp else 0
            comp_l[root].append(item)
        for item in w_rhs:
            comp_r[find(item[0][0])].append(item)
        roots = sorted(set(comp_l.keys()) | set(comp_r.keys()))
        all_const = True; comp_dKs = {}
        for rt in roots:
            cvals = [0] * NSIM
            for v, sgn, k in comp_l[rt]:
                vv = vals[v]
                for t_i in range(NSIM):
                    if (vv >> t_i) & 1: cvals[t_i] += sgn * (1 << k)
            for tup, k in comp_r[rt]:
                vv = vals[tup[0]] if len(tup) == 1 else (vals[tup[0]] & vals[tup[1]])
                for t_i in range(NSIM):
                    if (vv >> t_i) & 1: cvals[t_i] -= (1 << k)
            if len(set(cvals)) != 1: all_const = False; break
            comp_dKs[rt] = cvals[0]
        if all_const and sum(comp_dKs.values()) == dK:
            for rt in roots: sub_identities.append((lo, comp_l[rt], comp_r[rt], comp_dKs[rt]))
        else:
            sub_identities.append((lo, w_lhs, w_rhs, dK))

    # Independent residual partition & exact Z telescoping replay check!
    seen_res_lhs = Counter(); seen_res_rhs = Counter(); total_dK = 0
    for lo, l_items, r_items, dK in sub_identities:
        for item in l_items: seen_res_lhs[item] += 1
        for item in r_items: seen_res_rhs[item] += 1
        total_dK += dK
    assert seen_res_lhs == orig_res_lhs, "Residual LHS partition mismatch!"
    assert seen_res_rhs == orig_res_rhs, "Residual RHS PP partition mismatch!"
    assert orig_res_const + total_dK == 0, f"Exact Z telescoping mismatch: {orig_res_const + total_dK}"

    bb_l = BlifBuilder([f"p{i}" for i in range(64)])
    bb_rr = BlifBuilder([f"p{i}" for i in range(64)])
    aig_wire = {i + 1: f"p{i}" for i in range(64)}
    def emit_aig_var(v):
        if v in aig_wire: return aig_wire[v]
        r0, r1 = and_map[v]
        w0 = emit_aig_var(r0 >> 1); w1 = emit_aig_var(r1 >> 1)
        if r0 & 1: w0 = bb_l.inv(w0)
        if r1 & 1: w1 = bb_l.inv(w1)
        w = bb_l.and2(w0, w1); aig_wire[v] = w; return w

    win_outs = []
    for wi, (lo, l_items, r_items, dK) in enumerate(sub_identities):
        assert dK % (1 << lo) == 0
        delta = dK >> lo; lhs_c = -delta
        l_cols = defaultdict(list); r_cols = defaultdict(list)
        for v, sgn, k in l_items:
            sh = k - lo; w = emit_aig_var(v)
            if sgn > 0: l_cols[sh].append(w)
            else: l_cols[sh].append(bb_l.inv(w)); lhs_c -= (1 << sh)
        for t, k in r_items:
            sh = k - lo
            if len(t) == 1: r_cols[sh].append(f"p{t[0] - 1}")
            else: r_cols[sh].append(bb_rr.and2(f"p{t[0] - 1}", f"p{t[1] - 1}"))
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

    n_res_ands = len(aig_wire) - 64
    bb_l.write(W / "sq_resid_ours.blif", win_outs)
    bb_rr.write(W / "sq_resid_ref.blif", win_outs)
    pieces.append(run_abc(W / "sq_resid_ours.blif", W / "sq_resid_ref.blif", f"sq.resid({len(sub_identities)}comp,{n_res_ands}A)"))

    all_ok = all(r["eq"] for r in pieces) and len(pieces) == 4
    tot_t = round(sum(r["time_s"] for r in pieces), 3)
    print(f"=== CUT-MAP WIRING & ALGEBRAIC REPLAY: {len(cells)} cells, {len(dc_list)} DCs, {len(sub_identities)} residual components verified ===", flush=True)
    (OUT / "orig_bridge_summary.json").write_text(json.dumps({
        "square_aig_sha256": aig_sha,
        "total_aig_ands": A,
        "all_ok": all_ok,
        "total_abc_s": tot_t,
        "cells": len(cells),
        "dc_obligations": len(dc_list),
        "resid_components": len(sub_identities),
        "pieces": pieces,
    }, indent=2))
    assert all_ok, f"square.aig bridge FAILED: {sum(1 for r in pieces if r['eq'])}/{len(pieces)} closed"
    print(f"=== FULL square.aig BRIDGE PASSED: {len(pieces)}/{len(pieces)} stock-ABC cec pieces, total_abc={tot_t}s ===", flush=True)


if __name__ == "__main__":
    main()
