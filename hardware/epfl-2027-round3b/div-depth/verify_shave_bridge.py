#!/usr/bin/env python3
"""100% simulation-free, stdlib-only stock-ABC inductive patch-chain verifier (`base == whole_fp`).

Verifies a multi-pass whole-netlist shave chain `base = N_0 -> N_1 -> ... -> N_T == shaved` stored in `shave_chain.json.gz`:
  1. Parses `base` (`N_0`) and `shaved` (`target`) with a polarity-honouring, wildcard-expanding, fail-closed BLIF `.names`
     parser (`fanin <= 6`, exact PI/PO match, DAG acyclicity, zero undriven wires, and `live_luts == total_luts` on `shaved`).
  2. For each step `t = 1 .. T` in `shave_chain.json.gz`:
     - Reconstructs `N_t` from `N_{t-1}` by deleting `del_wires` and setting `set_gates`, validating `fanin <= 6`, valid covers,
       and full DAG acyclicity on `N_t`.
     - Verifies `0 <= stop_upto <= k` for every cut `k` in step `t` (preventing cyclic cut assumptions by strong induction).
     - Packs `ctx_depth == 0` cuts (each stopping strictly at `cuts[0 .. stop_upto_k - 1]` with `stop_upto_k <= k`) into fast
       multi-output batches and `ctx_depth > 0` cuts (sharing depth-`ctx_depth` `N_{t-1}` context cones) into batches by
       `(stop_upto, ctx_depth)`, proves every batch and all primary outputs of `N_{t-1} == N_t` via stock Berkeley ABC `cec`,
       and asserts `100%` LUT coverage of `N_t`!
  3. After step `T`, asserts **exact gate-by-gate and truth-table identity** between reconstructed `N_T` and the target `shaved` BLIF!
"""
import argparse, gzip, hashlib, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path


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
        if not t:
            continue
        if t[0] == ".inputs":
            flush(); inputs += t[1:]
        elif t[0] == ".outputs":
            flush(); outputs += t[1:]
        elif t[0] == ".names":
            flush()
            if len(t) < 2:
                raise ValueError("malformed .names directive")
            cur = t[-1]
            cur_ins = t[1:-1]
            assert cur not in tables and len(cur_ins) <= 6
            cur_rows = []
        elif t[0] in (".model", ".end"):
            flush()
        elif t[0].startswith("."):
            raise ValueError(t[0])
        else:
            if cur is None:
                raise ValueError(f"cover row outside .names block: {line!r}")
            if len(cur_ins) == 0:
                if len(t) != 1:
                    raise ValueError(f"BLIF LUT {cur}: malformed constant row {t!r}")
                cur_rows.append(("", t[0]))
            else:
                if len(t) != 2:
                    raise ValueError(f"BLIF LUT {cur}: malformed cover row {t!r}")
                cur_rows.append((t[0], t[1]))
    flush()
    return inputs, outputs, tables


def validate_dag(ins, outs, gmap, label: str):
    in_set = set(ins)
    assert len(in_set) == len(ins), f"{label}: duplicate PI"
    for w, (vs, _) in gmap.items():
        assert w not in in_set and len(vs) <= 6, f"{label}: invalid LUT {w}"
    sys.setrecursionlimit(max(100000, len(gmap) * 4 + 1000))
    lvl = {w: 0 for w in ins}
    visiting = set()
    live = set()
    def dfs(w, mark_live=False):
        if w in in_set:
            return 0
        if w in visiting:
            raise ValueError(f"{label}: cycle at {w}")
        if w not in gmap:
            raise ValueError(f"{label}: undriven wire {w}")
        if mark_live and w not in live:
            live.add(w)
            for u in gmap[w][0]:
                dfs(u, True)
        if w in lvl:
            return lvl[w]
        visiting.add(w)
        vs = gmap[w][0]
        d = (1 + max(dfs(u, False) for u in vs)) if vs else 0
        visiting.remove(w)
        lvl[w] = d
        return d
    for o in outs:
        dfs(o, True)
    for w in gmap:
        dfs(w, False)
    return live, max((lvl[o] for o in outs), default=0)


