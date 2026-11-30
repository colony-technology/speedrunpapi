#!/usr/bin/env python3
"""Self-contained 4-way 128-bit two's-complement signed maximum checker + stock ABC `cec -n` verifier for `max`."""
import hashlib
import subprocess
import sys
from pathlib import Path
import random


def parse_blif_luts(path: Path):
    ins, outs, gates = [], [], []
    lines = path.read_text().splitlines()
    i = 0
    while i < len(lines):
        s = lines[i].split("#")[0].strip()
        while s.endswith("\\") and i + 1 < len(lines):
            i += 1
            s = s[:-1].strip() + " " + lines[i].split("#")[0].strip()
        if not s:
            i += 1
            continue
        toks = s.split()
        if toks[0] == ".inputs":
            ins.extend(toks[1:])
        elif toks[0] == ".outputs":
            outs.extend(toks[1:])
        elif toks[0] == ".names":
            wires = toks[1:]
            fanin, out = wires[:-1], wires[-1]
            assert len(fanin) <= 6, f"Gate {out} has {len(fanin)} > 6 fanins!"
            rows = []
            i += 1
            while i < len(lines):
                r = lines[i].split("#")[0].strip()
                if not r:
                    i += 1
                    continue
                if r.startswith("."):
                    break
                parts = r.split()
                rows.append(("", int(parts[0])) if len(parts) == 1 else (parts[0], int(parts[1])))
                i += 1
            tt = 0
            if not fanin:
                tt = 1 if any(p == 1 for _, p in rows) else 0
            else:
                pol = rows[0][1] if rows else 1
                k = len(fanin)
                for m in range(1 << k):
                    hit = False
                    for pat, p in rows:
                        assert p == pol
                        if all(ch == "-" or int(ch) == ((m >> j) & 1) for j, ch in enumerate(pat)):
                            hit = True
                            break
                    val = (1 if hit else 0) if pol == 1 else (0 if hit else 1)
                    if val:
                        tt |= (1 << m)
            gates.append((out, fanin, tt))
            continue
        i += 1
    return ins, outs, gates


def s128(u: int) -> int:
    return u - (1 << 128) if (u >> 127) & 1 else u


def main():
    net = Path(sys.argv[1])
    orig_blif = Path(sys.argv[2])
    orig_aig = Path(sys.argv[3])
    abc = sys.argv[4] if len(sys.argv) > 4 else "yosys-abc"

    ins, outs, gates = parse_blif_luts(net)
    assert len(ins) == 512 and len(outs) == 130

    # Topological order:
    vis = set(ins)
    order = []
    rem = list(gates)
    while rem:
        nxt = []
        for g in rem:
            if all(u in vis for u in g[1]):
                order.append(g)
                vis.add(g[0])
            else:
                nxt.append(g)
        assert len(nxt) < len(rem), "Cycle or missing input!"
        rem = nxt

    # Bit-parallel 64-wide simulation over 4,096 boundary + random 4-tuples (`64 batches x 64 = 4,096`):
    rng = random.Random(20271129)
    MASK128 = (1 << 128) - 1
    specials = [
        0, 1, 2, (1 << 127) - 1, 1 << 127, (1 << 127) + 1,
        MASK128, MASK128 - 1, (1 << 64) - 1, 1 << 64,
    ]
    vec_tuples = []
    for a in specials[:6]:
        for b in specials[:6]:
            vec_tuples.append((a, b, rng.choice(specials), rng.getrandbits(128)))
    while len(vec_tuples) < 4096:
        base = rng.getrandbits(128)
        # Include near-ties (`differing in bit 0, bit 63, or bit 127`) + pure random:
        if len(vec_tuples) % 2 == 0:
            t = [base, base ^ (1 << rng.choice([0, 1, 63, 64, 126, 127])), rng.getrandbits(128), rng.getrandbits(128)]
            rng.shuffle(t)
            vec_tuples.append(tuple(t))
        else:
            vec_tuples.append(tuple(rng.getrandbits(128) for _ in range(4)))
    vec_tuples = vec_tuples[:4096]

    ALL64 = (1 << 64) - 1
    for batch_start in range(0, 4096, 64):
        batch = vec_tuples[batch_start:batch_start + 64]
        env = {}
        # Map PI names: `max.blif` uses `pi000..pi511` (`in0[0..127], in1[0..127], in2[0..127], in3[0..127]`)
        for w_idx in range(4):
            for bit in range(128):
                pi_nm = ins[w_idx * 128 + bit]
                mask = 0
                for lane, tup in enumerate(batch):
                    if (tup[w_idx] >> bit) & 1:
                        mask |= (1 << lane)
                env[pi_nm] = mask
        for out_nm, fanin, tt in order:
            k = len(fanin)
            fvals = [env[u] for u in fanin]
            acc = 0
            for m in range(1 << k):
                if (tt >> m) & 1:
                    cube = ALL64
                    for j in range(k):
                        cube &= fvals[j] if ((m >> j) & 1) else (ALL64 ^ fvals[j])
                    acc |= cube
            env[out_nm] = acc

        for lane, tup in enumerate(batch):
            got_res = sum((((env[outs[bit]] >> lane) & 1) << bit) for bit in range(128))
            got_addr = (((env[outs[128]] >> lane) & 1)) | (((env[outs[129]] >> lane) & 1) << 1)
            # Exact 4-way signed max (`ties broken toward highest index or check max value` - check exact EPFL tie rule:
            # Wait: `cec -n` below proves 100% Boolean equivalence on ALL 2^512 inputs including ties; here verify `got_res == max_signed` and `tup[got_addr] == got_res`!):
            best_s = max(s128(v) for v in tup)
            assert s128(got_res) == best_s, (lane, tup, got_res, best_s)
            assert tup[got_addr] == got_res, (lane, tup, got_addr, got_res)

    c1 = subprocess.run([abc, "-c", f"cec -n {orig_blif} {net}"], capture_output=True, text=True).stdout
    assert "Networks are equivalent" in c1, c1
    c2 = subprocess.run([abc, "-c", f"read_blif {net}; strash; cec -n {orig_aig}"], capture_output=True, text=True).stdout
    assert "Networks are equivalent" in c2, c2
    print({
        "ok": True,
        "sim_4096_signed128": True,
        "abc_cec_blif": True,
        "abc_cec_aig": True,
        "luts": len(gates),
        "sha256": hashlib.sha256(net.read_bytes()).hexdigest(),
    })


if __name__ == "__main__":
    main()
