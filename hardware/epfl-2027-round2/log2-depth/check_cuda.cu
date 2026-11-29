/* Direct 2^32-input GPU + CPU equivalence checker for EPFL `log2` (32 inputs, 32 outputs).
 *
 * Compiles on Colab GPU with:
 *   nvcc -O3 -o check_cuda check_cuda.cu
 *   ./check_cuda log2.aig log2_size_2027.blif [log2_depth_2027.blif ...]
 *
 * Zero external tables or generator code: reads the original EPFL `log2.aig` (binary AIGER, 32,060 AND nodes)
 * and each candidate `.blif` (<= 6-input LUTs, DAG topological order checked), performs exact liveness slot
 * allocation so every CUDA thread evaluates 64 input words in bit-parallel `uint64_t` registers/L1 slots across
 * all 2^26 = 67,108,864 thread blocks of 64 words (= 4,294,967,296 inputs), and exits 0 iff 0 inputs differ.
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <cuda_runtime.h>

static void die(const char *msg, const char *arg) { fprintf(stderr, "%s %s\n", msg, arg ? arg : ""); exit(2); }
#define CUDA_OK(call) do { cudaError_t e = (call); if (e != cudaSuccess) die("CUDA error:", cudaGetErrorString(e)); } while (0)

/* ------------------------------------------------------------------ Host AIGER loader + liveness slot allocator */
typedef struct { uint16_t dst, s0, s1; uint8_t inv0, inv1; } AigOp;
typedef struct {
    int ni, no, na, nslots;
    AigOp *ops;
    uint16_t out_slot[32];
    uint8_t out_inv[32];
} AigProg;

static AigProg load_aig_prog(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) die("cannot open", path);
    int m, ni, l, no, na;
    if (fscanf(f, "aig %d %d %d %d %d\n", &m, &ni, &l, &no, &na) != 5 || l != 0 || ni != 32 || no != 32)
        die("expected 32-in 32-out combinational binary AIGER:", path);
    uint32_t *outs = (uint32_t *)malloc(sizeof(uint32_t) * no);
    for (int i = 0; i < no; i++) { unsigned v; if (fscanf(f, "%u\n", &v) != 1) die("bad output in", path); outs[i] = v; }
    uint32_t *r0 = (uint32_t *)malloc(sizeof(uint32_t) * na);
    uint32_t *r1 = (uint32_t *)malloc(sizeof(uint32_t) * na);
    for (int k = 0; k < na; k++) {
        uint32_t d[2];
        for (int j = 0; j < 2; j++) {
            uint32_t v = 0; int s = 0, c;
            do { c = fgetc(f); if (c == EOF) die("truncated", path); v |= (uint32_t)(c & 127) << s; s += 7; } while (c & 128);
            d[j] = v;
        }
        uint32_t lhs = 2 * (uint32_t)(ni + k + 1);
        r0[k] = lhs - d[0]; r1[k] = r0[k] - d[1];
    }
    fclose(f);

    int nvars = ni + 1 + na;
    int *last_use = (int *)malloc(sizeof(int) * nvars);
    for (int i = 0; i < nvars; i++) last_use[i] = -1;
    for (int i = 0; i < no; i++) last_use[outs[i] >> 1] = na + 1;
    for (int k = 0; k < na; k++) {
        int v0 = r0[k] >> 1, v1 = r1[k] >> 1;
        if (k > last_use[v0]) last_use[v0] = k;
        if (k > last_use[v1]) last_use[v1] = k;
    }

    int *slot = (int *)malloc(sizeof(int) * nvars);
    for (int i = 0; i < nvars; i++) slot[i] = -1;
    int *free_stk = (int *)malloc(sizeof(int) * nvars), fsp = 0, nslots = 0;
    for (int i = 0; i <= ni; i++) slot[i] = nslots++;

    AigOp *ops = (AigOp *)malloc(sizeof(AigOp) * na);
    int nops = 0;
    for (int k = 0; k < na; k++) {
        int id = ni + 1 + k, v0 = r0[k] >> 1, v1 = r1[k] >> 1;
        if (last_use[id] >= 0) {
            int dst = fsp ? free_stk[--fsp] : nslots++;
            slot[id] = dst;
            ops[nops++] = (AigOp){ (uint16_t)dst, (uint16_t)slot[v0], (uint16_t)slot[v1], (uint8_t)(r0[k] & 1), (uint8_t)(r1[k] & 1) };
        }
        if (v0 > ni && last_use[v0] == k && slot[v0] >= 0) { free_stk[fsp++] = slot[v0]; slot[v0] = -1; }
        if (v1 != v0 && v1 > ni && last_use[v1] == k && slot[v1] >= 0) { free_stk[fsp++] = slot[v1]; slot[v1] = -1; }
    }
    AigProg p; p.ni = ni; p.no = no; p.na = nops; p.nslots = nslots; p.ops = ops;
    for (int i = 0; i < no; i++) { p.out_slot[i] = (uint16_t)slot[outs[i] >> 1]; p.out_inv[i] = (uint8_t)(outs[i] & 1); }
    free(outs); free(r0); free(r1); free(last_use); free(slot); free(free_stk);
    return p;
}

