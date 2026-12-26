/*
 * bfs.c — Exact/keyed BFS (Section 5) and multi-threaded 65,536-button sweep (Section 4).
 */

#include "bfs.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static int default_threads(int requested) {
    if (requested > 0) return requested > 16 ? 16 : requested;
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    if (n < 1) n = 1;
    if (n > 16) n = 16;
    return (int)n;
}

typedef struct {
    uint64_t wmask[LIFT_RAM_SIZE / 8]; /* 256 64-bit word masks */
    uint16_t active_words[LIFT_RAM_SIZE / 8];
    int n_active_words;
    uint16_t addrs[LIFT_RAM_SIZE];
    uint8_t masks[LIFT_RAM_SIZE];
    int len;
    int full_ram; /* 1 iff all 2048 bytes have mask 0xFF */
} KeySpec;

static void build_key_spec(const uint8_t byte_mask[LIFT_RAM_SIZE], KeySpec *ks) {
    memset(ks, 0, sizeof(*ks));
    int all_ff = 1;
    for (int a = 0; a < LIFT_RAM_SIZE; a++) {
        if (byte_mask[a] != 0xFFu) all_ff = 0;
        if (byte_mask[a] != 0) {
            ks->addrs[ks->len] = (uint16_t)a;
            ks->masks[ks->len] = byte_mask[a];
            ks->len++;
        }
    }
    memcpy(ks->wmask, byte_mask, LIFT_RAM_SIZE);
    for (int w = 0; w < LIFT_RAM_SIZE / 8; w++) {
        if (ks->wmask[w] != 0) {
            ks->active_words[ks->n_active_words++] = (uint16_t)w;
        }
    }
    ks->full_ram = all_ff;
}

/* A LiftState is 2070 bytes. Odd rows of a batch need not be 8-byte aligned. */
static inline uint64_t ram_word(const uint8_t *ram, int w) {
    uint64_t word;
    memcpy(&word, ram + 8*w, sizeof(word));
    return word;
}

static inline uint64_t hash_key_spec(const uint8_t *ram, const KeySpec *ks) {
    uint64_t h = 14695981039346656037ULL;
    if (ks->full_ram) {
        for (int i = 0; i < LIFT_RAM_SIZE / 8; i++) {
            h ^= ram_word(ram, i);
            h *= 1099511628211ULL;
        }
    } else {
        for (int i = 0; i < ks->n_active_words; i++) {
            int w = ks->active_words[i];
            h ^= (ram_word(ram, w) & ks->wmask[w]);
            h *= 1099511628211ULL;
        }
    }
    h ^= h >> 33;
    h *= 0xFF51AFD7ED558CCDULL;
    h ^= h >> 33;
    return h;
}

static inline int eq_key_spec(const uint8_t *a, const uint8_t *b, const KeySpec *ks) {
    if (ks->full_ram) return memcmp(a, b, LIFT_RAM_SIZE) == 0;
    for (int i = 0; i < ks->n_active_words; i++) {
        int w = ks->active_words[i];
        if (((ram_word(a, w) ^ ram_word(b, w)) & ks->wmask[w]) != 0) return 0;
    }
    return 1;
}

static inline int eq_ram_vs_packed(const uint8_t *ram, const uint64_t *packed, const KeySpec *ks) {
    for (int i = 0; i < ks->n_active_words; i++) {
        int w = ks->active_words[i];
        if ((ram_word(ram, w) & ks->wmask[w]) != packed[i]) return 0;
    }
    return 1;
}

static inline void pack_key_words(const uint8_t *ram, const KeySpec *ks, uint64_t *dst) {
    for (int i = 0; i < ks->n_active_words; i++) {
        int w = ks->active_words[i];
        dst[i] = ram_word(ram, w) & ks->wmask[w];
    }
}

/* ==================== Section 5: Exact & Budgeted BFS ==================== */

typedef struct {
    uint32_t idx;
    uint32_t h32;
} HtSlot;

typedef struct {
    LiftState *states;
    size_t count;
    size_t cap;

    HtSlot *slots;
    size_t ht_cap;

    const KeySpec *ks;
    size_t max_bytes;
    size_t fixed_overhead;
    int oom;
} LayerSet;

