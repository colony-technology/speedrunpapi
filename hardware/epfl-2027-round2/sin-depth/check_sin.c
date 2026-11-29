/* Exhaustive 2^24-input equivalence checker for EPFL `sin` (24 inputs, 25 outputs).
 * Compiles with standard C99 + pthreads (`cc -O3 -o check_sin check_sin.c -lpthread`) — zero external libraries or tables.
 * Simulates the original EPFL `sin.aig` and the candidate `.blif` (<= 6-input LUTs, DAG order checked) across all
 * 16,777,216 input words 64 at a time, skipping LUTs whose transitive PI support above bit 5 did not toggle since the
 * previous 64-word block, and exits 0 iff 0 input words differ.
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <pthread.h>

static void die(const char *msg, const char *arg) { fprintf(stderr, "%s %s\n", msg, arg ? arg : ""); exit(2); }

typedef struct { int ni, no, na; uint32_t *outs, *r0, *r1; } Aig;

static Aig load_aig(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) die("cannot open", path);
    Aig a; int m, l;
    if (fscanf(f, "aig %d %d %d %d %d\n", &m, &a.ni, &l, &a.no, &a.na) != 5 || l != 0) die("not a combinational binary AIGER file:", path);
    a.outs = malloc(sizeof(uint32_t) * a.no);
    for (int i = 0; i < a.no; i++) { unsigned v; if (fscanf(f, "%u\n", &v) != 1) die("bad output list in", path); a.outs[i] = v; }
    a.r0 = malloc(sizeof(uint32_t) * a.na); a.r1 = malloc(sizeof(uint32_t) * a.na);
    for (int k = 0; k < a.na; k++) {
        uint32_t d[2];
        for (int j = 0; j < 2; j++) {
            uint32_t v = 0; int s = 0, c;
            do { c = fgetc(f); if (c == EOF) die("truncated", path); v |= (uint32_t)(c & 127) << s; s += 7; } while (c & 128);
            d[j] = v;
        }
        uint32_t lhs = 2 * (uint32_t)(a.ni + k + 1);
        a.r0[k] = lhs - d[0]; a.r1[k] = a.r0[k] - d[1];
    }
    fclose(f);
    return a;
}

static const uint64_t M6[6] = {
    0xAAAAAAAAAAAAAAAAULL, 0xCCCCCCCCCCCCCCCCULL, 0xF0F0F0F0F0F0F0F0ULL,
    0xFF00FF00FF00FF00ULL, 0xFFFF0000FFFF0000ULL, 0xFFFFFFFF00000000ULL
};

static void eval_aig(const Aig *g, uint64_t *v, uint64_t block) {
    v[0] = 0ULL;
    for (int i = 0; i < g->ni; i++) v[1 + i] = i < 6 ? M6[i] : (((block >> (i - 6)) & 1ULL) ? ~0ULL : 0ULL);
    for (int k = 0; k < g->na; k++) {
        uint64_t x = v[g->r0[k] >> 1] ^ ((g->r0[k] & 1) ? ~0ULL : 0ULL);
        uint64_t y = v[g->r1[k] >> 1] ^ ((g->r1[k] & 1) ? ~0ULL : 0ULL);
        v[g->ni + 1 + k] = x & y;
    }
}

typedef struct { int nin, in[6]; uint32_t dep_hi; uint64_t tt; uint8_t lo4[8], hi4[8]; } Lut;
typedef struct { int ni, no, nl, lev; Lut *lut; int *out; } Net;
typedef struct { char **key; int *val; int cap, n; } Map;

static uint64_t hash_str(const char *s) { uint64_t h = 1469598103934665603ULL; while (*s) { h ^= (unsigned char)*s++; h *= 1099511628211ULL; } return h; }
static int map_get(Map *m, const char *k, int add) {
    if (m->n * 2 >= m->cap) {
        int nc = m->cap ? m->cap * 2 : 1024; char **nk = calloc(nc, sizeof(char *)); int *nv = malloc(sizeof(int) * nc);
        for (int i = 0; i < m->cap; i++) if (m->key[i]) { uint64_t h = hash_str(m->key[i]) % nc; while (nk[h]) h = (h + 1) % nc; nk[h] = m->key[i]; nv[h] = m->val[i]; }
        free(m->key); free(m->val); m->key = nk; m->val = nv; m->cap = nc;
    }
    uint64_t h = hash_str(k) % m->cap;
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
        if (n + 2 > cap) { cap = cap ? cap * 2 : 4096; buf = realloc(buf, cap); }
        buf[n++] = (char)c;
    }
    if (!any) return NULL;
    if (n + 1 > cap) { cap = n + 16; buf = realloc(buf, cap); }
    buf[n] = 0;
    return buf;
}

static Net load_blif(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) die("cannot open", path);
    Map names = {0};
    int cap = 1 << 14, nl = 0, ni = 0, no = 0;
    int *lut_sig = malloc(sizeof(int) * cap); Lut *raw = malloc(sizeof(Lut) * cap);
    int *in_sig = malloc(sizeof(int) * 64), *out_sig = malloc(sizeof(int) * 64);
    int cur = -1, saw_row = 0, offset = 0;
    char *line;
    while ((line = read_logical_line(f))) {
        char *tok[80]; int nt = 0;
        for (char *p = strtok(line, " \t\r"); p && nt < 80; p = strtok(NULL, " \t\r")) tok[nt++] = p;
        if (!nt || tok[0][0] == '#') continue;
        if (tok[0][0] == '.') {
            if (cur >= 0 && offset) raw[cur].tt = ~raw[cur].tt & (raw[cur].nin == 6 ? ~0ULL : ((1ULL << (1 << raw[cur].nin)) - 1));
            cur = -1;
            if (!strcmp(tok[0], ".inputs")) for (int i = 1; i < nt; i++) in_sig[ni++] = map_get(&names, tok[i], 1);
            else if (!strcmp(tok[0], ".outputs")) for (int i = 1; i < nt; i++) out_sig[no++] = map_get(&names, tok[i], 1);
            else if (!strcmp(tok[0], ".names")) {
                if (nt - 2 > 6) die("a LUT has more than six inputs in", path);
                if (nl == cap) { cap *= 2; raw = realloc(raw, sizeof(Lut) * cap); lut_sig = realloc(lut_sig, sizeof(int) * cap); }
                cur = nl++; raw[cur].nin = nt - 2; raw[cur].tt = 0; saw_row = 0; offset = 0;
                for (int i = 0; i < nt - 2; i++) raw[cur].in[i] = map_get(&names, tok[i + 1], 1);
                lut_sig[cur] = map_get(&names, tok[nt - 1], 1);
            } else if (strcmp(tok[0], ".model") && strcmp(tok[0], ".end")) die("unsupported BLIF line", tok[0]);
            continue;
        }
        if (cur < 0) die("cover row outside a .names block in", path);
        const char *pat = nt == 2 ? tok[0] : "", *val = tok[nt - 1];
        if ((int)strlen(pat) != raw[cur].nin) die("cover row of the wrong width in", path);
        if (saw_row && (val[0] == '0') != offset) die("mixed on-set and off-set rows in", path);
        saw_row = 1; offset = val[0] == '0';
        for (int r = 0; r < (1 << raw[cur].nin); r++) {
            int hit = 1;
            for (int i = 0; i < raw[cur].nin; i++) if (pat[i] != '-' && (pat[i] == '1') != ((r >> i) & 1)) hit = 0;
            if (hit) raw[cur].tt |= 1ULL << r;
        }
    }
    if (cur >= 0 && offset) raw[cur].tt = ~raw[cur].tt & (raw[cur].nin == 6 ? ~0ULL : ((1ULL << (1 << raw[cur].nin)) - 1));
    fclose(f);
    int *sig = malloc(sizeof(int) * names.n);
    for (int i = 0; i < names.n; i++) sig[i] = -1;
    for (int i = 0; i < ni; i++) sig[in_sig[i]] = i;
    for (int k = 0; k < nl; k++) { if (sig[lut_sig[k]] != -1) die("a signal is driven twice in", path); sig[lut_sig[k]] = ni + k; }
    for (int k = 0; k < nl; k++) for (int i = 0; i < raw[k].nin; i++) { if (sig[raw[k].in[i]] < 0) die("undriven signal in", path); raw[k].in[i] = sig[raw[k].in[i]]; }
    int *order = malloc(sizeof(int) * nl);
    char *state = calloc(nl, 1); int *stack = malloc(sizeof(int) * (nl + 1)), sp, cnt = 0;
    for (int root = 0; root < nl; root++) {
        if (state[root]) continue;
        sp = 0; stack[sp++] = root;
        while (sp) {
            int k = stack[sp - 1], pushed = 0;
            if (state[k] == 2) { sp--; continue; }
            state[k] = 1;
            for (int i = 0; i < raw[k].nin; i++) {
                int s = raw[k].in[i] - ni;
                if (s >= 0 && state[s] != 2) { if (state[s] == 1) die("combinational loop in", path); stack[sp++] = s; pushed = 1; break; }
            }
            if (!pushed) { state[k] = 2; order[cnt++] = k; sp--; }
        }
    }
    int *remap = malloc(sizeof(int) * (ni + nl));
    for (int i = 0; i < ni; i++) remap[i] = i;
    for (int t = 0; t < nl; t++) remap[ni + order[t]] = ni + t;
    Lut *lut = malloc(sizeof(Lut) * nl);
    int *depth = calloc(ni + nl, sizeof(int));
    uint32_t *dep_hi = calloc(ni + nl, sizeof(uint32_t));
    for (int i = 6; i < ni; i++) dep_hi[i] = 1u << (i - 6);
    for (int t = 0; t < nl; t++) {
        Lut l = raw[order[t]];
        int d = 0; uint32_t dh = 0;
        for (int i = 0; i < l.nin; i++) {
            l.in[i] = remap[l.in[i]];
            if (depth[l.in[i]] > d) d = depth[l.in[i]];
            dh |= dep_hi[l.in[i]];
        }
        depth[ni + t] = d + 1;
        dep_hi[ni + t] = dh;
        l.dep_hi = dh;
        for (int j = 0; j < 8; j++) {
            uint8_t row = 0;
            for (int q = 0; q < 8; q++) if ((l.tt >> (j + 8 * q)) & 1ULL) row |= (uint8_t)(1u << q);
            l.lo4[j] = row & 15u; l.hi4[j] = row >> 4;
        }
        lut[t] = l;
    }
    Net n; n.ni = ni; n.no = no; n.nl = nl; n.lut = lut; n.out = malloc(sizeof(int) * no); n.lev = 0;
    for (int i = 0; i < no; i++) {
        if (sig[out_sig[i]] < 0) die("undriven output in", path);
        n.out[i] = remap[sig[out_sig[i]]];
        if (depth[n.out[i]] > n.lev) n.lev = depth[n.out[i]];
    }
    free(dep_hi); free(depth); free(remap); free(order); free(raw); free(state); free(stack); free(sig);
    return n;
}

static inline uint64_t eval_one_lut(const Lut *l, const uint64_t *v) {
    int nin = l->nin;
    uint64_t tt = l->tt;
    if (nin <= 3) {
        uint64_t x0 = nin > 0 ? v[l->in[0]] : 0ULL;
        uint64_t x1 = nin > 1 ? v[l->in[1]] : 0ULL;
        uint64_t x2 = nin > 2 ? v[l->in[2]] : 0ULL;
        uint64_t u0 = ~x0 & ~x1, u1 = x0 & ~x1, u2 = ~x0 & x1, u3 = x0 & x1, r = 0;
        if (tt & 1ULL) r |= u0 & ~x2;
        if (tt & 2ULL) r |= u1 & ~x2;
        if (tt & 4ULL) r |= u2 & ~x2;
        if (tt & 8ULL) r |= u3 & ~x2;
        if (tt & 16ULL) r |= u0 & x2;
        if (tt & 32ULL) r |= u1 & x2;
        if (tt & 64ULL) r |= u2 & x2;
        if (tt & 128ULL) r |= u3 & x2;
        return r;
    }
    uint64_t x0 = v[l->in[0]], x1 = v[l->in[1]], x2 = v[l->in[2]], x3 = v[l->in[3]];
    uint64_t x4 = nin > 4 ? v[l->in[4]] : 0ULL, x5 = nin > 5 ? v[l->in[5]] : 0ULL;
    uint64_t u0 = ~x0 & ~x1, u1 = x0 & ~x1, u2 = ~x0 & x1, u3 = x0 & x1;
    uint64_t m0 = u0 & ~x2, m1 = u1 & ~x2, m2 = u2 & ~x2, m3 = u3 & ~x2;
    uint64_t m4 = u0 & x2,  m5 = u1 & x2,  m6 = u2 & x2,  m7 = u3 & x2;
    uint64_t v0 = ~x3 & ~x4, v1 = x3 & ~x4, v2 = ~x3 & x4, v3 = x3 & x4;
    uint64_t n0 = v0 & ~x5, n1 = v1 & ~x5, n2 = v2 & ~x5, n3 = v3 & ~x5;
    uint64_t S[16];
    S[0] = 0; S[1] = n0; S[2] = n1; S[3] = n0 | n1;
    S[4] = n2; S[5] = n0 | n2; S[6] = n1 | n2; S[7] = S[3] | n2;
    S[8] = n3; S[9] = n0 | n3; S[10] = n1 | n3; S[11] = S[3] | n3;
    S[12] = n2 | n3; S[13] = S[5] | n3; S[14] = S[6] | n3; S[15] = S[7] | n3;
    const uint8_t *lo4 = l->lo4;
    if (nin <= 5) {
        return (m0 & S[lo4[0]]) | (m1 & S[lo4[1]]) | (m2 & S[lo4[2]]) | (m3 & S[lo4[3]])
             | (m4 & S[lo4[4]]) | (m5 & S[lo4[5]]) | (m6 & S[lo4[6]]) | (m7 & S[lo4[7]]);
    }
    uint64_t n4 = v0 & x5, n5 = v1 & x5, n6 = v2 & x5, n7 = v3 & x5;
    uint64_t T[16];
    T[0] = 0; T[1] = n4; T[2] = n5; T[3] = n4 | n5;
    T[4] = n6; T[5] = n4 | n6; T[6] = n5 | n6; T[7] = T[3] | n6;
    T[8] = n7; T[9] = n4 | n7; T[10] = n5 | n7; T[11] = T[3] | n7;
    T[12] = n6 | n7; T[13] = T[5] | n7; T[14] = T[6] | n7; T[15] = T[7] | n7;
    const uint8_t *hi4 = l->hi4;
    return (m0 & (S[lo4[0]] | T[hi4[0]])) | (m1 & (S[lo4[1]] | T[hi4[1]]))
         | (m2 & (S[lo4[2]] | T[hi4[2]])) | (m3 & (S[lo4[3]] | T[hi4[3]]))
         | (m4 & (S[lo4[4]] | T[hi4[4]])) | (m5 & (S[lo4[5]] | T[hi4[5]]))
         | (m6 & (S[lo4[6]] | T[hi4[6]])) | (m7 & (S[lo4[7]] | T[hi4[7]]));
}

typedef struct { const Aig *a; const Net *n; uint64_t lo, hi, bad_net, first_net; int hn; } Job;

static void *work(void *arg) {
    Job *j = arg;
    const Net *n = j->n;
    int ni = n->ni, nl = n->nl;
    const Lut *lut = n->lut;
    uint64_t *va = malloc(sizeof(uint64_t) * (size_t)(j->a->ni + j->a->na + 1));
    uint64_t *vn = malloc(sizeof(uint64_t) * (size_t)(ni + nl));
    for (int i = 0; i < 6; i++) vn[i] = M6[i];
    for (uint64_t blk = j->lo; blk < j->hi; blk++) {
        eval_aig(j->a, va, blk);
        for (int i = 6; i < ni; i++) vn[i] = ((blk >> (i - 6)) & 1ULL) ? ~0ULL : 0ULL;
        if (blk == j->lo) {
            for (int t = 0; t < nl; t++) vn[ni + t] = eval_one_lut(&lut[t], vn);
        } else {
            uint32_t chg = (uint32_t)(blk ^ (blk - 1));
            for (int t = 0; t < nl; t++) {
                if (lut[t].dep_hi & chg) vn[ni + t] = eval_one_lut(&lut[t], vn);
            }
        }
        uint64_t dn = 0;
        for (int o = 0; o < j->a->no; o++) {
            uint64_t r = va[j->a->outs[o] >> 1] ^ ((j->a->outs[o] & 1) ? ~0ULL : 0ULL);
            dn |= r ^ vn[n->out[o]];
        }
        if (dn) {
            j->bad_net += (uint64_t)__builtin_popcountll(dn);
            if (!j->hn) { j->hn = 1; j->first_net = (blk << 6) | (uint64_t)__builtin_ctzll(dn); }
        }
    }
    free(va); free(vn);
    return NULL;
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: check_sin sin.aig candidate.blif [threads]\n"); return 2; }
    Aig a = load_aig(argv[1]);
    Net n = load_blif(argv[2]);
    if (a.ni != 24 || a.no != 25 || n.ni != 24 || n.no != 25) die("both circuits must have 24 inputs and 25 outputs", NULL);
    int T = argc > 3 ? atoi(argv[3]) : 8;
    if (T < 1 || T > 64) T = 8;
    uint64_t blocks = 1ULL << (24 - 6);
    int big = 0;
    for (int k = 0; k < n.nl; k++) if (n.lut[k].nin > big) big = n.lut[k].nin;
    pthread_t th[64]; Job jobs[64];
    for (int t = 0; t < T; t++) {
        jobs[t] = (Job){ &a, &n, blocks * t / T, blocks * (t + 1) / T, 0, 0, 0 };
        pthread_create(&th[t], NULL, work, &jobs[t]);
    }
    uint64_t bn = 0, fn = 0; int hn = 0;
    for (int t = 0; t < T; t++) {
        pthread_join(th[t], NULL);
        bn += jobs[t].bad_net;
        if (jobs[t].hn && (!hn || jobs[t].first_net < fn)) { hn = 1; fn = jobs[t].first_net; }
    }
    printf("benchmark: %d AND nodes. netlist: %d LUTs, at most %d inputs each, %d levels.\n", a.na, n.nl, big, n.lev);
    printf("input words 0x000000 to 0xffffff (16777216 words)\n");
    if (bn) printf("netlist against benchmark: %llu differ (first 0x%06llx)\n", (unsigned long long)bn, (unsigned long long)fn);
    else    printf("netlist against benchmark: 0 differ\n");
    return bn != 0;
}
