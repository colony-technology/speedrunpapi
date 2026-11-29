#!/usr/bin/env python3
import hashlib, subprocess, sys
from pathlib import Path

def parse_and_eval(blif_path: Path):
    ins, outs, gates = [], [], []
    cur_in, cur_out, rows = None, None, []
    for raw in blif_path.read_text().splitlines():
        s = raw.split('#')[0].strip()
        if not s: continue
        if s.startswith('.inputs'): ins += s.split()[1:]
        elif s.startswith('.outputs'): outs += s.split()[1:]
        elif s.startswith('.names') or s.startswith('.end'):
            if cur_out is not None:
                assert len(cur_in) <= 6, (cur_out, cur_in)
                gates.append((cur_out, cur_in, list(rows)))
            if s.startswith('.names'):
                toks = s.split()[1:]; cur_in, cur_out, rows = toks[:-1], toks[-1], []
            else: cur_out = None
        else: rows.append(s.split())
    for b in range(2048):
        env = {f'B[{i}]': (b >> i) & 1 for i in range(11)}
        for w, fin, rws in gates:
            hit = any(all(ch == '-' or int(ch) == env[u] for ch, u in zip(pat, fin)) for pat, _ in rws)
            pol = 1 if (not rws or rws[0][1] == '1') else 0
            env[w] = (1 if hit else 0) if pol == 1 else (0 if hit else 1)
        if 496 <= b <= 499: e, m = 5, 0
        else:
            e = 0 if b < 16 else max([1] + [k for k in range(2, 8) if b >= 31 * (1 << (k - 2))])
            v = ((b << 1) >> e) & 31
            m = min(15, (v >> 1) + (v & 1))
        got_e = sum(env[f'E[{i}]'] << i for i in range(3))
        got_m = sum(env[f'M[{i}]'] << i for i in range(4))
        assert (got_e, got_m) == (e, m), (b, (got_e, got_m), (e, m))
    return len(gates)

if __name__ == '__main__':
    net = Path(sys.argv[1]); orig = Path(sys.argv[2]); abc = sys.argv[3] if len(sys.argv) > 3 else 'yosys-abc'
    n_g = parse_and_eval(net)
    cec = subprocess.run([abc, '-c', f'cec -n {orig} {net}'], capture_output=True, text=True).stdout
    assert 'Networks are equivalent' in cec, cec
    print({'ok': True, 'exhaustive_2048': True, 'abc_cec': True, 'luts': n_g, 'sha256': hashlib.sha256(net.read_bytes()).hexdigest()})