def tables_to_canon(tables: dict):
    canon = {}
    for w, (vs, ons) in tables.items():
        if not ons:
            canon[w] = (list(vs), [])
        elif not vs:
            canon[w] = ([], ["1"])
        else:
            canon[w] = (list(vs), [r + " 1" for r in sorted(ons)])
    return canon


def build_cut_classes(cuts, gmap_cur, gmap_next, default_ctx: int):
    """Validates strong-induction cut list and builds equivalence-class lookup tables:
      - `u_info[u] = (cls, pol_u, def_k)` (`val_cur(u) == val_cur(cls_rep_u[cls]) ^ pol_u`, proved at cut `def_k`)
      - `v_info[v] = (cls, pol_v, def_k)` (`val_next(v) == val_cur(cls_rep_u[cls]) ^ pol_v`, proved at cut `def_k`)
      - `cls_rep_u[cls] = u_rep` (`defined at cut cls`, `pol_u == 0`)
    At least one endpoint (`u` or `v`) of every cut `k` must be newly introduced so classes never merge or cycle.
    """
    u_info = {}
    v_info = {}
    cls_rep_u = {}
    for k, c in enumerate(cuts):
        u, v, inv, stop_u = c[0], c[1], c[2], int(c[3])
        c_ctx = int(c[4]) if len(c) == 5 else default_ctx
        assert u in gmap_cur and v in gmap_next and inv in (0, 1), f"Invalid cut {k}: {c}"
        assert 0 <= stop_u <= k and 0 <= c_ctx <= 20, f"Invalid bounds on cut {k}: {c}"
        u_seen = u in u_info
        v_seen = v in v_info
        assert not (u_seen and v_seen), f"Cut {k} redundantly links already-assigned {u} and {v}"
        if not u_seen and not v_seen:
            cls_rep_u[k] = u
            u_info[u] = (k, 0, k)
            v_info[v] = (k, inv, k)
        elif u_seen:
            cls, pu, _ = u_info[u]
            v_info[v] = (cls, pu ^ inv, k)
        else:
            cls, pv, _ = v_info[v]
            u_info[u] = (cls, pv ^ inv, k)
    return u_info, v_info, cls_rep_u


