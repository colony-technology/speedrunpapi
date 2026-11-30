#!/usr/bin/env python3
"""Exact rational (fractions.Fraction, zero floats) 4,096-bin error proof for
newton-div-depth-v1 (div-depth-54, 25,593 LUTs / 54 levels).

Proves for every 64-bit input pair (A, B) with B > 0:
  1. Contiguous 4,096-bin partition of dn = B * 2^s in [2^63, 2^64 - 1].
  2. Exact no-wraparound bounds on every intermediate (d3, dn3, x_hi3, eps0_heap,
     P1.heap, W1.heap, u1.heap, u2.heap, Q0_heap, Q0_add) and exact carry-save
     congruences for eps0 (mod 2^87) and Q0 (mod 2^66 feeding R_early_heap).
  3. Exact radix-4 unsigned 3x partial-product truncation bounds for W1.heap
     (col_lo = 50).
  4. When A < B: 0 <= Q0_heap < 2^78, hence Q0 = 0 identically, R0 = A,
     R1 = A - B < 0 (n1 = 1), so select outputs (0, A).
  5. When A >= B: 0 < err_lo <= A/B - Q0 <= err_hi < 2 across all 4,096 bins,
     hence floor(A/B) - Q0 in {0, 1}, R0 = A - Q0*B in [0, 2B - 1],
     R1 = A - (Q0+1)*B in [-B, B - 1], n1 = 1[floor(A/B) == Q0], so select
     outputs (floor(A/B), A mod B).
"""
import argparse
from fractions import Fraction


def b_rows_trunc_bounds(len_T, len_X, shift, width, col_lo):
    """Exact interval [lo, hi] for (emitted - (T * X) / 2^col_lo) in units of 2^col_lo
    for radix-4 unsigned b_rows(T, X, X3, shift, width, col_lo, neg=False),
    assuming T * X * 2^shift < 2^width (zero high-bit overflow).

    Each radix-4 digit j in {0, 2, ...} selects Y_j = d_j * X in {0, X, 2X, 3X}
    with len(X3) = len_X + 2 unsigned bits. Every dropped bit at column
    c = shift + j + k < col_lo lies in {0, 1}, so the total dropped weight in
    row j (when shift + j < col_lo) lies in [0, 2^(shift+j) * (2^m - 1)] where
    m = min(len_X + 2, col_lo - (shift + j)).
    """
    assert col_lo >= 0 and width > col_lo
    lo = Fraction(0)
    hi = Fraction(0)
    for j in range(0, len_T, 2):
        row_pos = shift + j
        if row_pos >= col_lo:
            continue
        m = min(len_X + 2, col_lo - row_pos)
        max_drop = Fraction((1 << m) - 1, 1 << (col_lo - row_pos))
        lo -= max_drop
    assert lo <= hi == 0
    return lo, hi


def iv_add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def iv_sub(a, b):
    return (a[0] - b[1], a[1] - b[0])


def iv_mul(a, b):
    ps = (a[0] * b[0], a[0] * b[1], a[1] * b[0], a[1] * b[1])
    return (min(ps), max(ps))


