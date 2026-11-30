#!/usr/bin/env python3
"""Self-Contained Stock-ABC `cec` + Exact Bit-Accounting Verifier for EPFL `voter` (`980` LUT-6, `10` levels).

Proves exact equivalence from `$EPFL_DIR/voter.aig` (or `$EPFL_DIR/random_control/voter.aig`, `1,001` inputs,
`1` output `maj = [popcount(A) >= 501]`) to `voter_size_2027_fp.blif` (`980` LUT-6, `10` levels) in 4 stock
Berkeley ABC `cec` calls (~22 s total, zero simulation):
  1. `voter.orig_vs_popcount_tree(whole_cec)`: builds a textbook FA/HA binary popcount tree (`maj = bit 9 of
     popcount(A) + 11`, since `512 - 501 = 11` and `1001 + 11 = 1012 < 1024`) over the bijective disjoint
     partition of `{0..1000}` in `epfl_voter_tree.json`, and proves whole-circuit equivalence against `voter.aig`
     via stock `abc -c "cec voter.aig voter_tree_ref.blif"`.
  2. `voter.base11_gpc_cells(980 LUTs)` + self-contained exact bit-conservation proof: enforces `unit >= 0`,
     `floor >= 0`, `add >= 0`, `final` exclusive to the single output `maj` (`out == [["maj", 9 - unit]]`),
     complete non-final high-bit emission `sorted(d) == range(floor, vmax.bit_length())` (zero omitted high bits),
     strictly disjoint dropped residue columns `< 9` (`max_dropped = 511 < 512`), exact single-use consumption of
     every wire except `maj` at column `9`, `total_const == 11`, and proves all `980` LUTs in `base11` equal their
     textbook FA/HA column-adder specifications via stock `abc -c "cec gpc_ours.blif gpc_ref.blif"`.
  3. `voter.base11_faha_vs_base11(whole_cec)`: wires the 330 textbook FA/HA cells into the global `1,001`-input
     netlist `base11_faha.blif` and proves whole-circuit equivalence against `voter_size_2027_base11.blif` via
     stock `abc -c "cec -n base11_faha.blif voter_size_2027_base11.blif"`.
  4. `voter.base11_vs_fp10(whole_cec)`: validates `voter_size_2027_fp.blif` (`nd = 980, lev = 10, n0 = 0, n1 = 0`,
     exact `1,001/1` port order) and proves whole-circuit equivalence via stock
     `abc -c "cec -n voter_size_2027_base11.blif voter_size_2027_fp.blif"`.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path


class BlifBuilder:
    def __init__(self, inputs):
        self.inputs = list(inputs); self.gates = []; self.cnt = 0; self._c0 = None; self._c1 = None
    def fresh(self, pfx="t"): self.cnt += 1; return "%s_%d" % (pfx, self.cnt)
    def const(self, v):
        if v == 0:
            if self._c0 is None: self._c0 = self.fresh("c0"); self.gates.append((self._c0, [], []))
            return self._c0
        if self._c1 is None: self._c1 = self.fresh("c1"); self.gates.append((self._c1, [], ["1"]))
        return self._c1
    def buf(self, a, out=None): w = out or self.fresh("b"); self.gates.append((w, [a], ["1 1"])); return w
    def inv(self, a, out=None): w = out or self.fresh("n"); self.gates.append((w, [a], ["0 1"])); return w
    def ha(self, a, b):
        s = self.fresh("has"); c = self.fresh("hac")
        self.gates.append((s, [a, b], ["10 1", "01 1"]))
        self.gates.append((c, [a, b], ["11 1"]))
        return s, c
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
            if not vs: lines.append(".names " + o); lines.extend(rows)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end"); Path(path).write_text("\n".join(lines) + "\n")


def parse_blif_sound(path):
    txt = Path(path).read_text().replace("\\\n", " ")
    ins, outs, gates = [], [], []
    cur_vs, cur_out, cur_rows = None, None, None
    seen_end = False

    def push_gate(out_w, vs, rows):
        k = len(vs)
        if k > 6: raise ValueError("Fanin %d > 6 on %s" % (k, out_w))
        if k == 0:
            if rows not in ([], ["0"], ["1"]): raise ValueError("Bad 0-in cover on %s" % out_w)
            gates.append((out_w, list(vs), list(rows))); return
        pol_seen = None
        for r in rows:
            ps = r.split()
            if len(ps) != 2 or len(ps[0]) != k or ps[1] not in ("0", "1"):
                raise ValueError("Bad cube %r on %s" % (r, out_w))
            if any(c not in ("0", "1", "-") for c in ps[0]):
                raise ValueError("Bad cube char %r on %s" % (r, out_w))
            if pol_seen is None: pol_seen = ps[1]
            elif pol_seen != ps[1]: raise ValueError("Mixed polarity on %s" % out_w)
        gates.append((out_w, list(vs), list(rows)))

    for raw in txt.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#"): continue
        if seen_end: raise ValueError("Stray line after .end in %s" % path)
        toks = ln.split()
        if toks[0] in (".model", ".inputs", ".outputs", ".names", ".end"):
            if cur_out is not None: push_gate(cur_out, cur_vs, cur_rows); cur_out = None
            if toks[0] == ".inputs": ins.extend(toks[1:])
            elif toks[0] == ".outputs": outs.extend(toks[1:])
            elif toks[0] == ".names": cur_vs = toks[1:-1]; cur_out = toks[-1]; cur_rows = []
            elif toks[0] == ".end": seen_end = True
        else:
            if cur_out is None: raise ValueError("Stray row in %s" % path)
            cur_rows.append(ln)
    if cur_out is not None: push_gate(cur_out, cur_vs, cur_rows)
    gmap = {}
    for o, vs, rows in gates:
        if o in gmap or o in ins: raise ValueError("Duplicate driver %s" % o)
        gmap[o] = (vs, rows)
    lvl = {w: 0 for w in ins}; visiting = set()
    def get_lv(w):
        if w in lvl: return lvl[w]
        if w in visiting or w not in gmap: raise ValueError("Cycle or undriven wire %s" % w)
        visiting.add(w); vs, _ = gmap[w]
        d = (1 + max(get_lv(u) for u in vs)) if vs else 0
        visiting.remove(w); lvl[w] = d; return d
    max_lv = max(get_lv(o) for o in outs)
    for o, _, _ in gates: get_lv(o)
    n0 = sum(1 for _, vs, _ in gates if len(vs) == 0)
    n1 = sum(1 for _, vs, _ in gates if len(vs) == 1)
    n2 = sum(1 for _, vs, _ in gates if len(vs) >= 2)
    return ins, outs, gates, gmap, max_lv, (n0, n1, n2)


def run_abc_cec(abc_bin, f1, f2, label, use_n=False, timeout=180):
    cmd = ("cec -n %s %s" if use_n else "cec %s %s") % (f1, f2)
    t0 = time.time()
    p = subprocess.run([abc_bin, "-c", cmd], capture_output=True, text=True, timeout=timeout)
    dt = time.time() - t0
    out = (p.stdout + p.stderr).strip()
    eq = (p.returncode == 0) and ("Networks are equivalent" in out)
    tail = " | ".join(out.splitlines()[-2:]) if out else ""
    print("  [%s] eq=%s time=%.2fs :: %s" % (label, eq, dt, tail), flush=True)
    if not eq:
        raise SystemExit("FAILED ABC cec on %s: %s" % (label, out))
    return round(dt, 3)


def dec_block(b):
    if isinstance(b, dict): return tuple(sorted(b["idx"]))
    if len(b) == 2: return tuple(range(b[0], b[1] + 1))
    return tuple(sorted(b))


def check_derivation_invariants(cert):
    """Self-contained fail-closed check of all GPC threshold-derivation invariants."""
    assert cert["n"] == 1001 and cert["threshold"] == 501 and cert["result_column"] == 9 and cert["constant"] == 11
    nodes = cert["nodes"]
    assert isinstance(nodes, list) and len(nodes) >= 1

    avail = {"A[%d]" % i: 0 for i in range(1001)}
    consumed = set()
    residue_cols = set()
    total_const = 0
    max_dropped = 0
    final_count = 0
    gpc_in_names = []
    node_in_vars = []

    for ni, nd in enumerate(nodes):
        unit = nd["unit"]
        f = nd["floor"]
        add = nd["add"]
        is_fin = bool(nd.get("final", False))
        assert type(unit) is int and type(f) is int and type(add) is int, "Non-int unit/floor/add at node %d" % ni
        assert unit >= 0 and f >= 0 and add >= 0, "Negative unit/floor/add at node %d" % ni

        ins_spec = nd["in"]
        assert 1 <= len(ins_spec) <= 6, "Invalid fanin count at node %d" % ni
        pvars = []
        for ii, (w, wt) in enumerate(ins_spec):
            assert w in avail and w not in consumed, "Wire %s missing or reused at node %d!" % (w, ni)
            consumed.add(w)
            assert type(wt) is int and wt >= 1 and avail[w] >= unit, "Bad input weight on %s" % w
            assert wt == (1 << (avail[w] - unit)), "Weight mismatch on %s" % w
            pn = "q_%d_%d" % (ni, ii)
            gpc_in_names.append(pn)
            pvars.append((pn, wt))
        node_in_vars.append(pvars)

        vmax = add + sum(wt for _, wt in pvars)
        total_const += add << unit

        if is_fin:
            final_count += 1
            tgt = 9 - unit
            assert tgt >= 0 and f == tgt, "Final node %d floor %d != 9 - unit (%d)" % (ni, f, tgt)
            assert nd["out"] == [["maj", tgt]], "Final node %d invalid out %r" % (ni, nd["out"])
            for rc in range(unit, 9):
                assert rc not in residue_cols, "Duplicate final residue col %d" % rc
                residue_cols.add(rc)
            if tgt > 0:
                max_dropped += ((1 << tgt) - 1) << unit
        else:
            assert all(ow != "maj" for ow, _ in nd["out"]), "Non-final node %d drives maj!" % ni
            out_ds = [d for _, d in nd["out"]]
            assert all(type(d) is int and d >= f for d in out_ds), "Invalid output bit offset at node %d" % ni
            assert len(set(out_ds)) == len(out_ds), "Duplicate output bit offset at node %d" % ni
            expected_ds = list(range(f, vmax.bit_length()))
            assert sorted(out_ds) == expected_ds, (
                "Node %d omitted/extra high bits: got %r vs expected %r (vmax=%d, floor=%d)"
                % (ni, sorted(out_ds), expected_ds, vmax, f)
            )
            for rc in range(unit, unit + f):
                assert 0 <= rc < 9 and rc not in residue_cols, "Invalid or duplicate residue col %d" % rc
                residue_cols.add(rc)
            if f > 0:
                max_dropped += ((1 << f) - 1) << unit

        for ow, d in nd["out"]:
            assert ow not in avail, "Duplicate wire %s" % ow
            avail[ow] = unit + d

    assert final_count == 1, "Expected exactly 1 final node, got %d" % final_count
    unconsumed = set(avail.keys()) - consumed
    assert unconsumed == {"maj"} and avail["maj"] == 9, ("Unconsumed mismatch", unconsumed)
    assert total_const == 11 and max_dropped < 512, (total_const, max_dropped)
    return nodes, gpc_in_names, node_in_vars, max_dropped


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--epfl-dir", type=Path, default=Path(os.environ.get("EPFL_DIR", ".")))
    ap.add_argument("--abc", default=os.environ.get("ABC", "yosys-abc"))
    ap.add_argument("--tree", type=Path, default=here / "epfl_voter_tree.json")
    ap.add_argument("--base-blif", type=Path, default=here / "voter_size_2027_base11.blif")
    ap.add_argument("--derivation", type=Path, default=here / "voter_size_2027_base11.derivation.json")
    ap.add_argument("--fp-blif", type=Path, default=here / "voter_size_2027_fp.blif")
    args = ap.parse_args()

    sys.setrecursionlimit(100000)
    rc_dir = args.epfl_dir / "random_control" if (args.epfl_dir / "random_control").is_dir() else args.epfl_dir
    aig_path = rc_dir / "voter.aig"
    if not aig_path.is_file() and (args.epfl_dir / "random_control/voter/aiger/voter.aig").is_file():
        aig_path = args.epfl_dir / "random_control/voter/aiger/voter.aig"
    if not aig_path.is_file() and (args.epfl_dir / "random_control/voter/aig/voter.aig").is_file():
        aig_path = args.epfl_dir / "random_control/voter/aig/voter.aig"
    assert aig_path.is_file(), "Missing voter.aig under %s" % args.epfl_dir

    W = Path(tempfile.mkdtemp(prefix="voter_abc_cert_"))
    try:
        exp_ins = ["A[%d]" % i for i in range(1001)]
        exp_outs = ["maj"]
        b_ins, b_outs, b_gates, b_gmap, b_lv, b_n = parse_blif_sound(args.base_blif)
        f_ins, f_outs, f_gates, f_gmap, f_lv, f_n = parse_blif_sound(args.fp_blif)
        assert (b_ins, b_outs) == (exp_ins, exp_outs), "Port mismatch in base BLIF"
        assert (f_ins, f_outs) == (exp_ins, exp_outs), "Port mismatch in fp BLIF"
        assert len(b_gates) == 980 and b_lv == 11 and b_n == (0, 0, 980), (len(b_gates), b_lv, b_n)
        assert len(f_gates) == 980 and f_lv == 10 and f_n == (0, 0, 980), (len(f_gates), f_lv, f_n)
        print("Structural check PASS: voter_size_2027_fp.blif has nd=980, lev=10, n0=0, n1=0, exact 1001/1 ports", flush=True)

        # --- Piece 1: Whole-circuit stock ABC `cec` between voter.aig and textbook FA/HA popcount tree ---
        tree_raw = json.loads(args.tree.read_text())
        root_b = dec_block(tree_raw["root"])
        assert root_b == tuple(range(1001)), "Root block does not cover 0..1000!"
        split = {}
        for par_r, l_r, r_r in tree_raw["split"]:
            par, bl, br = dec_block(par_r), dec_block(l_r), dec_block(r_r)
            assert set(bl).isdisjoint(set(br)) and tuple(sorted(bl + br)) == par, "Non-bijective tree split!"
            split[par] = (bl, br)

        bb_tree = BlifBuilder(exp_ins)
        pop_memo = {}
        def build_pop(b):
            if b in pop_memo: return pop_memo[b]
            if b not in split:
                if len(b) == 1:
                    res = ["A[%d]" % b[0]]
                else:
                    wb = len(b).bit_length()
                    res = bb_tree.add_cols([["A[%d]" % i for i in b]] + [[] for _ in range(wb - 1)], wb)
            else:
                bl, br = split[b]
                wl, wr = build_pop(bl), build_pop(br)
                wb = len(b).bit_length()
                cols = [[] for _ in range(wb)]
                for k, w in enumerate(wl): cols[k].append(w)
                for k, w in enumerate(wr): cols[k].append(w)
                res = bb_tree.add_cols(cols, wb)
            pop_memo[b] = res
            return res

        bl0, br0 = split[root_b]
        wl0, wr0 = build_pop(bl0), build_pop(br0)
        top_cols = [[] for _ in range(10)]
        for k, w in enumerate(wl0): top_cols[k].append(w)
        for k, w in enumerate(wr0): top_cols[k].append(w)
        for k in range(10):
            if (11 >> k) & 1: top_cols[k].append(bb_tree.const(1))
        top_sum = bb_tree.add_cols(top_cols, 10)
        bb_tree.buf(top_sum[9], out="maj")
        tree_ref_blif = W / "voter_tree_ref.blif"
        bb_tree.write(tree_ref_blif, ["maj"])
        run_abc_cec(args.abc, aig_path, tree_ref_blif, "voter.orig_vs_popcount_tree(whole_cec)")

        # --- Piece 2: Self-contained exact bit conservation + all 980 GPC LUTs vs FA/HA cells ---
        cert = json.loads(args.derivation.read_text())
        nodes, gpc_in_names, node_in_vars, max_dropped = check_derivation_invariants(cert)
        print(
            "  Hardened integer & high-bit conservation PASS: 330 nodes (0 omitted high bits, final={'maj'}), "
            "1001 PIs + 11 == 512*maj + dropped (max_dropped=%d < 512)" % max_dropped,
            flush=True,
        )

        bb_ref2 = BlifBuilder(gpc_in_names)
        ref2_outs = []
        ours2_gates = []
        ours2_outs = []
        bb_global_faha = BlifBuilder(exp_ins)
        global_wmap = {w: w for w in exp_ins}
        lut_checked = 0

        for ni, (nd, pvars) in enumerate(zip(nodes, node_in_vars)):
            unit = nd["unit"]; add = nd["add"]; f = nd["floor"]
            is_fin = bool(nd.get("final", False))
            vmax = add + sum(wt for _, wt in pvars)
            width = max(vmax.bit_length(), (9 - unit + 1) if is_fin else 1)

            cols_loc = [[] for _ in range(width)]
            cols_glob = [[] for _ in range(width)]
            for b in range(add.bit_length()):
                if (add >> b) & 1:
                    cols_loc[b].append(bb_ref2.const(1))
                    cols_glob[b].append(bb_global_faha.const(1))
            for (w_orig, _), (pn, wt) in zip(nd["in"], pvars):
                sh = wt.bit_length() - 1
                assert wt == (1 << sh)
                cols_loc[sh].append(pn)
                cols_glob[sh].append(global_wmap[w_orig])

            s_loc = bb_ref2.add_cols(cols_loc, width)
            s_glob = bb_global_faha.add_cols(cols_glob, width)
            in_wire_to_pn = {w: pn for (w, _), (pn, _) in zip(nd["in"], pvars)}

            for ow, d in nd["out"]:
                assert ow in b_gmap, "Missing LUT %s in base11 BLIF" % ow
                b_vs, b_rows = b_gmap[ow]
                mapped_vs = [in_wire_to_pn[w] for w in b_vs]
                onm = "gpc_%d_%d" % (ni, d)
                ours2_gates.append((onm, mapped_vs, b_rows))
                ours2_outs.append(onm)
                if is_fin:
                    tgt = 9 - unit
                    acc_l = s_loc[tgt]
                    acc_g = s_glob[tgt]
                    for hi_b in range(tgt + 1, width):
                        na_l, nb_l = bb_ref2.inv(acc_l), bb_ref2.inv(s_loc[hi_b])
                        _, cand_l = bb_ref2.ha(na_l, nb_l)
                        acc_l = bb_ref2.inv(cand_l)
                        na_g, nb_g = bb_global_faha.inv(acc_g), bb_global_faha.inv(s_glob[hi_b])
                        _, cand_g = bb_global_faha.ha(na_g, nb_g)
                        acc_g = bb_global_faha.inv(cand_g)
                    bb_ref2.buf(acc_l, out=onm)
                    global_wmap["maj"] = bb_global_faha.buf(acc_g, out="maj")
                else:
                    assert d >= f
                    bb_ref2.buf(s_loc[d], out=onm)
                    global_wmap[ow] = s_glob[d]
                ref2_outs.append(onm)
                lut_checked += 1

        assert lut_checked == len(b_gates) == 980, lut_checked
        lines2 = [".model m", ".inputs " + " ".join(gpc_in_names), ".outputs " + " ".join(ours2_outs)]
        for o, vs, rows in ours2_gates:
            if not vs: lines2.append(".names " + o); lines2.extend(rows)
            else: lines2.append(".names " + " ".join(vs + [o])); lines2.extend(rows)
        lines2.append(".end")
        (W / "gpc_ours.blif").write_text("\n".join(lines2) + "\n")
        bb_ref2.write(W / "gpc_ref.blif", ref2_outs)
        run_abc_cec(args.abc, W / "gpc_ours.blif", W / "gpc_ref.blif",
                    "voter.base11_gpc_cells(%d LUTs)" % lut_checked)

        # --- Piece 3: Whole-circuit stock ABC `cec -n` from global FA/HA network `base11_faha` to `base11` ---
        base11_faha_blif = W / "base11_faha.blif"
        bb_global_faha.write(base11_faha_blif, ["maj"])
        run_abc_cec(args.abc, base11_faha_blif, args.base_blif, "voter.base11_faha_vs_base11(whole_cec)", use_n=True)

        # --- Piece 4: Whole-circuit stock ABC `cec -n` from `base11` (980/11) to `fp` (980/10) ---
        run_abc_cec(args.abc, args.base_blif, args.fp_blif, "voter.base11_vs_fp10(whole_cec)", use_n=True)
        print("==> VOTER-SIZE (980 LUT-6, 10 levels) CERTIFIED END-TO-END BY STOCK ABC `cec` (4/4 PIECES)!", flush=True)
    finally:
        shutil.rmtree(W, ignore_errors=True)


if __name__ == "__main__":
    main()