static int ls_init(LayerSet *ls, const KeySpec *ks, size_t max_bytes, size_t fixed_overhead) {
    memset(ls, 0, sizeof(*ls));
    ls->ks = ks;
    ls->max_bytes = max_bytes;
    ls->fixed_overhead = fixed_overhead;

    ls->cap = 1024;
    ls->ht_cap = 4096;
    if (fixed_overhead + ls->cap * sizeof(LiftState) + ls->ht_cap * sizeof(HtSlot) > max_bytes) {
        ls->oom = 1;
        return -1;
    }
    ls->states = (LiftState *)malloc(ls->cap * sizeof(LiftState));
    ls->slots = (HtSlot *)calloc(ls->ht_cap, sizeof(HtSlot));
    if (!ls->states || !ls->slots) {
        free(ls->states);
        free(ls->slots);
        ls->states = NULL;
        ls->slots = NULL;
        ls->oom = 1;
        return -1;
    }
    return 0;
}

static void ls_free_ht(LayerSet *ls) {
    free(ls->slots);
    ls->slots = NULL;
    ls->ht_cap = 0;
}

static void ls_free_all(LayerSet *ls) {
    free(ls->states);
    free(ls->slots);
    memset(ls, 0, sizeof(*ls));
}

static int ls_rehash(LayerSet *ls, size_t new_ht_cap) {
    size_t cur_state_bytes = ls->cap * sizeof(LiftState);
    if (ls->fixed_overhead + cur_state_bytes + new_ht_cap * sizeof(HtSlot) > ls->max_bytes) {
        ls->oom = 1;
        return -1;
    }
    HtSlot *ns = (HtSlot *)calloc(new_ht_cap, sizeof(HtSlot));
    if (!ns) {
        ls->oom = 1;
        return -1;
    }
    size_t mask = new_ht_cap - 1;
    for (size_t i = 0; i < ls->count; i++) {
        uint64_t h = hash_key_spec(ls->states[i].ram, ls->ks);
        uint32_t h32 = (uint32_t)(h >> 32);
        size_t pos = (size_t)h & mask;
        while (ns[pos].idx != 0) pos = (pos + 1) & mask;
        ns[pos].idx = (uint32_t)(i + 1);
        ns[pos].h32 = h32;
    }
    free(ls->slots);
    ls->slots = ns;
    ls->ht_cap = new_ht_cap;
    return 0;
}

static int ls_insert(LayerSet *ls, const LiftState *st) {
    if (ls->oom) return -1;
    uint64_t h = hash_key_spec(st->ram, ls->ks);
    uint32_t h32 = (uint32_t)(h >> 32);
    size_t mask = ls->ht_cap - 1;
    size_t pos = (size_t)h & mask;
    while (ls->slots[pos].idx != 0) {
        if (ls->slots[pos].h32 == h32) {
            const LiftState *ex = &ls->states[ls->slots[pos].idx - 1];
            if (eq_key_spec(ex->ram, st->ram, ls->ks)) {
                return 0;
            }
        }
        pos = (pos + 1) & mask;
    }

    if (ls->count == ls->cap) {
        size_t ht_bytes = ls->ht_cap * sizeof(HtSlot);
        size_t avail = (ls->max_bytes > ls->fixed_overhead + ht_bytes)
                       ? (ls->max_bytes - ls->fixed_overhead - ht_bytes) : 0;
        size_t max_states = avail / sizeof(LiftState);
        if (max_states <= ls->cap) {
            ls->oom = 1;
            return -1;
        }
        size_t new_cap = ls->cap + (ls->cap < 32768 ? ls->cap : ls->cap / 2);
        if (new_cap > max_states) new_cap = max_states;
        LiftState *tmp = (LiftState *)realloc(ls->states, new_cap * sizeof(LiftState));
        if (!tmp) {
            ls->oom = 1;
            return -1;
        }
        ls->states = tmp;
        ls->cap = new_cap;
    }

    if ((ls->count + 1) * 8 >= ls->ht_cap * 5) {
        if (ls_rehash(ls, ls->ht_cap * 2) != 0) {
            return -1;
        }
        mask = ls->ht_cap - 1;
        pos = (size_t)h & mask;
        while (ls->slots[pos].idx != 0) pos = (pos + 1) & mask;
    }

    ls->states[ls->count] = *st;
    ls->slots[pos].idx = (uint32_t)(ls->count + 1);
    ls->slots[pos].h32 = h32;
    ls->count++;
    return 1;
}

