#!/usr/bin/env python3
"""Stock-ABC cec bridge proving lsils/benchmarks@master arithmetic/{div,sqrt}.aig
equals the textbook 64-bit restoring {divider,isqrt} reference circuit."""
import argparse, hashlib, json, subprocess, tempfile, time
from pathlib import Path

class BlifBuilder:
    def __init__(self, inputs):
        self.inputs = list(inputs); self.gates = []; self.cnt = 0
    def fresh(self, pfx="t"): self.cnt += 1; return f"{pfx}_{self.cnt}"
    def const(self, v):
        w = self.fresh("c"); self.gates.append((w, [], ["1"] if v else [])); return w
    def buf(self, a, out=None):
        w = out or self.fresh("b"); self.gates.append((w, [a], ["1 1"])); return w
    def inv(self, a, out=None):
        w = out or self.fresh("n"); self.gates.append((w, [a], ["0 1"])); return w
    def xor2(self, a, b, out=None):
        w = out or self.fresh("x"); self.gates.append((w, [a, b], ["10 1", "01 1"])); return w
    def mux(self, s, t, f, out=None):
        w = out or self.fresh("m"); self.gates.append((w, [s, t, f], ["11- 1", "0-1 1"])); return w
    def sub_with_borrow(self, A, B):
        D = []; brw = None
        for a, b in zip(A, B):
            if brw is None:
                d = self.xor2(a, b); bo = self.fresh("bo")
                self.gates.append((bo, [a, b], ["01 1"]))
            else:
                d = self.fresh("sd"); bo = self.fresh("sbo")
                self.gates.append((d, [a, b, brw], ["100 1", "010 1", "001 1", "111 1"]))
                self.gates.append((bo, [a, b, brw], ["01- 1", "0-1 1", "-11 1"]))
            D.append(d); brw = bo
        return D, brw
    def write(self, path, outputs):
        lines = [".model m", ".inputs " + " ".join(self.inputs), ".outputs " + " ".join(outputs)]
        for o, vs, rows in self.gates:
            if not rows: lines.append(".names " + o)
            else: lines.append(".names " + " ".join(vs + [o])); lines.extend(rows)
        lines.append(".end")
        Path(path).write_text("\n".join(lines) + "\n")

def build_div_ref(out_path: Path):
    A = [f"a[{i}]" for i in range(64)]; B = [f"b[{i}]" for i in range(64)]
    bb = BlifBuilder(A + B); c0 = bb.const(0)
    rem = [c0] * 64
    for step in range(64):
        i = 63 - step
        cur = [A[i]] + rem
        D, brw = bb.sub_with_borrow(cur, B + [c0])
        bb.inv(brw, out=f"quotient[{i}]")
        rem = [bb.mux(brw, cur[k], D[k]) for k in range(64)]
    for k in range(64): bb.buf(rem[k], out=f"remainder[{k}]")
    bb.write(out_path, [f"quotient[{i}]" for i in range(64)] + [f"remainder[{i}]" for i in range(64)])

def build_sqrt_ref(out_path: Path):
    A128 = [f"a[{i}]" for i in range(128)]
    bb = BlifBuilder(A128); c0 = bb.const(0); c1 = bb.const(1)
    rem = []; Q = []
    for step in range(64):
        i = 63 - step
        cur = [A128[2*i], A128[2*i+1]] + rem
        trial = [c1, c0] + list(reversed(Q))
        w = max(len(cur), len(trial))
        cur_p = cur + [c0] * (w - len(cur))
        tri_p = trial + [c0] * (w - len(trial))
        D, brw = bb.sub_with_borrow(cur_p, tri_p)
        Q.append(bb.inv(brw, out=f"asqrt[{i}]"))
        rem = [bb.mux(brw, cur_p[k], D[k]) for k in range(min(w, step + 2))]
    bb.write(out_path, [f"asqrt[{i}]" for i in range(64)])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["div", "sqrt"], required=True)
    ap.add_argument("--aig", required=True, help="Path to original EPFL div.aig or sqrt.aig")
    ap.add_argument("--abc", default="abc", help="Path to stock Berkeley ABC binary")
    ap.add_argument("--out", default=None, help="Optional JSON summary output path")
    args = ap.parse_args()
    aig = Path(args.aig).resolve()
    sha = hashlib.sha256(aig.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="epfl_orig_") as td:
        ref = Path(td) / f"{args.kind}_ref.blif"
        (build_div_ref if args.kind == "div" else build_sqrt_ref)(ref)
        t0 = time.time()
        try:
            p = subprocess.run([args.abc, "-c", f"cec {aig} {ref}"], capture_output=True, text=True, timeout=300)
            dt = time.time() - t0
            out = (p.stdout + p.stderr).strip()
            eq = (p.returncode == 0) and ("Networks are equivalent" in out)
        except subprocess.TimeoutExpired:
            dt = time.time() - t0
            out = "TIMEOUT"
            eq = False
        tail = " | ".join(out.splitlines()[-2:]) if out else ""
        print(f"[{args.kind}.aig vs {args.kind}_ref] sha256={sha} eq={eq} time={dt:.2f}s :: {tail}", flush=True)
        if args.out:
            Path(args.out).write_text(json.dumps({
                "kind": args.kind, "aig_sha256": sha, "eq": eq, "seconds": round(dt, 3), "abc_out": tail
            }, indent=2) + "\n")
        if not eq: raise SystemExit(1)

if __name__ == "__main__":
    main()
