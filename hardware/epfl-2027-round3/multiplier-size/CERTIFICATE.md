# Stock-ABC Cutpoint Certificate — EPFL `multiplier` (size)

## 1. Target Netlist & Function Specification
- **File:** `multiplier_size_2027_fp.blif`
- **SHA-256:** `40d54ac8ffcff13ba5be065e6c5875b20d45eafe1e766117421878f685b315b2`
- **Stock ABC `print_stats` (`3bb5eb96`):** `i/o = 128/128  lat = 0  nd = 3147  edge = 17100  cube = 36385  lev = 111`
- **Function:** `f[0..127] = A * B`, where $A = \sum_{i=0}^{63} a[i]\,2^i$ and $B = \sum_{i=0}^{63} b[i]\,2^i$ (unsigned 64-bit integers, LSB-first).

## 2. How to Run
```bash
EPFL_DIR=/path/to/lsils-benchmarks-or-flat-aig-dir ABC=/path/to/stock/abc ./run.sh
```
To verify an alternate Karatsuba multiplier netlist (no derivation witness required):
```bash
EPFL_DIR=/path/to/epfl ABC=/path/to/stock/abc BLIF=/path/to/candidate.blif ./run.sh
```

## 3. Complete End-to-End Proof Chain (12 Stock-ABC `cec` Pieces)

### 3.1 Original EPFL AIG Bridge (`verify_orig_bridge.py`, 5 Stock-ABC `cec` Pieces)
Proves `arithmetic/multiplier.aig` (`543555652101e587c1d1b18a38eb18dfebcb5f85e63e35c781361aa26888946e`, `27,062` ANDs) equals $A \cdot B \pmod{2^{128}}$ (exact over $\mathbb{Z}$ since $A \cdot B < 2^{128}$):
1. `mul.3B` (`444` ANDs): proves 66 internal wires compute `B + 2*B = 3*B`.
2. `mul.booth8_rows` (`15,329` ANDs, `1,431` bits): proves all 1,431 verbatim 1's-complement Radix-8 Booth partial-product bits from `(a, b, 3*B)`.
3. `mul.dc_zero` (`477` global don't-care / mutual-exclusivity obligations, `26,783` ANDs): proves every obligation $D_i(a, b) \equiv 0$ directly from primary inputs.
4. `mul.cells` (`2,143` linear cells): batch-verifies every unzipped `FA`, `HA`, `DC_FA` (conditioned on proved $D_i \equiv 0$), `XOR3_127`, `MUTEX_OR` (with proved $l_0 \land l_1 \equiv 0$), `SHANNON`, and `AND_NOR` gate identity in one `cec` call, followed by independent algebraic replay from `PO[0..127]`.
5. `mul.resid` (`21` disjoint zero-carry column windows, `103` ANDs): proves every remaining residual window against the remaining Radix-8 Booth terms (exact over $\mathbb{Z}$ for `hi < 127`, mod $2^{128 - \text{lo}}$ at `hi == 127`), telescoping modulo $2^{128}$ to exact $A \cdot B$.

### 3.2 Candidate Netlist Proof (`verify_netlist.py`, 7 Stock-ABC `cec` Pieces)
Validates PI/PO names, fanin $\le 6$, acyclicity, and cut-map wiring, then proves the candidate netlist equals $A \cdot B$:
1. **Canonical 16x16 Leaf A (`mul16_ll`, bits `0..31`):** `mul16_ll.streams`, `mul16_ll.comp`, `mul16_ll.ripple_top`.
2. **Canonical 16x16 Leaf B (`mul16_mm`, bits `1..31`):** `mul16_mm.streams`, `mul16_mm.comp`, `mul16_mm.ripple_top` (bit `0` is `X[0] & Y[0]`).
3. **Whole-Circuit Karatsuba Transfer (`whole_karat_vs_candidate`):** instantiates 4x Leaf A + 5x Leaf B inside a textbook 2-level exact-width absolute-difference Karatsuba multiplier and proves whole-circuit equivalence against the candidate BLIF in one stock-ABC `cec` call.