typedef struct {
    const LiftRom *rom;
    const BfsConfig *cfg;
    const LiftState *cur_states;
    size_t cur_count;
    int depth;
    const KeySpec *ks;

    pthread_mutex_t mu;
    size_t next_idx;
    LayerSet *next_set;
    uint64_t expanded;
    uint64_t pruned;
    uint64_t dups;
    LiftError first_err;
} BfsShared;

static void *bfs_worker(void *arg) {
    BfsShared *sh = (BfsShared *)arg;
    LiftState local_buf[256];
    uint64_t local_h[256];
    const size_t BATCH = 16;

    for (;;) {
        size_t start_i, end_i;
        pthread_mutex_lock(&sh->mu);
        if (sh->next_set->oom || sh->first_err != LIFT_OK || sh->next_idx >= sh->cur_count) {
            pthread_mutex_unlock(&sh->mu);
            break;
        }
        start_i = sh->next_idx;
        end_i = start_i + BATCH;
        if (end_i > sh->cur_count) end_i = sh->cur_count;
        sh->next_idx = end_i;
        pthread_mutex_unlock(&sh->mu);

        uint64_t loc_exp = 0, loc_pruned = 0, loc_dup = 0;

        for (size_t pi = start_i; pi < end_i; pi++) {
            const LiftState *parent = &sh->cur_states[pi];
            int n_loc = 0;
            uint16_t ht_idx[512];
            memset(ht_idx, 0, sizeof(ht_idx));

            for (int p1 = 0; p1 < 256; p1++) {
                LiftState child = *parent;
                LiftError err = lift_step_fast(sh->rom, &child, (uint8_t)p1, 0u);
                loc_exp++;
                if (__builtin_expect(err != LIFT_OK, 0)) {
                    pthread_mutex_lock(&sh->mu);
                    if (sh->first_err == LIFT_OK) sh->first_err = err;
                    pthread_mutex_unlock(&sh->mu);
                    return NULL;
                }
                if (sh->cfg->use_budget) {
                    uint16_t pos = (uint16_t)(((uint16_t)child.ram[sh->cfg->pos_hi_addr] << 8) |
                                              child.ram[sh->cfg->pos_lo_addr]);
                    uint16_t ref = sh->cfg->ref_pos[sh->depth];
                    if ((int64_t)pos + sh->cfg->budget_W < ref) {
                        loc_pruned++;
                        continue;
                    }
                }
                uint64_t h = hash_key_spec(child.ram, sh->ks);
                uint32_t slot = (uint32_t)h & 511u;
                int dup = 0;
                while (ht_idx[slot] != 0) {
                    int k = ht_idx[slot] - 1;
                    if (local_h[k] == h && eq_key_spec(local_buf[k].ram, child.ram, sh->ks)) {
                        dup = 1;
                        break;
                    }
                    slot = (slot + 1u) & 511u;
                }
                if (dup) {
                    loc_dup++;
                } else {
                    local_buf[n_loc] = child;
                    local_h[n_loc] = h;
                    ht_idx[slot] = (uint16_t)(n_loc + 1);
                    n_loc++;
                }
            }

            pthread_mutex_lock(&sh->mu);
            sh->expanded += loc_exp; loc_exp = 0;
            sh->pruned += loc_pruned; loc_pruned = 0;
            sh->dups += loc_dup; loc_dup = 0;
            if (!sh->next_set->oom) {
                for (int k = 0; k < n_loc; k++) {
                    int rc = ls_insert(sh->next_set, &local_buf[k]);
                    if (rc == 0) sh->dups++;
                    else if (rc < 0) break;
                }
            }
            int stop = sh->next_set->oom || sh->first_err != LIFT_OK;
            pthread_mutex_unlock(&sh->mu);
            if (stop) return NULL;
        }
    }
    return NULL;
}