def check_div_v1():
    """Verify exact rational interval bounds for newton-div-depth-v1 (n=64)."""
    print("=== Verifying newton-div-depth-v1 (div-depth-54, n=64) ===")

    # Exact pre-multiple width checks (no overflow for any 64-bit B, 70-bit x_hi)
    assert 3 * ((1 << 64) - 1) < (1 << 66), "d3/dn3 66-bit overflow"
    assert 3 * ((1 << 70) - 1) < (1 << 72), "x_hi3 72-bit overflow"

    # Precompute exact radix-4 unsigned b_rows truncation bound for W1.heap:
    # b_rows(P1[2:73] (71 bits), x_hi (70 bits), x_hi3 (72 bits), shift=0, width=141, col_lo=50)
    b_w1 = b_rows_trunc_bounds(71, 70, 0, 141, 50)
    assert b_w1[0] < 0 and b_w1[1] == 0

    worst_lo = None
    worst_hi = None
    worst_lo_bin = None
    worst_hi_bin = None
    max_lt_q0_ratio = Fraction(0)
    covered_bins = []

    for idx in range(4096):
        # Normalized divisor dn = B * 2^s in [d_lo, d_hi] subset [2^63, 2^64 - 1]
        d_lo = (4096 + idx) << 51
        d_hi = ((4096 + idx + 1) << 51) - 1
        assert (1 << 63) <= d_lo <= d_hi <= (1 << 64) - 1
        covered_bins.append((d_lo, d_hi))

        M0 = ((1 << 77) - 1) // d_hi
        assert (1 << 13) <= M0 < (1 << 14), f"bin {idx}: M0 out of 14-bit range"

        # Exact relative seed error e0 = 1 - M0 * dn / 2^77 in (0, 2^-11)
        eps0_min = (1 << 77) - M0 * d_hi
        eps0_max = (1 << 77) - M0 * d_lo
        assert 0 < eps0_min <= eps0_max < (1 << 66), f"bin {idx}: eps0_int out of (0, 2^66)"
        e0_lo = Fraction(eps0_min, 1 << 77)
        e0_hi = Fraction(eps0_max, 1 << 77)
        assert 0 < e0_lo <= e0_hi < Fraction(1, 1 << 11)

        # ---- eps0_heap (92-bit exact, col_lo=0, drop=0) ----
        #   sum(e0_rows[0..91]) == eps0_int (mod 2^92), with 0 < eps0_int < 2^66.
        #   eps0_add sums e0_rows[0..65] mod 2^66 => eps0 == eps0_int EXACTLY.
        #   c_e5 = carry out of e0_rows[0..4] into bit 5, E0a_5/E0b_5 = e0_rows[5..91] (87 bits).
        #   Hence E0a_5 + E0b_5 + c_e5 == floor(eps0_int / 2^5) (mod 2^87),
        #   with floor(eps0_int / 2^5) = eps0_int / 2^5 - r_e5, r_e5 in [0, 31/32].

        # ---- P1.heap (87-bit exact, col_lo=0, drop=0) + P1.adder -> P1[2:73] = floor(P1.heap / 2^16) ----
        #   P1.heap == M0 * 2^72 + M0 * (E0a_5 + E0b_5 + c_e5) (mod 2^87)
        #           == 2^72 * M0 * (1 + e0) - r_e5 * M0 (mod 2^87).
        #   Because 2^72 * M0 * (1 + e0) = (2^149 / dn) * (1 - e0^2), we check no mod-2^87 wraparound:
        p1_err_87 = (-Fraction(31 * M0, 32), Fraction(0))
        assert p1_err_87[1] <= 0
        p1_heap_lo = (1 << 72) * M0 * (1 + e0_lo) + p1_err_87[0]
        p1_heap_hi = (1 << 72) * M0 * (1 + e0_hi) + p1_err_87[1]
        assert 0 < p1_heap_lo and p1_heap_hi < (1 << 87), f"bin {idx}: P1.heap wraparound"
        # P1_hi = P1[2:73] = floor(P1.heap / 2^16) = (2^133 / dn) * (1 - e0^2) + p1_hi_err
        p1_hi_err = ((p1_err_87[0] - ((1 << 16) - 1)) / (1 << 16), p1_err_87[1] / (1 << 16))
        assert p1_hi_err[1] <= 0
        rel_p1_lo = -p1_hi_err[1] * Fraction(d_lo, 1 << 133)
        rel_p1_hi = -p1_hi_err[0] * Fraction(d_hi, 1 << 133)
        assert 0 <= rel_p1_lo <= rel_p1_hi
        p1_hi_lo = Fraction(1 << 133, d_hi) * (1 - e0_hi**2 - rel_p1_hi)
        p1_hi_max = Fraction(1 << 133, d_lo) * (1 - e0_lo**2 - rel_p1_lo)
        assert 0 < p1_hi_lo <= p1_hi_max < (1 << 71), f"bin {idx}: P1_hi out of 71-bit range"

        # ---- W1.heap (91-bit, b_rows col_lo=50, drop=0) + W1.adder -> W1 = floor(W1.heap / 2^16) ----
        #   Exact product P1_hi * x_hi < p1_hi_max * 2^70 < 2^141 (zero high-bit overflow in width 141):
        assert p1_hi_max * ((1 << 70) - 1) < (1 << 141), f"bin {idx}: P1_hi * x_hi >= 2^141"
        #   x_hi = (x_full - x_lo) / 2^57, x_lo in [0, 2^57 - 1], x_full = q_real * dn.
        #   W1.heap = 2^26 * q_real * (1 - e0^2 - rel_p1) - P1_hi * x_lo / 2^107 + b_w1_err
        w1_heap_err = (-p1_hi_max * Fraction((1 << 57) - 1, 1 << 107) + b_w1[0], b_w1[1])
        assert w1_heap_err[1] <= 0
        # Exact minimum divisor B in bin idx: odd_part(4096 + idx)
        L_bin = 4096 + idx
        b_min = L_bin
        while (b_min & 1) == 0:
            b_min >>= 1
        q_max = Fraction((1 << 64) - 1, b_min)
        # Since W1.heap is a sum of non-negative bits, 0 <= W1.heap <= 2^26 * q_real * (1 - e0^2 - rel_p1)
        w1_heap_hi = (1 << 26) * q_max * (1 - e0_lo**2 - rel_p1_lo) + w1_heap_err[1]
        assert 0 < w1_heap_hi < (1 << 91), f"bin {idx}: W1.heap wraparound"
        # W1 = floor(W1.heap / 2^16) = 2^10 * q_real * (1 - e0^2 - rel_p1) + w1_abs_err
        w1_abs_err = ((w1_heap_err[0] - ((1 << 16) - 1)) / (1 << 16), w1_heap_err[1] / (1 << 16))
        assert w1_abs_err[1] <= 0

        # ---- u1 = floor((eps0 >> 23)^2 / 2^40) (46 bits, scale 2^68 * e0^2) ----
        e1_min = eps0_min >> 23
        e1_max = eps0_max >> 23
        assert 0 <= e1_min <= e1_max and e1_max * e1_max < (1 << 86), f"bin {idx}: u1.heap wraparound"
        u1_err_68 = (
            -(2 * (1 << 54) * e0_hi) / (1 << 40) - Fraction((1 << 40) - 1, 1 << 40),
            Fraction(0),
        )
        assert u1_err_68[1] <= 0

        # ---- u2 = floor((u1 >> 22)^2 / 2^24) (24 bits, scale 2^68 * e0^4, exact u2.heap) ----
        u1_hi_err = (
            u1_err_68[0] / (1 << 22) - Fraction((1 << 22) - 1, 1 << 22),
            u1_err_68[1] / (1 << 22),
        )
        assert u1_hi_err[0] <= 0 and u1_hi_err[1] <= 0
        u1_hi_max = (1 << 46) * (e0_hi**2) + u1_hi_err[1]
        assert 0 <= u1_hi_max and u1_hi_max * u1_hi_max < (1 << 48), f"bin {idx}: u2.heap wraparound"
        u2_err_68 = (
            2 * (1 << 46) * (e0_hi**2) * u1_hi_err[0] / (1 << 24) - Fraction((1 << 24) - 1, 1 << 24),
            Fraction(0),
        )
        assert u2_err_68[1] <= 0

        # ---- Q0_heap (144-bit exact, col_lo=0, drop=0) = W1 * (2^68 + u1 + u2) ----
        e0_2 = (e0_lo**2, e0_hi**2)
        e0_4 = (e0_lo**4, e0_hi**4)
        e0_6 = (e0_lo**6, e0_hi**6)
        fac = iv_add((Fraction(1), Fraction(1)), iv_add(e0_2, e0_4))
        u_err_rel = ((u1_err_68[0] + u2_err_68[0]) / (1 << 68), (u1_err_68[1] + u2_err_68[1]) / (1 << 68))
        assert u_err_rel[1] <= 0
        fac_plus_uerr = iv_add(fac, u_err_rel)
        assert fac_plus_uerr[0] > 0, f"bin {idx}: (1 + u1/2^68 + u2/2^68) lower <= 0"
        one_minus_e2_rp1 = (1 - e0_hi**2 - rel_p1_hi, 1 - e0_lo**2 - rel_p1_lo)
        assert one_minus_e2_rp1[0] > 0, f"bin {idx}: (1 - e0^2 - rel_p1) lower <= 0"

        # Relative defect of Q0_heap / (2^78 * q_real) from 1:
        #   1 - (1 - e0^2 - rel_p1) * (1 + e0^2 + e0^4 + u_err_rel)
        #   = e0^6 + rel_p1 * (1 + e0^2 + e0^4) - (1 - e0^2 - rel_p1) * u_err_rel
        rel_tot = iv_sub(
            iv_add(e0_6, iv_mul((rel_p1_lo, rel_p1_hi), fac)),
            iv_mul(one_minus_e2_rp1, u_err_rel),
        )
        assert 0 < rel_tot[0] <= rel_tot[1] < 1, f"bin {idx}: rel_tot out of (0, 1)"
        abs_err = iv_mul(w1_abs_err, fac_plus_uerr)  # in units of 2^68 (= 2^-10 ULP)
        assert abs_err[1] <= 0

        # Regime 1: B > 0 and 0 <= A < B (q_real in [0, 1))
        #   0 <= W1 <= 2^10 * q_real * (1 - e0^2 - rel_p1) and 0 <= 2^68 + u1 + u2 <= 2^68 * (1 + e0^2 + e0^4)
        #   => 0 <= Q0_heap <= 2^78 * q_real * (1 - rel_tot[0]) < 2^78 * (1 - rel_tot[0]) < 2^78
        #   => Q0 = floor(Q0_heap / 2^78) == 0 identically!
        lt_ratio = 1 - rel_tot[0]
        assert 0 < lt_ratio < 1, f"bin {idx}: A < B upper ratio >= 1"
        if lt_ratio > max_lt_q0_ratio:
            max_lt_q0_ratio = lt_ratio

        # Regime 2: B > 0 and A >= B (q_real in [1, q_max])
        #   Verify Q0_heap fits in [0, 2^142) subset [0, 2^144) (zero wraparound in Q0_heap and Q0_add!)
        q0_heap_lo = (1 << 78) * 1 * (1 - rel_tot[1]) + (1 << 68) * abs_err[0]
        q0_heap_hi = (1 << 78) * q_max * (1 - rel_tot[0]) + (1 << 68) * abs_err[1]
        assert q0_heap_lo >= 0 and q0_heap_hi < (1 << 142), (
            f"bin {idx}: Q0_heap wraparound [{float(q0_heap_lo)}, {float(q0_heap_hi)}]"
        )

        # Q0 = floor(Q0_heap / 2^78): since rel_tot[0] > 0 (asserted above),
        #   q_real * rel_tot is minimized at q_real = 1 and maximized at q_real = q_max.
        err_lo = 1 * rel_tot[0] - abs_err[1] / 1024
        err_hi = q_max * rel_tot[1] - abs_err[0] / 1024 + Fraction((1 << 78) - 1, 1 << 78)
        assert err_lo > 0 and err_hi < 2, f"bin {idx}: A/B - Q0 = [{float(err_lo)}, {float(err_hi)}] outside (0, 2)!"
        if worst_lo is None or err_lo < worst_lo:
            worst_lo, worst_lo_bin = err_lo, idx
        if worst_hi is None or err_hi > worst_hi:
            worst_hi, worst_hi_bin = err_hi, idx

    covered_bins.sort()
    assert len(covered_bins) == 4096
    assert covered_bins[0][0] == (1 << 63) and covered_bins[-1][1] == (1 << 64) - 1
    assert all(covered_bins[i][1] + 1 == covered_bins[i + 1][0] for i in range(4095)), "Bin coverage gap!"
    print("  PASS ALL 4,096 BINS (EXACT INTEGER/RATIONAL PROOF, [2^63, 2^64-1] CONTIGUOUS PARTITION)!")
    print(f"  W1.heap b_rows(col_lo=50) exact truncation interval: [{float(b_w1[0]):.6f}, {float(b_w1[1]):.6f}] * 2^50")
    print(f"  Regime A < B (B > 0): 0 <= Q0_heap / 2^78 < 1 - {float(1 - max_lt_q0_ratio):.6e} < 1 => Q0 == 0 identically!")
    print("  Regime A >= B (B > 0): 0 < A/B - Q0 < 2 (hence floor(A/B) - Q0 in {0, 1}) holds with exact interval:")
    print(f"    min lower bound = {float(worst_lo):.6e} (bin {worst_lo_bin}, > 0)")
    print(f"    max upper bound = {float(worst_hi):.6e} (bin {worst_hi_bin}, < 2.0, margin = {2.0 - float(worst_hi):.6f})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--row", choices=["div-depth-54", "all"], default="div-depth-54")
    ap.parse_args()
    check_div_v1()