def emit_miter_ctx0_multi(W: Path, tag: str, ins, cuts, u_info, v_info, batch_targets, gmap_b, gmap_s, covered_s: set):
    """Fast `ctx_depth == 0` miter supporting per-target `stop_upto_t <= k` in a single batch!"""
    pi_map = {w: f"pi_{i}" for i, w in enumerate(ins)}
    for t_item in batch_targets:
        if t_item[0] == "cut":
            st_u = int(cuts[t_item[1]][3])
            assert 0 <= st_u <= t_item[1], f"Non-inductive stop_upto {st_u} at cut {t_item[1]}"

    touched_pis = set()
    touched_cls = set()

    def build_side(is_shaved):
        gmap = gmap_s if is_shaved else gmap_b
        info_map = v_info if is_shaved else u_info
        gates_out = []
        inv_wire = {}
        gid = 0
        out_names = []
        shared_m_by_st = {}
        for t_item in batch_targets:
            if t_item[0] == "cut":
                k = t_item[1]
                st_u = int(cuts[k][3])
                root_w = cuts[k][1] if is_shaved else cuts[k][0]
                out_pol_inv = cuts[k][2] if is_shaved else 0
                onm = f"ocut_{k}"
            else:
                _, o_idx, o_name = t_item
                st_u = len(cuts)
                root_w = o_name
                out_pol_inv = 0
                onm = f"opo_{o_idx}"

            local_m = shared_m_by_st.setdefault(st_u, {})
            def exp(w):
                nonlocal gid
                if w in pi_map:
                    touched_pis.add(w)
                    return pi_map[w]
                inf = info_map.get(w)
                if inf is not None and inf[2] < st_u:
                    cls, pol, _ = inf
                    touched_cls.add(cls)
                    if pol:
                        if cls not in inv_wire:
                            inm = f"cinv_{cls}"
                            gates_out.append((inm, [f"ct_{cls}"], ["0 1"]))
                            inv_wire[cls] = inm
                        return inv_wire[cls]
                    return f"ct_{cls}"
                if w in local_m:
                    return local_m[w]
                if is_shaved:
                    covered_s.add(w)
                vs, rows = gmap[w]
                m_vs = [exp(u) for u in vs]
                gid += 1
                gn = f"g_{gid}"
                gates_out.append((gn, m_vs, rows))
                local_m[w] = gn
                return gn

            if t_item[0] == "cut":
                if is_shaved:
                    covered_s.add(root_w)
                rvs, rrows = gmap[root_w]
                rm_vs = [exp(u) for u in rvs]
                gid += 1
                rw = f"g_{gid}"
                gates_out.append((rw, rm_vs, rrows))
            else:
                rw = exp(root_w)
            gates_out.append((onm, [rw], ["0 1" if out_pol_inv else "1 1"]))
            out_names.append(onm)

        return gates_out, out_names

    gates_b, outs_b = build_side(False)
    gates_s, outs_s = build_side(True)
    p_names = [pi_map[w] for w in ins if w in touched_pis] + [f"ct_{cls}" for cls in sorted(touched_cls)]
    if not p_names:
        p_names = [pi_map[ins[0]]]

    paths = []
    for side_nm, gates in (("base", gates_b), ("shaved", gates_s)):
        lines = [".model m", ".inputs " + " ".join(p_names), ".outputs " + " ".join(outs_b)]
        for o, vs, rows in gates:
            if not vs:
                lines.append(".names " + o); lines.extend(rows)
            else:
                lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end")
        fp = W / f"{tag}_{side_nm}.blif"
        fp.write_text("\n".join(lines) + "\n")
        paths.append(fp)
    return paths[0], paths[1]