static void cpu_layer(BfsShared *sh, int nthreads) {
    if ((size_t)nthreads > sh->cur_count) nthreads = (int)sh->cur_count;
    pthread_mutex_init(&sh->mu, NULL);
    pthread_t tids[16];
    int created = 0;
    while (created < nthreads - 1 &&
           !pthread_create(&tids[created], NULL, bfs_worker, sh)) created++;
    bfs_worker(sh);
    for (int i = 0; i < created; i++) pthread_join(tids[i], NULL);
    pthread_mutex_destroy(&sh->mu);
}

static int all_ok(const uint8_t *status, size_t n) {
    unsigned errors = 0;
    for (size_t i = 0; i < n; i++) errors |= status[i];
    return errors == LIFT_OK;
}

/* The common case has long runs of duplicates. Scan them a vector at a
 * time with memchr, after checking that no lane failed or needs pruning. */
static size_t collect_batch(BfsShared *sh, const uint8_t *marks, size_t n, uint32_t *ids,
                            size_t available, uint16_t *max_pos) {
    size_t count = 0;
    if (!sh->cfg->use_budget && n <= available && all_ok(marks, n)) {
        const uint8_t *dups = marks + n;
        for (size_t i = 0; i < n; i++) {
            if (dups[i]) {
                const uint8_t *winner = memchr(dups + i, 0, n - i);
                if (!winner) break;
                i = (size_t)(winner - dups);
            }
            ids[count++] = (uint32_t)i;
        }
        sh->expanded += n;
        sh->dups += n - count;
        return count;
    }
    for (size_t i = 0; i < n; i++) {
        sh->expanded++;
        if (marks[i] == GPU_PRUNED) sh->pruned++;
        else if (marks[i] != LIFT_OK) {
            sh->first_err = (LiftError)marks[i];
            break;
        } else if (marks[n + i]) sh->dups++;
        else if (count >= available) {
            sh->next_set->oom = 1;
            sh->next_idx += i / 256;
            break;
        } else {
            ids[count++] = (uint32_t)i;
            if (sh->cfg->use_budget) {
                uint16_t pos = (uint16_t)(marks[2*n+i] * 256u + marks[3*n+i]);
                if (pos > *max_pos) *max_pos = pos;
            }
        }
    }
    return count;
}

/* The input is the host layer on entry to the GPU path. From the second
 * layer on, both frontiers live on the GPU. Only status, progress bytes
 * and winner indices cross the bus, in serial (parent, pad) order. */
static int gpu_layer(BfsShared *sh, LiftGpu *gpu, uint16_t *max_pos) {
    const BfsConfig *cfg = sh->cfg;
    int64_t cutoff = cfg->use_budget ? (int64_t)cfg->ref_pos[sh->depth] - cfg->budget_W : 0;
    unsigned min_pos = cutoff <= 0 ? 0 : cutoff > 65535 ? 65536 : (unsigned)cutoff;
    unsigned hi = cfg->use_budget ? cfg->pos_hi_addr : LIFT_RAM_SIZE;
    LayerSet *next = sh->next_set;
    size_t capacity = gpu_capacity(gpu);
    if (gpu_begin_layer(gpu, sh->cur_count)) return -1;
    while (sh->next_idx < sh->cur_count) {
        size_t remaining = sh->cur_count - sh->next_idx;
        size_t batch = gpu_batch_parents(gpu, sh->next_idx, next->count);
        size_t parents = remaining < batch ? remaining : batch;
        const uint8_t *marks = gpu_expand(gpu, sh->cur_states, sh->next_idx, parents,
                                          0, hi, cfg->pos_lo_addr, min_pos);
        if (!marks) return -1;
        size_t available = capacity - remaining - next->count;
        size_t count = collect_batch(sh, marks, parents * 256, gpu_winners(gpu), available, max_pos);
        if (next->oom || sh->first_err != LIFT_OK) {
            next->count += count;
            return 0;
        }
        if (gpu_commit(gpu, next->count, count)) return -1;
        next->count += count;
        sh->next_idx += parents;
    }
    return gpu_end_layer(gpu);
}

