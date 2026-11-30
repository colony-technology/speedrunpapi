# Stock-ABC Cutpoint Certificate — EPFL `square` (size)

## 1. Target Netlist & Function Specification
- **File:** `square_size_2027_fp.blif`
- **SHA-256:** `1e8707ba351ddfafc9e818c46659f667f34dac26882cbc698a4aef16d68463b5`
- **Stock ABC `print_stats` (`3bb5eb96`):** `i/o = 64/128  lat = 0  nd = 1900  edge = 10112  cube = 21050  lev = 97` (`1,898` LUT-6 with $\ge 2$ inputs; 2 unavoidable PO drivers `asquared[0] = a[0]` and `asquared[1] = 0`)
- **Function:** `asquared[0..127] = A^2`, where $A = \sum_{i=0}^{63} a[i]\,2^i$ (unsigned 64-bit integer, LSB-first).

## 2. How to Run
```bash
EPFL_DIR=/path/to/lsils-benchmarks-or-flat-aig-dir ABC=/path/to/stock/abc ./run.sh
```
To verify an alternate Karatsuba squarer netlist (no derivation witness required):
```bash
EPFL_DIR=/path/to/epfl ABC=/path/to/stock/abc BLIF=/path/to/candidate.blif ./run.sh
```

## 3. Complete End-to-End Proof Chain (8 Stock-ABC `cec` Pieces)

### 3.1 Original EPFL AIG Bridge (`verify_orig_bridge.py`, 4 Stock-ABC `cec` Pieces)
Proves `arithmetic/square.aig` (`c3fe8598cf501743043cf573b7226478a06be9dfb180d17bca77cdfbe667d784`, `18,484` ANDs) equals $A^2$ exactly over $\mathbb{Z}$:
1. `sq.top2` (`7` ANDs): proves `PO[126] + 2*PO[127] == c126 + a[63] + (a[62] & a[63])` (exact over $\mathbb{Z}$).
2. `sq.dc_zero` (`2,521` global don't-care / mutual-exclusivity obligations, `17,981` ANDs): proves every obligation $D_i(a) \equiv 0$ directly from primary inputs.
3. `sq.cells` (`4,008` linear cells): batch-verifies every unzipped `FA`, `HA`, `DC_FA` (conditioned on proved $D_i \equiv 0$), `MUTEX_OR` (with proved $l_0 \land l_1 \equiv 0$), `SHANNON`, and `AND_NOR` gate identity in one `cec` call, followed by independent algebraic replay from `PO[0..125] + c126*2^126`.
4. `sq.resid` (`1,023` exact-$\mathbb{Z}$ PI-support and zero-carry residual components, `5,336` ANDs): proves every remaining residual component against the symmetric squaring partial products $\sum_i a_i 2^{2i} + \sum_{i<j}(a_i \land a_j) 2^{i+j+1}$, with independent exact-$\mathbb{Z}$ partition and telescoping replay.

### 3.2 Candidate Netlist Proof (`verify_netlist.py`, 4 Stock-ABC `cec` Pieces)
Validates PI/PO names, fanin $\le 6$, acyclicity, and cut-map wiring, then proves the candidate netlist equals $A^2$:
1. **Canonical 32-bit Squarer Leaf (`sq_z0`, bits `0..63`):** `sq_z0.streams`, `sq_z0.comp`, `sq_z0.ripple_top`.
2. **Whole-Circuit Karatsuba Transfer (`whole_karat_vs_candidate`):** instantiates 3 copies of the proven 32-bit leaf inside a textbook 1-level exact-width absolute-difference Karatsuba squarer and proves whole-circuit equivalence against the candidate BLIF in one stock-ABC `cec` call.