def emit_miter_pair_ctx(W: Path, tag: str, ins, cuts, u_info, v_info, cls_rep_u, stop_upto: int, batch_targets, gmap_b, gmap_s, ctx_depth: int, covered_s: set):
    if ctx_depth == 0:
        return emit_miter_ctx0_multi(W, tag, ins, cuts, u_info, v_info, batch_targets, gmap_b, gmap_s, covered_s)

    pi_map = {w: f"pi_{i}" for i, w in enumerate(ins)}
    touched_cls = set()
    touched_pis = set()
    vis_b, vis_s = set(), set()
    def scan_b(w):
        if w in pi_map: touched_pis.add(w); return
        inf = u_info.get(w)
        if inf is not None and inf[2] < stop_upto:
            touched_cls.add(inf[0]); return
        if w in vis_b: return
        vis_b.add(w)
        for u in gmap_b[w][0]: scan_b(u)
    def scan_s(w):
        if w in pi_map: touched_pis.add(w); return
        inf = v_info.get(w)
        if inf is not None and inf[2] < stop_upto:
            touched_cls.add(inf[0]); return
        if w in vis_s: return
        vis_s.add(w)
        for u in gmap_s[w][0]: scan_s(u)

    for t_item in batch_targets:
        if t_item[0] == "cut":
            k = t_item[1]
            assert 0 <= stop_upto <= k, f"Invalid stop_upto {stop_upto} for cut {k}"
            for u in gmap_b[cuts[k][0]][0]: scan_b(u)
            for u in gmap_s[cuts[k][1]][0]: scan_s(u)
        else:
            assert stop_upto <= len(cuts)
            scan_b(t_item[2]); scan_s(t_item[2])

    dist = {}
    frontier = [cls_rep_u[cls] for cls in sorted(touched_cls)]
    for w in frontier:
        dist[w] = 0
    q_idx = 0
    while q_idx < len(frontier):
        w = frontier[q_idx]; q_idx += 1
        d = dist[w]
        if d >= ctx_depth or w in pi_map:
            continue
        for u in gmap_b[w][0]:
            if u not in dist:
                dist[u] = d + 1
                frontier.append(u)

    aux_pis = []
    ctx_map = {}
    ctx_gates = []
    cg_id = 0

    def build_ctx(w):
        nonlocal cg_id
        if w in pi_map:
            touched_pis.add(w)
            return pi_map[w]
        if w in ctx_map:
            return ctx_map[w]
        if dist.get(w, ctx_depth) >= ctx_depth:
            anm = f"aux_{len(aux_pis)}"
            aux_pis.append(anm)
            ctx_map[w] = anm
            return anm
        vs, rows = gmap_b[w]
        m_vs = [build_ctx(u) for u in vs]
        cg_id += 1
        cnm = f"cg_{cg_id}"
        ctx_gates.append((cnm, m_vs, rows))
        ctx_map[w] = cnm
        return cnm

    cut_sig_b = {cls: build_ctx(cls_rep_u[cls]) for cls in sorted(touched_cls)}
    p_names = [pi_map[w] for w in ins if w in touched_pis] + aux_pis
    if not p_names:
        p_names = [pi_map[ins[0]]]

    def build_side(is_shaved):
        gmap = gmap_s if is_shaved else gmap_b
        info_map = v_info if is_shaved else u_info
        gates_out = list(ctx_gates)
        inv_wire = {}
        gid = 0
        local_m = {}
        def exp(w):
            nonlocal gid
            if w in pi_map:
                return pi_map[w]
            inf = info_map.get(w)
            if inf is not None and inf[2] < stop_upto:
                cls, pol, _ = inf
                c_sig = cut_sig_b[cls]
                if pol:
                    if cls not in inv_wire:
                        inm = f"cinv_{cls}"
                        gates_out.append((inm, [c_sig], ["0 1"]))
                        inv_wire[cls] = inm
                    return inv_wire[cls]
                return c_sig
            if w in local_m:
                return local_m[w]
            if is_shaved:
                covered_s.add(w)
            vs, rows = gmap[w]
            m_vs = [exp(u) for u in vs]
            gid += 1
            gn = f"g_{gid}"
            gates_out.append((gn, m_vs, rows))
            local_m[w] = gn
            return gn

        out_names = []
        for t_item in batch_targets:
            if t_item[0] == "cut":
                k = t_item[1]
                u_b, v_s, inv_k = cuts[k][0], cuts[k][1], cuts[k][2]
                root_w = v_s if is_shaved else u_b
                out_pol_inv = inv_k if is_shaved else 0
                onm = f"ocut_{k}"
            else:
                _, o_idx, o_name = t_item
                root_w = o_name
                out_pol_inv = 0
                onm = f"opo_{o_idx}"
            if t_item[0] == "cut":
                if is_shaved:
                    covered_s.add(root_w)
                rvs, rrows = gmap[root_w]
                rm_vs = [exp(u) for u in rvs]
                gid += 1
                rw = f"g_{gid}"
                gates_out.append((rw, rm_vs, rrows))
            else:
                rw = exp(root_w)
            gates_out.append((onm, [rw], ["0 1" if out_pol_inv else "1 1"]))
            out_names.append(onm)

        lines = [".model m", ".inputs " + " ".join(p_names), ".outputs " + " ".join(out_names)]
        for o, vs, rows in gates_out:
            if not vs:
                lines.append(".names " + o); lines.extend(rows)
            else:
                lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end")
        fpath = W / f"{tag}_{'shaved' if is_shaved else 'base'}.blif"
        fpath.write_text("\n".join(lines) + "\n")
        return fpath

    return build_side(False), build_side(True)