static void print_config(FILE *out, const BfsConfig *cfg, const KeySpec *ks, int threads) {
    int key_bits = 0;
    for (int i = 0; i < ks->len; i++) key_bits += __builtin_popcount((unsigned)ks->masks[i]);
    fprintf(out, "bfs_config: key_bytes=%d key_bits=%d max_depth=%d max_mem_mb=%zu threads=%d budget=%s",
            ks->len, key_bits, cfg->max_depth, cfg->max_mem_bytes / (1024u * 1024u), threads,
            cfg->use_budget ? "yes" : "no");
    if (cfg->use_budget)
        fprintf(out, " pos=%04X:%04X W=%d", cfg->pos_hi_addr, cfg->pos_lo_addr, cfg->budget_W);
    fprintf(out, "\ndepth 0 states 1\n");
    fflush(out);
}

static void print_layer(FILE *out, const BfsShared *sh, const LiftGpu *gpu,
                        double dt, uint16_t max_pos) {
    const LayerSet *next = sh->next_set;
    const BfsConfig *cfg = sh->cfg;
    size_t bytes = gpu ? gpu_layer_bytes(gpu, next->count)
                       : (sh->cur_count + next->cap) * sizeof(LiftState) + next->ht_cap * sizeof(HtSlot);
    size_t peak_mb = bytes / (1024u * 1024u);
    if (next->oom) {
        fprintf(out, "depth %d OOM_PARTIAL states>=%zu parents_done=%zu/%zu expanded=%llu pruned=%llu dups=%llu peak_mb=%zu time=%.2fs\n",
                sh->depth, next->count, sh->next_idx, sh->cur_count,
                (unsigned long long)sh->expanded, (unsigned long long)sh->pruned,
                (unsigned long long)sh->dups, peak_mb, dt);
        fflush(out);
        return;
    }
    fprintf(out, "depth %d states %zu expanded %llu pruned %llu dups %llu peak_mb %zu time %.3fs",
            sh->depth, next->count, (unsigned long long)sh->expanded, (unsigned long long)sh->pruned,
            (unsigned long long)sh->dups, peak_mb, dt);
    if (cfg->use_budget && next->count) {
        for (size_t i = 0; !gpu && i < next->count; i++) {
            const uint8_t *ram = next->states[i].ram;
            uint16_t pos = (uint16_t)(ram[cfg->pos_hi_addr] * 256u + ram[cfg->pos_lo_addr]);
            if (pos > max_pos) max_pos = pos;
        }
        fprintf(out, " ref_pos %u max_pos %u", cfg->ref_pos[sh->depth], max_pos);
    }
    fprintf(out, "\n");
    fflush(out);
}

int bfs_run(const LiftRom *rom, const LiftState *start_state, const BfsConfig *cfg, FILE *out) {
    KeySpec ks;
    build_key_spec(cfg->key_byte_mask, &ks);
    int nthreads = default_threads(cfg->num_threads);
    LiftState *cur = NULL;
    size_t host_bytes = 0;
    size_t count = 1;
    LiftGpu *gpu = NULL;
    LiftBackend mode = cfg->backend;
    int rc = 0;
    print_config(out, cfg, &ks, nthreads);

    for (int d = 1; count && d <= cfg->max_depth; d++) {
        double t0 = now_sec();
        /* Avoid driver startup for narrow searches and small final layers.
         * Once opened, the device owns all subsequent frontiers. */
        int try_auto = count >= 32 && (d < cfg->max_depth || count >= 2048);
        if (!gpu && mode != LIFT_CPU && cfg->max_mem_bytes > host_bytes &&
            (mode != LIFT_AUTO || try_auto)) {
            /* The CPU frontier stays alive until the first GPU layer finishes. */
            size_t limit = cfg->max_mem_bytes - host_bytes;
            gpu = gpu_open(mode, rom, cfg->key_byte_mask, NULL, limit, 0);
            if (!gpu && mode != LIFT_AUTO) {
                rc = -1;
                break;
            }
            if (!gpu) mode = LIFT_CPU;
        }
        LayerSet next = {0};
        size_t cur_bytes = cur ? host_bytes : count * sizeof(*cur);
        if (gpu ? count >= gpu_capacity(gpu) : ls_init(&next, &ks, cfg->max_mem_bytes, cur_bytes)) {
            fprintf(out, "depth %d OOM before start (cur_bytes=%zu)\n", d, cur_bytes);
            break;
        }
        BfsShared sh = { .rom = rom, .cfg = cfg, .cur_states = d == 1 ? start_state : cur, .cur_count = count,
                         .depth = d, .ks = &ks, .next_set = &next };
        uint16_t max_pos = 0;
        if (gpu) rc = gpu_layer(&sh, gpu, &max_pos);
        else cpu_layer(&sh, nthreads);
        if (rc || sh.first_err != LIFT_OK) {
            fprintf(out, "depth %d ERROR: %s\n", d,
                    rc ? "GPU expansion failed" : lift_error_name(sh.first_err));
            rc = -1;
        } else print_layer(out, &sh, gpu, now_sec() - t0, max_pos);
        if (rc || next.oom || !next.count) {
            ls_free_all(&next);
            break;
        }
        ls_free_ht(&next);
        free(cur);
        count = next.count;
        cur = next.states;
        if (cur) {
            LiftState *smaller = realloc(cur, count * sizeof(*cur));
            host_bytes = (smaller ? count : next.cap) * sizeof(*cur);
            if (smaller) cur = smaller;
        }
    }
    gpu_close(gpu);
    free(cur);
    return rc;
}