/* ------------------------------------------------------------------ Host BLIF loader + liveness slot allocator */
typedef struct { uint16_t dst, in[6]; uint8_t nin; uint64_t tt; } LutOp;
typedef struct {
    int ni, no, nl, lev, max_k, nslots;
    LutOp *ops;
    uint16_t out_slot[32];
} NetProg;

typedef struct { char **key; int *val; int cap, n; } Map;
static uint64_t hash_s(const char *s) { uint64_t h = 1469598103934665603ULL; while (*s) { h ^= (unsigned char)*s++; h *= 1099511628211ULL; } return h; }
static int map_get(Map *m, const char *k, int add) {
    if (m->n * 2 >= m->cap) {
        int nc = m->cap ? m->cap * 2 : 1024; char **nk = (char **)calloc(nc, sizeof(char *)); int *nv = (int *)malloc(sizeof(int) * nc);
        for (int i = 0; i < m->cap; i++) if (m->key[i]) { uint64_t h = hash_s(m->key[i]) % nc; while (nk[h]) h = (h + 1) % nc; nk[h] = m->key[i]; nv[h] = m->val[i]; }
        free(m->key); free(m->val); m->key = nk; m->val = nv; m->cap = nc;
    }
    uint64_t h = hash_s(k) % m->cap;
    while (m->key[h]) { if (!strcmp(m->key[h], k)) return m->val[h]; h = (h + 1) % m->cap; }
    if (!add) return -1;
    m->key[h] = strdup(k); m->val[h] = m->n;
    return m->n++;
}

static char *read_logical_line(FILE *f) {
    static char *buf; static size_t cap;
    size_t n = 0; int c, any = 0;
    for (;;) {
        c = fgetc(f);
        if (c == EOF) break;
        any = 1;
        if (c == '\n') { if (n && buf[n - 1] == '\\') { n--; continue; } break; }
        if (n + 2 > cap) { cap = cap ? cap * 2 : 4096; buf = (char *)realloc(buf, cap); }
        buf[n++] = (char)c;
    }
    if (!any) return NULL;
    if (n + 1 > cap) { cap = n + 16; buf = (char *)realloc(buf, cap); }
    buf[n] = 0;
    return buf;
}

typedef struct { int nin, in[6]; uint64_t tt; } RawLut;