def main():
    ap = argparse.ArgumentParser(description="Pure stock-ABC inductive patch-chain verifier (base == whole_fp).")
    ap.add_argument("--base", type=Path, required=True, help="Certified base .blif or .blif.gz")
    ap.add_argument("--shaved", type=Path, required=True, help="Whole-netlist-shaved .blif or .blif.gz")
    ap.add_argument("--chain", type=Path, required=True, help="shave_chain.json or shave_chain.json.gz")
    ap.add_argument("--abc", default=os.environ.get("ABC", "abc"), help="Path to stock Berkeley ABC binary")
    ap.add_argument("--batch-size", type=int, default=1500)
    ap.add_argument("--out-summary", type=Path, default=None)
    args = ap.parse_args()

    t0 = time.time()
    fb_raw = args.base.read_bytes()
    bsha_b = hashlib.sha256(gzip.decompress(fb_raw) if fb_raw[:2] == b"\x1f\x8b" else fb_raw).hexdigest()
    ins_b, outs_b, tbl_b = parse_blif(gzip.decompress(fb_raw) if fb_raw[:2] == b"\x1f\x8b" else fb_raw)
    gmap_cur = tables_to_canon(tbl_b)
    live_b, lv_b = validate_dag(ins_b, outs_b, gmap_cur, "base")

    fs_raw = args.shaved.read_bytes()
    fsha_s = hashlib.sha256(fs_raw).hexdigest()
    raw_s = gzip.decompress(fs_raw) if fs_raw[:2] == b"\x1f\x8b" else fs_raw
    bsha_s = hashlib.sha256(raw_s).hexdigest()
    ins_s, outs_s, tbl_s = parse_blif(raw_s)
    assert (ins_b, outs_b) == (ins_s, outs_s), "PI/PO interface mismatch between base and shaved"
    gmap_target = tables_to_canon(tbl_s)
    live_s, lv_s = validate_dag(ins_s, outs_s, gmap_target, "shaved")
    assert len(live_s) == len(gmap_target), f"Shaved netlist has dead LUTs: {len(live_s)} != {len(gmap_target)}"

    c_raw = args.chain.read_bytes()
    meta = json.loads((gzip.decompress(c_raw) if c_raw[:2] == b"\x1f\x8b" else c_raw).decode("utf-8"))
    assert meta.get("schema") == "shave-patch-chain-v1", f"Unexpected schema {meta.get('schema')!r}"
    steps = meta["steps"]
    assert isinstance(steps, list) and len(steps) == meta["step_count"] and len(steps) >= 1

    print(f"Shave patch-chain: base={len(gmap_cur)}L/{lv_b}lev ({bsha_b[:16]}) -> target={len(gmap_target)}L/{lv_s}lev ({bsha_s[:16]}), steps={len(steps)}", flush=True)

    W = Path(tempfile.mkdtemp(prefix="verify_chain_"))
    pieces = []
    try:
        for si, st in enumerate(steps):
            lbl = st["label"]
            gmap_next = dict(gmap_cur)
            for dw in st["del_wires"]:
                assert dw in gmap_next, f"Step {si} ({lbl}): del_wire {dw} missing"
                del gmap_next[dw]
            for w, vs, raw_r in st["set_gates"]:
                assert len(vs) <= 6, f"Step {si} ({lbl}): fanin > 6 on {w}"
                rr = [("", r) if len(vs) == 0 else tuple(r.split()) for r in raw_r]
                ons = _expand_blif_cover(len(vs), rr, w)
                if not ons:
                    gmap_next[w] = (list(vs), [])
                elif not vs:
                    gmap_next[w] = ([], ["1"])
                else:
                    gmap_next[w] = (list(vs), [r + " 1" for r in sorted(ons)])
            live_n, lv_n = validate_dag(ins_b, outs_b, gmap_next, f"step_{si}:{lbl}")
            assert len(live_n) == len(gmap_next), f"Step {si} ({lbl}): dead LUTs in intermediate netlist"

            cuts = st["cuts"]
            default_ctx = int(st.get("ctx_depth", 0))
            po_ctx = int(st.get("po_ctx_depth", 0))
            u_info, v_info, cls_rep_u = build_cut_classes(cuts, gmap_cur, gmap_next, default_ctx)

            # Group `ctx == 0` cuts together up to `batch_size` regardless of `stop_u`!
            # Group `ctx > 0` cuts by `(stop_u, ctx)` up to `300`.
            batches = []
            cur_key = None
            cur_list = []
            for k, c in enumerate(cuts):
                c_ctx = int(c[4]) if len(c) == 5 else default_ctx
                st_u = int(c[3])
                key = ("ctx0", 0) if c_ctx == 0 else (st_u, c_ctx)
                cap = args.batch_size if c_ctx == 0 else 300
                if key != cur_key or len(cur_list) >= cap:
                    if cur_list:
                        batches.append((0 if cur_key[0] == "ctx0" else cur_key[0], cur_key[1], cur_list))
                    cur_key = key
                    cur_list = [("cut", k)]
                else:
                    cur_list.append(("cut", k))
            if cur_list:
                batches.append((0 if cur_key[0] == "ctx0" else cur_key[0], cur_key[1], cur_list))
            batches.append((len(cuts), po_ctx, [("po", i, o) for i, o in enumerate(outs_b)]))

            covered_n = set()
            step_abc = 0.0
            for bi, (st_u, cdepth, sub_t) in enumerate(batches):
                if not sub_t:
                    continue
                fb, fs = emit_miter_pair_ctx(W, f"s{si}_b{bi}", ins_b, cuts, u_info, v_info, cls_rep_u, st_u, sub_t, gmap_cur, gmap_next, cdepth, covered_n)
                ts = time.time()
                p = subprocess.run([args.abc, "-c", f"cec {fb} {fs}"], capture_output=True, text=True, timeout=240)
                dt = round(time.time() - ts, 3)
                fb.unlink(missing_ok=True)
                fs.unlink(missing_ok=True)
                step_abc += dt
                out = (p.stdout + p.stderr).strip()
                eq = (p.returncode == 0) and ("Networks are equivalent" in out)
                if not eq:
                    raise SystemExit(f"FAIL: step {si} ({lbl}) piece {bi} NOT EQUIVALENT:\n{out[-600:]}")
                pieces.append({"step": si, "label": lbl, "piece": bi, "outputs": len(sub_t), "eq": True, "seconds": dt})

            assert covered_n == set(gmap_next), f"Step {si} ({lbl}): uncovered LUTs {len(set(gmap_next) - covered_n)}"
            print(f"  [step {si+1}/{len(steps)} {lbl}: {len(gmap_cur)}L -> {len(gmap_next)}L/{lv_n}lev] {len(batches)} pieces, {len(cuts)} cuts, abc={step_abc:.2f}s PASS", flush=True)
            gmap_cur = gmap_next

        assert set(gmap_cur.keys()) == set(gmap_target.keys()), "Final wire set mismatch vs shaved"
        for w in gmap_target:
            if gmap_cur[w] != gmap_target[w]:
                raise AssertionError(f"Final LUT {w} differs from target shaved BLIF!")

        abc_tot = round(sum(x["seconds"] for x in pieces), 3)
        wall_tot = round(time.time() - t0, 3)
        print(f"=== SHAVE PATCH-CHAIN PASSED: {len(pieces)}/{len(pieces)} pieces across {len(steps)} steps, final={len(gmap_target)}L/{lv_s}lev EXACT MATCH, abc={abc_tot}s, wall={wall_tot}s ===", flush=True)
        if args.out_summary:
            args.out_summary.write_text(json.dumps({
                "base_blif_sha256": bsha_b, "shaved_blif_sha256": bsha_s,
                "shaved_file_sha256": fsha_s, "base_luts": len(tbl_b), "base_lev": lv_b,
                "shaved_luts": len(gmap_target), "shaved_lev": lv_s,
                "steps": len(steps), "closed": len(pieces), "total": len(pieces),
                "abc_seconds": abc_tot, "wall_seconds": wall_tot,
            }, indent=2) + "\n")
    finally:
        shutil.rmtree(W, ignore_errors=True)


if __name__ == "__main__":
    main()