/* ==================== Section 4: 65,536-Button Sweep ==================== */

#define BTN_HT_SIZE (1u << 17)

typedef struct {
    uint32_t gen;
    uint32_t idx;
    uint32_t h32;
} BtnSlot;

typedef struct {
    BtnSlot *ht;
    uint64_t *pool;
    size_t pool_cap;
    size_t words_per_key;
    uint32_t gen;
    uint32_t distinct;
    const KeySpec *ks;
} BtnTable;

static int bt_init(BtnTable *bt, const KeySpec *ks) {
    memset(bt, 0, sizeof(*bt));
    bt->ks = ks;
    bt->words_per_key = (size_t)(ks->n_active_words ? ks->n_active_words : 1);
    bt->pool_cap = 1024;
    bt->ht = (BtnSlot *)calloc(BTN_HT_SIZE, sizeof(BtnSlot));
    bt->pool = (uint64_t *)malloc(bt->pool_cap * bt->words_per_key * sizeof(uint64_t));
    if (bt->ht && bt->pool) return 0;
    free(bt->ht);
    free(bt->pool);
    return -1;
}

static void bt_free(BtnTable *bt) {
    free(bt->ht);
    free(bt->pool);
}

static void bt_reset(BtnTable *bt) {
    bt->gen++;
    if (bt->gen == 0) {
        memset(bt->ht, 0, BTN_HT_SIZE * sizeof(BtnSlot));
        bt->gen = 1;
    }
    bt->distinct = 0;
}

static int bt_add(BtnTable *bt, const uint8_t *ram) {
    uint64_t h = hash_key_spec(ram, bt->ks);
    uint32_t h32 = (uint32_t)(h >> 32);
    uint32_t slot = (uint32_t)h & (BTN_HT_SIZE - 1u);
    while (bt->ht[slot].gen == bt->gen) {
        if (bt->ht[slot].h32 == h32 &&
            eq_ram_vs_packed(ram, bt->pool + (size_t)bt->ht[slot].idx * bt->words_per_key, bt->ks)) {
            return 0;
        }
        slot = (slot + 1u) & (BTN_HT_SIZE - 1u);
    }
    if (bt->distinct == bt->pool_cap) {
        bt->pool_cap *= 2;
        uint64_t *np = (uint64_t *)realloc(bt->pool, bt->pool_cap * bt->words_per_key * sizeof(uint64_t));
        if (!np) return -1;
        bt->pool = np;
    }
    pack_key_words(ram, bt->ks, bt->pool + (size_t)bt->distinct * bt->words_per_key);
    bt->ht[slot].gen = bt->gen;
    bt->ht[slot].idx = bt->distinct;
    bt->ht[slot].h32 = h32;
    bt->distinct++;
    return 1;
}

