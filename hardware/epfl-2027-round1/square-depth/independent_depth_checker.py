#!/usr/bin/env python3
"""Self-contained solver-free heap polynomial + ripple-adder ABC cec verifier for multiplier-depth and square-depth."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


def parse_blif(raw):
    text = raw.decode("ascii").replace("\\\n", " ")
    inputs, outputs, tables, cur = [], [], {}, None
    for line in text.splitlines():
        t = line.split()
        if not t or t[0].startswith("#"):
            continue
        if t[0] == ".inputs":
            inputs += t[1:]
        elif t[0] == ".outputs":
            outputs += t[1:]
        elif t[0] == ".names":
            cur = t[-1]
            if cur in tables:
                raise ValueError("wire driven twice: " + cur)
            if len(t) - 2 > 6:
                raise ValueError("fan-in above 6: " + cur)
            tables[cur] = (t[1:-1], set())
        elif t[0] == ".model":
            pass
        elif t[0] == ".end":
            cur = None
        elif t[0].startswith("."):
            raise ValueError("unsupported BLIF construct " + t[0])
        else:
            ins = tables[cur][0]
            if len(ins) == 0:
                if t != ["1"]:
                    raise ValueError("constant row")
                tables[cur][1].add("")
            elif len(t) != 2 or t[1] != "1" or len(t[0]) != len(ins) or set(t[0]) - {"0", "1"}:
                raise ValueError("only complete on-set minterm rows are accepted")
            else:
                tables[cur][1].add(t[0])
    return inputs, outputs, tables


def lut_poly(ins, onset):
    k = len(ins)
    arr = [0] * (1 << k)
    for row in onset:
        arr[sum(1 << i for i, ch in enumerate(row) if ch == "1")] = 1
    for i in range(k):
        bit = 1 << i
        for r in range(1 << k):
            if r & bit:
                arr[r] -= arr[r ^ bit]
    return {frozenset(ins[i] for i in range(k) if (r >> i) & 1): c for r, c in enumerate(arr) if c}


def atom_poly(a):
    if a is None:
        return {}
    if a == 1:
        return {frozenset(): 1}
    if a.startswith("!"):
        return {frozenset(): 1, frozenset([a[1:]]): -1}
    return {frozenset([a]): 1}


class BitPoly:
    def __init__(self, mod):
        self.mod, self.terms, self.index = mod, {}, {}

    def add(self, mono, c):
        c %= self.mod
        if not c:
            return
        v = (self.terms.get(mono, 0) + c) % self.mod
        if v:
            if mono not in self.terms:
                for w in mono:
                    self.index.setdefault(w, set()).add(mono)
            self.terms[mono] = v
        elif mono in self.terms:
            del self.terms[mono]
            for w in mono:
                self.index[w].discard(mono)

    def substitute(self, wire, poly):
        for mono in list(self.index.get(wire, ())):
            c = self.terms.pop(mono)
            for w in mono:
                self.index[w].discard(mono)
            rest = mono - {wire}
            for t, k in poly.items():
                self.add(rest | t, c * k)
        self.index.pop(wire, None)


def write_blif(path, ins, outs, luts):
    L = [".model m", ".inputs " + " ".join(ins), ".outputs " + " ".join(outs)]
    for o, vs, rows in luts:
        if not rows:
            L.append(".names " + o)
            continue
        L.append(".names " + " ".join(vs + [o]))
        L += [r + " 1" if vs else "1" for r in rows]
    L.append(".end")
    open(path, "w").write("\n".join(L) + "\n")


def verify(raw, cert, abc="yosys-abc"):
    if cert.get("schema") != "colony.lut-mul-depth.v1":
        return {"ok": False, "reason": "schema"}
    if cert.get("netlist_digest") != "sha256:" + hashlib.sha256(raw).hexdigest():
        return {"ok": False, "reason": "netlist digest"}
    n, square, width = cert["n"], bool(cert["square"]), cert["width"]
    if width != 2 * n:
        return {"ok": False, "reason": "width"}
    inputs, outputs, tables = parse_blif(raw)
    oname = "asquared" if square else "f"
    if inputs != ["a[%d]" % i for i in range(n)] + ([] if square else ["b[%d]" % i for i in range(n)]) or \
            outputs != ["%s[%d]" % (oname, c) for c in range(width)]:
        return {"ok": False, "reason": "interface"}
    heap, rows = cert["heap"], cert["rows"]
    if len(set(heap)) != len(heap) or any(h not in tables for h in heap) or len(rows) != width or any(len(r) > 2 for r in rows):
        return {"ok": False, "reason": "heap or rows"}
    mod = 1 << width
    r = BitPoly(mod)
    for c, atoms in enumerate(rows):
        for a in atoms:
            for mono, k in atom_poly(a).items():
                r.add(mono, k << c)
    for name in reversed(heap):
        r.substitute(name, lut_poly(*tables[name]))
    expect = {}
    for i in range(n):
        for j in range(n):
            mono = frozenset(["a[%d]" % i, ("a[%d]" if square else "b[%d]") % j])
            expect[mono] = (expect.get(mono, 0) + (1 << (i + j))) % mod
    expect = {m: k for m, k in expect.items() if k}
    if r.terms != expect:
        return {"ok": False, "reason": "rows do not sum to the product"}
    heapset = set(heap)
    adder = [o for o in tables if o not in heapset]
    row_wires = []
    for atoms in rows:
        for a in atoms:
            if a != 1:
                w = a.lstrip("!")
                if w not in heapset and w not in inputs:
                    return {"ok": False, "reason": "row wire is not heap logic"}
                if w not in row_wires:
                    row_wires.append(w)
    for o in adder:
        for v in tables[o][0]:
            if v not in row_wires and v not in adder:
                return {"ok": False, "reason": "adder reads wire outside rows: " + v}
    safe = lambda v: re.sub(r"[\[\]]", "_", v)
    with tempfile.TemporaryDirectory(prefix="depthchk_") as tmp:
        ins = [safe(w) for w in row_wires]
        ours = [(safe(o), [safe(v) for v in tables[o][0]], sorted(tables[o][1])) for o in adder]
        write_blif(os.path.join(tmp, "ours.blif"), ins, [safe(o) for o in outputs], ours)
        ref, carry = [], None
        for c, atoms in enumerate(rows):
            vs = [a.lstrip("!") for a in atoms if a != 1]
            allv = [safe(v) for v in vs] + ([carry] if carry else [])
            srows, crows = [], []
            for bits in range(1 << len(allv)):
                env = {v: (bits >> t) & 1 for t, v in enumerate(allv)}
                tot = (env[carry] if carry else 0)
                for a in atoms:
                    tot += 1 if a == 1 else (1 - env[safe(a[1:])] if a.startswith("!") else env[safe(a)])
                key = "".join("1" if env[v] else "0" for v in allv)
                if tot & 1:
                    srows.append(key)
                if tot >> 1:
                    crows.append(key)
            ref.append((safe(outputs[c]), allv, srows))
            nc = "rc%d" % c
            ref.append((nc, allv, crows))
            carry = nc
        write_blif(os.path.join(tmp, "ref.blif"), ins, [safe(o) for o in outputs], ref)
        p = subprocess.run([abc, "-c", "cec -n %s/ours.blif %s/ref.blif" % (tmp, tmp)], capture_output=True, text=True, timeout=300)
        if "Networks are equivalent" not in p.stdout:
            return {"ok": False, "reason": "adder not proved equal to ripple adder"}
    lev = {v: 0 for v in inputs}
    for o, (vs, _) in tables.items():
        if any(v not in lev for v in vs):
            return {"ok": False, "reason": "netlist order"}
        lev[o] = 1 + max([lev[v] for v in vs] + [0])
    if len(tables) != cert["lut_count"] or max(lev.values()) != cert["levels"]:
        return {"ok": False, "reason": "declared cost differs"}
    return {
        "levels": max(lev.values()),
        "lut_count": len(tables),
        "n": n,
        "netlist_digest": cert["netlist_digest"],
        "ok": True,
        "proof": "heap polynomial identity mod 2^width from the netlist + ABC cec of the final adder against a ripple adder",
        "square": square,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--netlist", type=Path, required=True)
    p.add_argument("--derivation", type=Path, required=True)
    p.add_argument("--abc", default=os.environ.get("ABC", "yosys-abc"))
    a = p.parse_args()
    res = verify(a.netlist.read_bytes(), json.loads(a.derivation.read_text()), a.abc)
    print(json.dumps(res, sort_keys=True))
    raise SystemExit(0 if res["ok"] else 1)