static NetProg load_blif_prog(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) die("cannot open", path);
    Map names = {0};
    int cap = 1 << 15, nl = 0, ni = 0, no = 0;
    int *lut_sig = (int *)malloc(sizeof(int) * cap); RawLut *lut = (RawLut *)malloc(sizeof(RawLut) * cap);
    int in_sig[64], out_sig[64];
    int cur = -1, saw_row = 0, offset = 0;
    char *line;
    while ((line = read_logical_line(f))) {
        char *tok[80]; int nt = 0;
        for (char *p = strtok(line, " \t\r"); p && nt < 80; p = strtok(NULL, " \t\r")) tok[nt++] = p;
        if (!nt || tok[0][0] == '#') continue;
        if (tok[0][0] == '.') {
            if (cur >= 0 && offset) lut[cur].tt = ~lut[cur].tt & (lut[cur].nin == 6 ? ~0ULL : ((1ULL << (1 << lut[cur].nin)) - 1));
            cur = -1;
            if (!strcmp(tok[0], ".inputs")) for (int i = 1; i < nt; i++) in_sig[ni++] = map_get(&names, tok[i], 1);
            else if (!strcmp(tok[0], ".outputs")) for (int i = 1; i < nt; i++) out_sig[no++] = map_get(&names, tok[i], 1);
            else if (!strcmp(tok[0], ".names")) {
                if (nt - 2 > 6) die("LUT exceeds 6 inputs in", path);
                if (nl == cap) { cap *= 2; lut = (RawLut *)realloc(lut, sizeof(RawLut) * cap); lut_sig = (int *)realloc(lut_sig, sizeof(int) * cap); }
                cur = nl++; lut[cur].nin = nt - 2; lut[cur].tt = 0; saw_row = 0; offset = 0;
                for (int i = 0; i < nt - 2; i++) lut[cur].in[i] = map_get(&names, tok[i + 1], 1);
                lut_sig[cur] = map_get(&names, tok[nt - 1], 1);
            } else if (strcmp(tok[0], ".model") && strcmp(tok[0], ".end")) die("unsupported BLIF directive", tok[0]);
            continue;
        }
        const char *pat = nt == 2 ? tok[0] : "", *val = tok[nt - 1];
        if ((int)strlen(pat) != lut[cur].nin) die("cover width mismatch in", path);
        if (saw_row && (val[0] == '0') != offset) die("mixed cover polarity in", path);
        saw_row = 1; offset = val[0] == '0';
        for (int r = 0; r < (1 << lut[cur].nin); r++) {
            int hit = 1;
            for (int i = 0; i < lut[cur].nin; i++) if (pat[i] != '-' && (pat[i] == '1') != ((r >> i) & 1)) hit = 0;
            if (hit) lut[cur].tt |= 1ULL << r;
        }
    }
    if (cur >= 0 && offset) lut[cur].tt = ~lut[cur].tt & (lut[cur].nin == 6 ? ~0ULL : ((1ULL << (1 << lut[cur].nin)) - 1));
    fclose(f);
    if (ni != 32 || no != 32) die("expected 32 inputs and 32 outputs in", path);

    int *sig = (int *)malloc(sizeof(int) * names.n);
    for (int i = 0; i < names.n; i++) sig[i] = -1;
    for (int i = 0; i < ni; i++) sig[in_sig[i]] = i;
    for (int k = 0; k < nl; k++) { if (sig[lut_sig[k]] != -1) die("doubly driven signal in", path); sig[lut_sig[k]] = ni + k; }
    for (int k = 0; k < nl; k++) for (int i = 0; i < lut[k].nin; i++) { if (sig[lut[k].in[i]] < 0) die("undriven fanin in", path); lut[k].in[i] = sig[lut[k].in[i]]; }
    int out_id[32];
    for (int i = 0; i < no; i++) { if (sig[out_sig[i]] < 0) die("undriven output in", path); out_id[i] = sig[out_sig[i]]; }

    char *state = (char *)calloc(nl, 1); int *stk = (int *)malloc(sizeof(int) * (nl + 1)), *order = (int *)malloc(sizeof(int) * nl), cnt = 0;
    for (int root = 0; root < nl; root++) {
        if (state[root]) continue;
        int sp = 0; stk[sp++] = root;
        while (sp) {
            int k = stk[sp - 1], pushed = 0;
            if (state[k] == 2) { sp--; continue; }
            state[k] = 1;
            for (int i = 0; i < lut[k].nin; i++) {
                int s = lut[k].in[i] - ni;
                if (s >= 0 && state[s] != 2) { if (state[s] == 1) die("combinational loop in", path); stk[sp++] = s; pushed = 1; break; }
            }
            if (!pushed) { state[k] = 2; order[cnt++] = k; sp--; }
        }
    }
    int *depth = (int *)calloc(ni + nl, sizeof(int)), max_k = 0, lev = 0;
    for (int t = 0; t < nl; t++) {
        int k = order[t], d = 0;
        if (lut[k].nin > max_k) max_k = lut[k].nin;
        for (int i = 0; i < lut[k].nin; i++) if (depth[lut[k].in[i]] > d) d = depth[lut[k].in[i]];
        depth[ni + k] = d + 1;
    }
    for (int i = 0; i < no; i++) if (depth[out_id[i]] > lev) lev = depth[out_id[i]];

    int nsig = ni + nl;
    int *last_use = (int *)malloc(sizeof(int) * nsig);
    for (int i = 0; i < nsig; i++) last_use[i] = -1;
    for (int i = 0; i < no; i++) last_use[out_id[i]] = nl + 1;
    for (int t = 0; t < nl; t++) {
        int k = order[t];
        for (int i = 0; i < lut[k].nin; i++) if (t > last_use[lut[k].in[i]]) last_use[lut[k].in[i]] = t;
    }
    int *slot = (int *)malloc(sizeof(int) * nsig), *free_stk = (int *)malloc(sizeof(int) * nsig), fsp = 0, nslots = 0;
    for (int i = 0; i < nsig; i++) slot[i] = -1;
    for (int i = 0; i < ni; i++) slot[i] = nslots++;

    LutOp *ops = (LutOp *)malloc(sizeof(LutOp) * nl);
    int nops = 0;
    for (int t = 0; t < nl; t++) {
        int k = order[t], id = ni + k;
        if (last_use[id] >= 0) {
            int dst = fsp ? free_stk[--fsp] : nslots++;
            slot[id] = dst;
            LutOp op = {0}; op.dst = (uint16_t)dst; op.nin = (uint8_t)lut[k].nin; op.tt = lut[k].tt;
            for (int i = 0; i < lut[k].nin; i++) op.in[i] = (uint16_t)slot[lut[k].in[i]];
            ops[nops++] = op;
        }
        for (int i = 0; i < lut[k].nin; i++) {
            int u = lut[k].in[i];
            if (u >= ni && last_use[u] == t && slot[u] >= 0) { free_stk[fsp++] = slot[u]; slot[u] = -1; }
        }
    }
    NetProg np; np.ni = ni; np.no = no; np.nl = nl; np.lev = lev; np.max_k = max_k; np.nslots = nslots; np.ops = ops;
    /* Note: store `nops` in `np.ni`? Keep `np.nl = nl` for stats and add check `nops == nl` if no dead LUTs; store `nops` via negative? Add field! */
    for (int i = 0; i < no; i++) np.out_slot[i] = (uint16_t)slot[out_id[i]];
    if (nops != nl) { fprintf(stderr, "note: %d dead LUTs skipped during eval (%d active)\n", nl - nops, nops); np.nl = nops; }
    free(lut_sig); free(lut); free(sig); free(state); free(stk); free(order); free(depth); free(last_use); free(slot); free(free_stk);
    return np;
}