typedef struct {
    const LiftRom *rom;
    const LiftState *states;
    size_t nsteps;
    KeySpec ks1;
    KeySpec ks2;
    int has_ks2;

    uint32_t *out_65536;
    uint32_t *out_256;
    uint32_t *out2_65536;
    uint32_t *out2_256;

    pthread_mutex_t mu;
    size_t next_step;
    size_t done_steps;
    double t0;
    FILE *progress_out;
    LiftError first_err;
} BtnShared;

static void buttons_progress(BtnShared *sh) {
    sh->done_steps++;
    if (sh->progress_out && (sh->done_steps % 500 == 0 || sh->done_steps == sh->nsteps)) {
        double dt = now_sec() - sh->t0;
        fprintf(sh->progress_out, "buttons progress: %zu/%zu steps (%.1fs, %.1f steps/s)\n",
                sh->done_steps, sh->nsteps, dt, (double)sh->done_steps / (dt > 1e-6 ? dt : 1e-6));
        fflush(sh->progress_out);
    }
}

static int gpu_buttons(BtnShared *sh, LiftGpu *gpu) {
    size_t batch = gpu_batch_size(gpu) / 65536;
    for (size_t s = 0; s < sh->nsteps; s += batch) {
        size_t steps = sh->nsteps - s < batch ? sh->nsteps - s : batch;
        const uint8_t *marks = gpu_expand(gpu, sh->states, s, steps, 1, 0, 0, 0);
        if (!marks) return -1;
        size_t n = steps * 65536;
        for (size_t k = 0; k < steps; k++) {
            uint32_t a = 0, b = 0;
            for (size_t pad = 0; pad < 65536; pad++) {
                size_t i = k * 65536 + pad;
                if (marks[i] != LIFT_OK) {
                    fprintf(stderr, "buttons step %zu input %04zx: %s\n", s + k + 1, pad,
                            lift_error_name((LiftError)marks[i]));
                    return -1;
                }
                a += !marks[n + i];
                if (sh->has_ks2) b += !marks[2*n + i];
                if (pad == 255) {
                    if (sh->out_256) sh->out_256[s + k] = a;
                    if (sh->has_ks2 && sh->out2_256) sh->out2_256[s + k] = b;
                }
            }
            sh->out_65536[s + k] = a;
            if (sh->has_ks2) sh->out2_65536[s + k] = b;
            buttons_progress(sh);
        }
    }
    return 0;
}

static void *buttons_worker(void *arg) {
    BtnShared *sh = (BtnShared *)arg;
    BtnTable bt1, bt2;
    if (bt_init(&bt1, &sh->ks1) != 0) return NULL;
    if (sh->has_ks2 && bt_init(&bt2, &sh->ks2) != 0) {
        bt_free(&bt1);
        return NULL;
    }

    for (;;) {
        size_t s;
        pthread_mutex_lock(&sh->mu);
        if (sh->first_err != LIFT_OK || sh->next_step >= sh->nsteps) {
            pthread_mutex_unlock(&sh->mu);
            break;
        }
        s = sh->next_step++;
        pthread_mutex_unlock(&sh->mu);

        const LiftState *base = &sh->states[s];
        bt_reset(&bt1);
        if (sh->has_ks2) bt_reset(&bt2);
        uint32_t d1_256 = 0, d2_256 = 0;

        for (int p2 = 0; p2 < 256; p2++) {
            for (int p1 = 0; p1 < 256; p1++) {
                LiftState st = *base;
                LiftError err = lift_step_fast(sh->rom, &st, (uint8_t)p1, (uint8_t)p2);
                if (__builtin_expect(err != LIFT_OK, 0)) {
                    pthread_mutex_lock(&sh->mu);
                    if (sh->first_err == LIFT_OK) sh->first_err = err;
                    pthread_mutex_unlock(&sh->mu);
                    goto cleanup;
                }
                if (bt_add(&bt1, st.ram) < 0) goto cleanup;
                if (sh->has_ks2 && bt_add(&bt2, st.ram) < 0) goto cleanup;
            }
            if (p2 == 0) {
                d1_256 = bt1.distinct;
                if (sh->has_ks2) d2_256 = bt2.distinct;
            }
        }

        sh->out_65536[s] = bt1.distinct;
        if (sh->out_256) sh->out_256[s] = d1_256;
        if (sh->has_ks2) {
            sh->out2_65536[s] = bt2.distinct;
            if (sh->out2_256) sh->out2_256[s] = d2_256;
        }

        pthread_mutex_lock(&sh->mu);
        buttons_progress(sh);
        pthread_mutex_unlock(&sh->mu);
    }

cleanup:
    bt_free(&bt1);
    if (sh->has_ks2) bt_free(&bt2);
    return NULL;
}

static int cpu_buttons(BtnShared *sh, int num_threads) {
    int nt = default_threads(num_threads);
    if (sh->nsteps < (size_t)nt) nt = (int)sh->nsteps;
    pthread_t tids[16];
    int created = 0;
    pthread_mutex_init(&sh->mu, NULL);
    while (created < nt - 1 &&
           !pthread_create(&tids[created], NULL, buttons_worker, sh)) created++;
    buttons_worker(sh);
    for (int i = 0; i < created; i++) pthread_join(tids[i], NULL);
    pthread_mutex_destroy(&sh->mu);
    return sh->first_err == LIFT_OK && sh->done_steps == sh->nsteps ? 0 : -1;
}

int buttons_sweep_on(const LiftRom *rom, const LiftState *init_state,
                  const uint8_t *step_p1, const uint8_t *step_p2, size_t nsteps,
                  const uint8_t key_byte_mask[LIFT_RAM_SIZE],
                  const uint8_t *key_byte_mask2,
                  int num_threads,
                  uint32_t *distinct_65536_out, uint32_t *distinct_256_out,
                  uint32_t *distinct2_65536_out, uint32_t *distinct2_256_out,
                  FILE *progress_out, LiftBackend backend) {
    LiftState *states = (LiftState *)malloc(nsteps * sizeof(LiftState));
    if (!states) return -1;

    LiftState cur = *init_state;
    for (size_t s = 0; s < nsteps; s++) {
        states[s] = cur;
        LiftError err = lift_step_fast(rom, &cur, step_p1[s], step_p2[s]);
        if (err != LIFT_OK) {
            free(states);
            return -1;
        }
    }

    BtnShared sh;
    memset(&sh, 0, sizeof(sh));
    sh.rom = rom;
    sh.states = states;
    sh.nsteps = nsteps;
    build_key_spec(key_byte_mask, &sh.ks1);
    if (key_byte_mask2 && distinct2_65536_out) {
        build_key_spec(key_byte_mask2, &sh.ks2);
        sh.has_ks2 = 1;
    }
    sh.out_65536 = distinct_65536_out;
    sh.out_256 = distinct_256_out;
    sh.out2_65536 = distinct2_65536_out;
    sh.out2_256 = distinct2_256_out;
    sh.t0 = now_sec();
    sh.progress_out = progress_out;
    if (backend == LIFT_AUTO && nsteps < 8) backend = LIFT_CPU;
    LiftGpu *gpu = gpu_open(backend, rom, key_byte_mask, sh.has_ks2 ? key_byte_mask2 : NULL, 0, nsteps);
    int rc = -1;
    if (gpu) rc = gpu_buttons(&sh, gpu);
    else if (backend == LIFT_CPU || backend == LIFT_AUTO) rc = cpu_buttons(&sh, num_threads);
    gpu_close(gpu);
    free(states);
    return rc;
}

int buttons_sweep(const LiftRom *rom, const LiftState *init_state,
                  const uint8_t *step_p1, const uint8_t *step_p2, size_t nsteps,
                  const uint8_t key_byte_mask[LIFT_RAM_SIZE], const uint8_t *key_byte_mask2,
                  int num_threads, uint32_t *distinct_65536_out, uint32_t *distinct_256_out,
                  uint32_t *distinct2_65536_out, uint32_t *distinct2_256_out,
                  FILE *progress_out) {
    return buttons_sweep_on(rom, init_state, step_p1, step_p2, nsteps, key_byte_mask,
                            key_byte_mask2, num_threads, distinct_65536_out, distinct_256_out,
                            distinct2_65536_out, distinct2_256_out, progress_out, LIFT_CPU);
}