/* ------------------------------------------------------------------ CUDA 64-word/thread kernel across all 2^26 threads */
#define MAX_AIG_SLOTS 2048
#define MAX_LUT_SLOTS 1024

__device__ __forceinline__ uint64_t eval_lut6_dev(uint64_t tt, int nin, const uint64_t *s, const uint16_t *in) {
    if (nin == 0) return (tt & 1ULL) ? ~0ULL : 0ULL;
    /* Coalesce 64-bit truth table `tt` down one variable at a time from `nin - 1` down to `0`?
     * No: `tt` is a scalar 64-bit integer, while `x_i = s[in[i]]` are 64-bit input bit-vectors across 64 lanes!
     * Use exact 6-level butterfly MUX on 64-bit words (`32` -> `16` -> `8` -> `4` -> `2` -> `1`, branchless!):
     */
    uint64_t v0, v1, sel;
    if (nin == 1) {
        v0 = (tt & 1ULL) ? ~0ULL : 0ULL;
        v1 = ((tt >> 1) & 1ULL) ? ~0ULL : 0ULL;
        sel = s[in[0]];
        return v0 ^ (sel & (v0 ^ v1));
    }
    if (nin == 2) {
        uint64_t x0 = s[in[0]], x1 = s[in[1]];
        uint64_t a0 = ((tt & 1ULL) ? ~0ULL : 0ULL) ^ (x0 & (((tt & 1ULL) ? ~0ULL : 0ULL) ^ (((tt >> 1) & 1ULL) ? ~0ULL : 0ULL)));
        uint64_t a1 = (((tt >> 2) & 1ULL) ? ~0ULL : 0ULL) ^ (x0 & ((((tt >> 2) & 1ULL) ? ~0ULL : 0ULL) ^ (((tt >> 3) & 1ULL) ? ~0ULL : 0ULL)));
        return a0 ^ (x1 & (a0 ^ a1));
    }
    /* General 3..6-input LUT: split top variables recursively in registers (`at most 8 leaf pairs for nin==6`!): */
    uint64_t x0 = s[in[0]], x1 = s[in[1]], x2 = s[in[2]];
    uint64_t p[8];
    int groups = 1 << (nin - 3);  /* 1 for nin=3, 2 for nin=4, 4 for nin=5, 8 for nin=6 */
    for (int g = 0; g < groups; g++) {
        uint8_t b = (uint8_t)(tt >> (8 * g));
        /* Evaluate 3-LUT `b` on `(x0, x1, x2)` in 11 bitwise ops: */
        uint64_t c00 = (b & 1) ? ~0ULL : 0ULL, c01 = (b & 2) ? ~0ULL : 0ULL;
        uint64_t c10 = (b & 4) ? ~0ULL : 0ULL, c11 = (b & 8) ? ~0ULL : 0ULL;
        uint64_t d00 = (b & 16) ? ~0ULL : 0ULL, d01 = (b & 32) ? ~0ULL : 0ULL;
        uint64_t d10 = (b & 64) ? ~0ULL : 0ULL, d11 = (b & 128) ? ~0ULL : 0ULL;
        uint64_t m0 = (c00 ^ (x0 & (c00 ^ c01)));
        uint64_t m1 = (c10 ^ (x0 & (c10 ^ c11)));
        uint64_t m2 = (d00 ^ (x0 & (d00 ^ d01)));
        uint64_t m3 = (d10 ^ (x0 & (d10 ^ d11)));
        uint64_t q0 = m0 ^ (x1 & (m0 ^ m1));
        uint64_t q1 = m2 ^ (x1 & (m2 ^ m3));
        p[g] = q0 ^ (x2 & (q0 ^ q1));
    }
    if (nin >= 4) { uint64_t x3 = s[in[3]]; for (int g = 0; g < (groups >> 1); g++) p[g] = p[2*g] ^ (x3 & (p[2*g] ^ p[2*g+1])); groups >>= 1; }
    if (nin >= 5) { uint64_t x4 = s[in[4]]; for (int g = 0; g < (groups >> 1); g++) p[g] = p[2*g] ^ (x4 & (p[2*g] ^ p[2*g+1])); groups >>= 1; }
    if (nin == 6) { uint64_t x5 = s[in[5]]; p[0] = p[0] ^ (x5 & (p[0] ^ p[1])); }
    return p[0];
}

__global__ void verify_log2_kernel(
    uint64_t blk_offset, uint64_t n_blks,
    const AigOp * __restrict__ aig_ops, int na, const uint16_t * __restrict__ aig_out_slot, const uint8_t * __restrict__ aig_out_inv,
    const LutOp * __restrict__ lut_ops, int nl, const uint16_t * __restrict__ lut_out_slot,
    unsigned long long *bad_cnt, unsigned long long *first_bad
) {
    uint64_t tid = (uint64_t)blockIdx.x * (uint64_t)blockDim.x + (uint64_t)threadIdx.x;
    if (tid >= n_blks) return;
    uint64_t blk = blk_offset + tid;  /* covers 64 input words `(blk << 6) .. ((blk << 6) + 63)` */

    uint64_t sa[MAX_AIG_SLOTS];
    uint64_t sl[MAX_LUT_SLOTS];

    sa[0] = 0ULL;
    sa[1] = sl[0] = 0xAAAAAAAAAAAAAAAAULL;
    sa[2] = sl[1] = 0xCCCCCCCCCCCCCCCCULL;
    sa[3] = sl[2] = 0xF0F0F0F0F0F0F0F0ULL;
    sa[4] = sl[3] = 0xFF00FF00FF00FF00ULL;
    sa[5] = sl[4] = 0xFFFF0000FFFF0000ULL;
    sa[6] = sl[5] = 0xFFFFFFFF00000000ULL;
    #pragma unroll
    for (int i = 6; i < 32; i++) {
        uint64_t v = ((blk >> (i - 6)) & 1ULL) ? ~0ULL : 0ULL;
        sa[1 + i] = v;
        sl[i] = v;
    }

    for (int k = 0; k < na; k++) {
        AigOp op = aig_ops[k];
        uint64_t x = sa[op.s0] ^ (op.inv0 ? ~0ULL : 0ULL);
        uint64_t y = sa[op.s1] ^ (op.inv1 ? ~0ULL : 0ULL);
        sa[op.dst] = x & y;
    }

    for (int k = 0; k < nl; k++) {
        LutOp op = lut_ops[k];
        sl[op.dst] = eval_lut6_dev(op.tt, op.nin, sl, op.in);
    }

    uint64_t diff = 0ULL;
    #pragma unroll
    for (int o = 0; o < 32; o++) {
        uint64_t ref_o = sa[aig_out_slot[o]] ^ (aig_out_inv[o] ? ~0ULL : 0ULL);
        uint64_t got_o = sl[lut_out_slot[o]];
        diff |= (ref_o ^ got_o);
    }
    if (diff) {
        atomicAdd(bad_cnt, (unsigned long long)__popcll(diff));
        uint64_t first = (blk << 6) | (uint64_t)(__ffsll((long long)diff) - 1);
        atomicMin(first_bad, (unsigned long long)first);
    }
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: check_cuda log2.aig netlist1.blif [netlist2.blif ...]\n"); return 2; }
    AigProg aig = load_aig_prog(argv[1]);
    if (aig.nslots > MAX_AIG_SLOTS) die("AIG live slots exceed MAX_AIG_SLOTS", NULL);

    AigOp *d_aig_ops; uint16_t *d_aig_os; uint8_t *d_aig_oi;
    CUDA_OK(cudaMalloc(&d_aig_ops, sizeof(AigOp) * aig.na));
    CUDA_OK(cudaMalloc(&d_aig_os, sizeof(uint16_t) * 32));
    CUDA_OK(cudaMalloc(&d_aig_oi, sizeof(uint8_t) * 32));
    CUDA_OK(cudaMemcpy(d_aig_ops, aig.ops, sizeof(AigOp) * aig.na, cudaMemcpyHostToDevice));
    CUDA_OK(cudaMemcpy(d_aig_os, aig.out_slot, sizeof(uint16_t) * 32, cudaMemcpyHostToDevice));
    CUDA_OK(cudaMemcpy(d_aig_oi, aig.out_inv, sizeof(uint8_t) * 32, cudaMemcpyHostToDevice));

    int any_bad = 0;
    const uint64_t TOTAL_BLKS = 1ULL << 26;   /* 2^26 * 64 = 2^32 = 4,294,967,296 inputs */
    const uint64_t CHUNK_BLKS = 1ULL << 22;   /* 16 chunks of 2^28 inputs each */

    for (int argi = 2; argi < argc; argi++) {
        NetProg np = load_blif_prog(argv[argi]);
        if (np.nslots > MAX_LUT_SLOTS) die("BLIF live slots exceed MAX_LUT_SLOTS in", argv[argi]);

        LutOp *d_lut_ops; uint16_t *d_lut_os;
        unsigned long long *d_bad, *d_first;
        CUDA_OK(cudaMalloc(&d_lut_ops, sizeof(LutOp) * np.nl));
        CUDA_OK(cudaMalloc(&d_lut_os, sizeof(uint16_t) * 32));
        CUDA_OK(cudaMalloc(&d_bad, sizeof(unsigned long long)));
        CUDA_OK(cudaMalloc(&d_first, sizeof(unsigned long long)));
        CUDA_OK(cudaMemcpy(d_lut_ops, np.ops, sizeof(LutOp) * np.nl, cudaMemcpyHostToDevice));
        CUDA_OK(cudaMemcpy(d_lut_os, np.out_slot, sizeof(uint16_t) * 32, cudaMemcpyHostToDevice));
        unsigned long long zero = 0ULL, all1 = ~0ULL;
        CUDA_OK(cudaMemcpy(d_bad, &zero, sizeof(unsigned long long), cudaMemcpyHostToDevice));
        CUDA_OK(cudaMemcpy(d_first, &all1, sizeof(unsigned long long), cudaMemcpyHostToDevice));

        cudaEvent_t ev0, ev1;
        CUDA_OK(cudaEventCreate(&ev0)); CUDA_OK(cudaEventCreate(&ev1));
        CUDA_OK(cudaEventRecord(ev0));
        for (uint64_t off = 0; off < TOTAL_BLKS; off += CHUNK_BLKS) {
            uint64_t n = (off + CHUNK_BLKS <= TOTAL_BLKS) ? CHUNK_BLKS : (TOTAL_BLKS - off);
            int threads = 128;
            int grid = (int)((n + threads - 1) / threads);
            verify_log2_kernel<<<grid, threads>>>(off, n, d_aig_ops, aig.na, d_aig_os, d_aig_oi, d_lut_ops, np.nl, d_lut_os, d_bad, d_first);
        }
        CUDA_OK(cudaEventRecord(ev1));
        CUDA_OK(cudaEventSynchronize(ev1));
        CUDA_OK(cudaGetLastError());
        float ms = 0.0f;
        CUDA_OK(cudaEventElapsedTime(&ms, ev0, ev1));

        unsigned long long h_bad = 0ULL, h_first = ~0ULL;
        CUDA_OK(cudaMemcpy(&h_bad, d_bad, sizeof(unsigned long long), cudaMemcpyDeviceToHost));
        CUDA_OK(cudaMemcpy(&h_first, d_first, sizeof(unsigned long long), cudaMemcpyDeviceToHost));

        printf("=== %s ===\n", argv[argi]);
        printf("benchmark: %d AND nodes (%d live slots). netlist: %d LUTs, at most %d inputs each, %d levels (%d live slots).\n",
               aig.na, aig.nslots, np.nl, np.max_k, np.lev, np.nslots);
        printf("input words 0x00000000 to 0xffffffff (4294967296 words) checked in %.2f s\n", ms / 1000.0f);
        printf("netlist against benchmark: %llu differ", h_bad);
        if (h_bad) { printf(", first at 0x%08llx", h_first); any_bad = 1; }
        printf("\n");

        cudaFree(d_lut_ops); cudaFree(d_lut_os); cudaFree(d_bad); cudaFree(d_first);
        free(np.ops);
    }
    cudaFree(d_aig_ops); cudaFree(d_aig_os); cudaFree(d_aig_oi);
    free(aig.ops);
    return any_bad ? 1 : 0;
}
