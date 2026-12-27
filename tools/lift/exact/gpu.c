/* GPU support for the untrusted C exploration tool only. */
#include "gpu.h"

#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Minimal OpenCL 1.2 ABI. Bazzite includes the NVIDIA driver and ICD loader
 * but no SDK headers. Resolve only these symbols when a search requests a GPU.
 * https://github.com/KhronosGroup/OpenCL-Headers/blob/main/CL/cl.h */
typedef struct _cl_platform_id *cl_platform_id;
typedef struct _cl_device_id *cl_device_id;
typedef struct _cl_context *cl_context;
typedef struct _cl_command_queue *cl_command_queue;
typedef struct _cl_program *cl_program;
typedef struct _cl_kernel *cl_kernel;
typedef struct _cl_mem *cl_mem;
typedef struct _cl_event *cl_event;

enum {
    CL_MEM_OBJECT_ALLOCATION_FAILURE = -4,
    CL_DEVICE_TYPE_GPU = 4,
    CL_DEVICE_MAX_MEM_ALLOC_SIZE = 0x1010,
    CL_DEVICE_ENDIAN_LITTLE = 0x1026,
    CL_DEVICE_NAME = 0x102b,
    CL_PROGRAM_BUILD_LOG = 0x1183,
    CL_MEM_READ_WRITE = 1,
    CL_MEM_READ_ONLY = 4,
    CL_MEM_COPY_HOST_PTR = 32,
    CL_TRUE = 1
};

#define CL_FUNCTIONS(F) \
    F(int, GetPlatformIDs, (unsigned, cl_platform_id *, unsigned *)) \
    F(int, GetDeviceIDs, (cl_platform_id, uint64_t, unsigned, cl_device_id *, unsigned *)) \
    F(int, GetDeviceInfo, (cl_device_id, unsigned, size_t, void *, size_t *)) \
    F(cl_context, CreateContext, (const intptr_t *, unsigned, const cl_device_id *, \
        void (*)(const char *, const void *, size_t, void *), void *, int *)) \
    F(cl_command_queue, CreateCommandQueue, (cl_context, cl_device_id, uint64_t, int *)) \
    F(cl_program, CreateProgramWithSource, (cl_context, unsigned, const char **, const size_t *, int *)) \
    F(int, BuildProgram, (cl_program, unsigned, const cl_device_id *, const char *, \
        void (*)(cl_program, void *), void *)) \
    F(int, GetProgramBuildInfo, (cl_program, cl_device_id, unsigned, size_t, void *, size_t *)) \
    F(cl_kernel, CreateKernel, (cl_program, const char *, int *)) \
    F(cl_mem, CreateBuffer, (cl_context, uint64_t, size_t, void *, int *)) \
    F(int, SetKernelArg, (cl_kernel, unsigned, size_t, const void *)) \
    F(int, EnqueueNDRangeKernel, (cl_command_queue, cl_kernel, unsigned, const size_t *, \
        const size_t *, const size_t *, unsigned, const cl_event *, cl_event *)) \
    F(int, EnqueueWriteBuffer, (cl_command_queue, cl_mem, unsigned, size_t, size_t, \
        const void *, unsigned, const cl_event *, cl_event *)) \
    F(int, EnqueueReadBuffer, (cl_command_queue, cl_mem, unsigned, size_t, size_t, \
        void *, unsigned, const cl_event *, cl_event *)) \
    F(int, EnqueueFillBuffer, (cl_command_queue, cl_mem, const void *, size_t, size_t, \
        size_t, unsigned, const cl_event *, cl_event *)) \
    F(int, Finish, (cl_command_queue)) \
    F(int, ReleaseKernel, (cl_kernel)) \
    F(int, ReleaseMemObject, (cl_mem)) \
    F(int, ReleaseProgram, (cl_program)) \
    F(int, ReleaseCommandQueue, (cl_command_queue)) \
    F(int, ReleaseContext, (cl_context))

static const char source[] =
#include <search.inc>
;

_Static_assert(sizeof(LiftState) == 2070, "search.cl state layout");
_Static_assert(sizeof(LiftRom) == 40965, "search.cl ROM layout");

enum { ROM, PARENTS, MARKS, MASK, MASK2, TABLE, IDS, OUTPUT, LOCATIONS, ARENA, NBUFS = ARENA + 4 };
enum { EXPAND, DEDUP, GATHER, COMPACT, NKERNELS };
enum { ROW_BYTES = (sizeof(LiftState) + 15) & ~15, READ_BLOCK = 4096, TILE = 32 };

struct LiftGpu {
    void *lib;
#define DECLARE(type, name, args) type (*name) args;
    CL_FUNCTIONS(DECLARE)
#undef DECLARE
    cl_context ctx;
    cl_command_queue queue;
    cl_program program;
    cl_kernel kernel[NKERNELS];
    cl_mem buf[NBUFS];
    size_t batch, slots, max_slots, read_size;
    size_t fixed_bytes, current, peak, in_use;
    uint32_t rows, head, scratch;
    uint8_t *marks;
    uint32_t *ids;
    LiftState *states, *parents;
    const LiftRom *check;
    uint64_t checked;
};

size_t gpu_batch_size(const LiftGpu *g) { return g->batch; }
/* Reserve one final 256-input batch plus alignment. Otherwise allow space
 * for both a batch and all its children surviving compaction. */
size_t gpu_capacity(const LiftGpu *g) { return g->rows - 256 - (TILE - 1); }
size_t gpu_batch_parents(const LiftGpu *g, size_t processed, size_t kept) {
    size_t room = g->rows - (g->current - processed) - kept - (TILE - 1);
    size_t parents = room / (2 * 256);
    if (!parents) return 1;
    return parents < g->batch / 256 ? parents : g->batch / 256;
}
uint32_t *gpu_winners(LiftGpu *g) { return g->ids; }
size_t gpu_layer_bytes(const LiftGpu *g, size_t kept) {
    size_t live = g->in_use + kept;
    return g->fixed_bytes + (live > g->peak ? live : g->peak) * ROW_BYTES;
}

static int load_api(LiftGpu *g) {
    g->lib = dlopen("libOpenCL.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!g->lib) return -1;
#define LOAD(type, name, args) \
    if (!(g->name = (type (*) args)dlsym(g->lib, "cl" #name))) return -1;
    CL_FUNCTIONS(LOAD)
#undef LOAD
    return 0;
}

static void release_buffers(LiftGpu *g) {
    for (int i = 0; i < NBUFS; i++) {
        if (g->buf[i]) g->ReleaseMemObject(g->buf[i]);
        g->buf[i] = NULL;
    }
}

void gpu_close(LiftGpu *g) {
    if (!g) return;
    if (g->checked)
        fprintf(stderr, "gpu: checked %llu transitions against CPU\n", (unsigned long long)g->checked);
    release_buffers(g);
    for (int i = 0; i < NKERNELS; i++)
        if (g->kernel[i]) g->ReleaseKernel(g->kernel[i]);
    if (g->program) g->ReleaseProgram(g->program);
    if (g->queue) g->ReleaseCommandQueue(g->queue);
    if (g->ctx) g->ReleaseContext(g->ctx);
    if (g->lib) dlclose(g->lib);
    free(g->marks);
    free(g->ids);
    free(g->states);
    free(g->parents);
    free(g);
}

/* Prefer the 5090 over an integrated GPU, regardless of ICD ordering. Only
 * --gpu / --gpu-check opt in to a different GPU. Never select a CPU ICD. */
static cl_device_id find_device(LiftGpu *g, LiftBackend mode) {
    cl_platform_id platforms[16];
    cl_device_id devices[16], first = NULL;
    unsigned np = 0, nd;
    if (load_api(g) || g->GetPlatformIDs(16, platforms, &np)) return NULL;
    for (unsigned p = 0; p < np && p < 16; p++) {
        if (g->GetDeviceIDs(platforms[p], CL_DEVICE_TYPE_GPU, 16, devices, &nd)) continue;
        for (unsigned d = 0; d < nd && d < 16; d++) {
            char name[256];
            if (g->GetDeviceInfo(devices[d], CL_DEVICE_NAME, sizeof(name), name, NULL)) continue;
            if (strstr(name, "RTX 5090")) return devices[d];
            if (!first && mode != LIFT_AUTO) first = devices[d];
        }
    }
    return first;
}

static int compile_kernels(LiftGpu *g, cl_device_id dev) {
    int err;
    g->ctx = g->CreateContext(NULL, 1, &dev, NULL, NULL, &err);
    if (!g->ctx) return err;
    g->queue = g->CreateCommandQueue(g->ctx, dev, 0, &err);
    if (!g->queue) return err;
    const char *src = source;
    g->program = g->CreateProgramWithSource(g->ctx, 1, &src, NULL, &err);
    if (!g->program) return err;
    err = g->BuildProgram(g->program, 1, &dev, "-cl-std=CL1.2", NULL, NULL);
    if (err) {
        char log[16384] = {0};
        g->GetProgramBuildInfo(g->program, dev, CL_PROGRAM_BUILD_LOG, sizeof(log), log, NULL);
        fprintf(stderr, "gpu: kernel compilation failed\n%s\n", log);
        return err;
    }
    const char *names[] = {"expand", "dedup", "gather", "compact"};
    for (int k = 0; k < NKERNELS; k++) {
        g->kernel[k] = g->CreateKernel(g->program, names[k], &err);
        if (!g->kernel[k]) return err;
    }
    return 0;
}

static size_t table_size(size_t rows) {
    size_t slots = 1;
    while (slots < 2 * rows) slots *= 2;
    return slots;
}

/* The arena is a circular queue. Budget the table, device buffers and host staging up front.
 * This includes the extra readback buffers used only by --gpu-check. */
static int choose_sizes(LiftGpu *g, cl_device_id dev, size_t limit, size_t steps, size_t sizes[NBUFS]) {
    uint64_t max_alloc = 0;
    unsigned little = 0;
    if (g->GetDeviceInfo(dev, CL_DEVICE_MAX_MEM_ALLOC_SIZE, sizeof(max_alloc), &max_alloc, NULL) ||
        g->GetDeviceInfo(dev, CL_DEVICE_ENDIAN_LITTLE, sizeof(little), &little, NULL) || !little)
        return -1;
    if (limit / 4 > max_alloc) limit = 4 * max_alloc;
    /* Keep all state, tile and slot indices representable as OpenCL uint. */
    if (limit / ROW_BYTES > (1u << 26)) return -1;
    /* A large queue amortizes launches. Cap the batch to half the BFS
     * budget, or sixteen complete controller sweeps, whichever applies. */
    size_t n = 1u << 22;
    if (limit) {
        while (n > 256 && n * ROW_BYTES * 2 > limit) n /= 2;
    } else {
        n = (steps < 16 ? steps : 16) * 65536;
        while (n > 65536 && n / 4 * ROW_BYTES > max_alloc) n -= 65536;
    }
    g->batch = n;
    g->max_slots = limit ? table_size(limit / ROW_BYTES) : 2*n;
    g->read_size = n / 256 > READ_BLOCK ? n / 256 : READ_BLOCK;
    while (limit && g->read_size > 256 && g->read_size * sizeof(LiftState) > limit / 32)
        g->read_size /= 2;
    sizes[ROM] = sizeof(LiftRom);
    sizes[PARENTS] = (n >> (limit ? 8 : 16)) * sizeof(LiftState);
    sizes[MARKS] = n * 4;
    sizes[MASK] = LIFT_RAM_SIZE;
    sizes[TABLE] = g->max_slots * sizeof(uint32_t);
    sizes[IDS] = n * sizeof(uint32_t);
    sizes[LOCATIONS] = n * sizeof(uint32_t);
    if (g->check) sizes[OUTPUT] = g->read_size * sizeof(LiftState);

    g->fixed_bytes = sizeof(*g) + sizes[MARKS] + sizes[IDS];
    if (g->check) g->fixed_bytes += sizes[OUTPUT] + sizes[PARENTS];
    for (int i = 0; i < ARENA; i++) g->fixed_bytes += sizes[i];
    if (limit && limit < g->fixed_bytes) return -1;
    size_t rows = limit ? (limit - g->fixed_bytes) / ROW_BYTES : n;
    g->rows = (uint32_t)rows & ~(4u * TILE - 1);  /* four banks of complete tiles */
    if (g->rows <= 256 + TILE || (!limit && g->rows < 65536)) return -1;
    for (int i = ARENA; i < NBUFS; i++) sizes[i] = (size_t)g->rows / 4 * ROW_BYTES;
    return sizes[ARENA] <= max_alloc ? 0 : -1;
}

static int allocate_buffers(LiftGpu *g, const size_t sizes[NBUFS], const LiftRom *rom,
                            const uint8_t *mask, const uint8_t *mask2) {
    const void *data[NBUFS] = { [ROM] = rom, [MASK] = mask, [MASK2] = mask2 };
    for (int i = 0; i < NBUFS; i++) {
        if (!sizes[i]) continue;
        int err;
        unsigned flags = data[i] ? CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR : CL_MEM_READ_WRITE;
        g->buf[i] = g->CreateBuffer(g->ctx, flags, sizes[i], (void *)data[i], &err);
        if (!g->buf[i]) return err;
        /* The driver can defer device allocation until the first access.
         * Force it here, while we can still resize without losing a layer. */
        if (!data[i]) {
            uint32_t zero = 0;
            err = g->EnqueueFillBuffer(g->queue, g->buf[i], &zero, sizeof(zero),
                                       0, sizeof(zero), 0, NULL, NULL);
            if (err) return err;
        }
    }
    int err = g->Finish(g->queue);
    if (err) return err;
    if (g->check) {
        g->states = malloc(sizes[OUTPUT]);
        g->parents = malloc(sizes[PARENTS]);
        if (!g->states || !g->parents) return -1;
    }
    g->marks = malloc(sizes[MARKS]);
    g->ids = malloc(sizes[IDS]);
    return g->marks && g->ids ? 0 : -1;
}

LiftGpu *gpu_open(LiftBackend mode, const LiftRom *rom, const uint8_t *mask,
                  const uint8_t *mask2, size_t layer_limit, size_t sweep_steps) {
    if (mode == LIFT_CPU) return NULL;
    LiftGpu *g = calloc(1, sizeof(*g));
    if (!g) return NULL;
    cl_device_id dev = find_device(g, mode);
    if (!dev) {
        if (mode != LIFT_AUTO) fprintf(stderr, "gpu: no OpenCL GPU available\n");
        gpu_close(g);
        return NULL;
    }
    size_t sizes[NBUFS] = { [MASK2] = mask2 ? LIFT_RAM_SIZE : 0 };
    if (mode == LIFT_GPU_CHECK) g->check = rom;
    int err = choose_sizes(g, dev, layer_limit, sweep_steps, sizes);
    if (!err) err = compile_kernels(g, dev);
    for (unsigned attempt = 0; !err; attempt++) {
        err = allocate_buffers(g, sizes, rom, mask, mask2);
        if (err != CL_MEM_OBJECT_ALLOCATION_FAILURE || !layer_limit || attempt == 3) break;
        g->Finish(g->queue);
        release_buffers(g);
        size_t requested = g->fixed_bytes + sizes[ARENA] * 4;
        layer_limit = requested - requested / 8;
        fprintf(stderr, "gpu: cannot reserve %zu MiB, retrying with %zu MiB\n",
                requested >> 20, layer_limit >> 20);
        err = choose_sizes(g, dev, layer_limit, sweep_steps, sizes);
    }
    if (err) {
        fprintf(stderr, "gpu: OpenCL initialization failed (%d)%s\n", err,
                mode == LIFT_AUTO ? ", using CPU" : "");
        gpu_close(g);
        return NULL;
    }
    char name[256] = {0};
    g->GetDeviceInfo(dev, CL_DEVICE_NAME, sizeof(name), name, NULL);
    fprintf(stderr, "gpu: OpenCL %s, batch=%zu, reserved=%zu MiB%s\n",
            name, g->batch, (g->fixed_bytes + sizes[ARENA]*4) >> 20, g->check ? ", checking" : "");
    return g;
}

/* All transfers that borrow host memory are blocking. The in-order queue
 * separates expansion, table construction and reading the winners. */
#define CHECK(call) do { \
    int rc = g->call; \
    if (rc) { fprintf(stderr, "gpu: %s failed (%d)\n", #call, rc); return -1; } \
} while (0)
#define ARG(i, x) CHECK(SetKernelArg(k, (i), sizeof(x), &(x)))

static int arena_args(LiftGpu *g, cl_kernel k, unsigned first) {
    ARG(first, g->rows);
    for (int i = 0; i < 4; i++) ARG(first + 1 + i, g->buf[ARENA + i]);
    return 0;
}

static int clear_table(LiftGpu *g, size_t slots) {
    uint32_t empty = UINT32_MAX;
    CHECK(EnqueueFillBuffer(g->queue, g->buf[TABLE], &empty, sizeof(empty), 0,
                            slots * sizeof(empty), 0, NULL, NULL));
    return 0;
}

int gpu_begin_layer(LiftGpu *g, size_t parents) {
    size_t slots = table_size(parents * 256);
    g->slots = slots < g->max_slots ? slots : g->max_slots;
    g->head = (g->head + g->current) % g->rows;
    g->current = parents;
    g->peak = g->in_use = 0;
    return clear_table(g, g->slots);
}

int gpu_end_layer(LiftGpu *g) {
    CHECK(Finish(g->queue));
    return 0;
}

static int expand(LiftGpu *g, const LiftState *parents, size_t start, size_t n,
                  unsigned bits, unsigned hi, unsigned lo, unsigned min_pos) {
    cl_kernel k = g->kernel[EXPAND];
    size_t local = 128;
    unsigned resident = !parents;
    uint32_t first = (g->head + start) % g->rows;
    /* Queue order: unexpanded parents, kept children, free rows, scratch.
     * Reuse the consumed parents for scratch, aligned for coalesced stores. */
    size_t pad = first % TILE;
    g->scratch = bits == 16 ? 0 : (first + g->rows - pad - n) % g->rows;
    if (bits == 8) g->in_use = g->current - start + pad + n;
    if (parents) {
        CHECK(EnqueueWriteBuffer(g->queue, g->buf[PARENTS], CL_TRUE, 0,
                                 (n >> bits) * sizeof(*parents), parents + start, 0, NULL, NULL));
    }
    ARG(0, g->buf[ROM]);
    ARG(1, g->buf[PARENTS]);
    ARG(2, g->buf[MARKS]);
    ARG(3, bits);
    ARG(4, hi);
    ARG(5, lo);
    ARG(6, min_pos);
    ARG(7, first);
    ARG(8, resident);
    ARG(9, g->scratch);
    if (arena_args(g, k, 10)) return -1;
    CHECK(EnqueueNDRangeKernel(g->queue, k, 1, NULL, &n, &local, 0, NULL, NULL));
    return 0;
}

static int dedup(LiftGpu *g, size_t n, unsigned sweep, unsigned key) {
    cl_kernel k = g->kernel[DEDUP];
    size_t local = 128;
    if (sweep && clear_table(g, 2*n)) return -1;
    uint32_t slot_mask = sweep ? 131071 : g->slots - 1;
    ARG(0, g->buf[MARKS]);
    ARG(1, g->buf[key == 1 ? MASK : MASK2]);
    ARG(2, g->buf[TABLE]);
    ARG(3, slot_mask);
    ARG(4, sweep);
    ARG(5, key);
    ARG(6, g->buf[LOCATIONS]);
    ARG(7, g->scratch);
    if (arena_args(g, k, 8)) return -1;
    CHECK(EnqueueNDRangeKernel(g->queue, k, 1, NULL, &n, &local, 0, NULL, NULL));
    return 0;
}

static int upload_ids(LiftGpu *g, size_t count) {
    CHECK(EnqueueWriteBuffer(g->queue, g->buf[IDS], CL_TRUE, 0,
                             count * sizeof(*g->ids), g->ids, 0, NULL, NULL));
    return 0;
}

int gpu_commit(LiftGpu *g, size_t start, size_t count) {
    size_t live = g->in_use + start + count;
    if (live > g->rows) return -1;
    if (live > g->peak) g->peak = live;
    if (!count) return 0;
    if (upload_ids(g, count)) return -1;
    cl_kernel k = g->kernel[COMPACT];
    uint32_t first = (g->head + g->current + start) % g->rows;
    ARG(0, g->buf[IDS]);
    ARG(1, g->buf[TABLE]);
    ARG(2, g->buf[LOCATIONS]);
    ARG(3, first);
    ARG(4, g->scratch);
    if (arena_args(g, k, 5)) return -1;
    CHECK(EnqueueNDRangeKernel(g->queue, k, 1, NULL, &count, NULL, 0, NULL, NULL));
    return 0;
}

static int gather(LiftGpu *g, size_t count, LiftState *out) {
    cl_kernel k = g->kernel[GATHER];
    size_t local = 64, size = count * local;
    if (count > g->read_size || upload_ids(g, count)) return -1;
    ARG(0, g->buf[IDS]);
    ARG(1, g->buf[OUTPUT]);
    if (arena_args(g, k, 2)) return -1;
    CHECK(EnqueueNDRangeKernel(g->queue, k, 1, NULL, &size, &local, 0, NULL, NULL));
    CHECK(EnqueueReadBuffer(g->queue, g->buf[OUTPUT], CL_TRUE, 0,
                            count * sizeof(LiftState), out, 0, NULL, NULL));
    return 0;
}

static int read_marks(LiftGpu *g, size_t bytes) {
    CHECK(EnqueueReadBuffer(g->queue, g->buf[MARKS], CL_TRUE, 0, bytes, g->marks, 0, NULL, NULL));
    return 0;
}

/* Diagnostic mode deliberately reads back even pruned and duplicate states. */
static int verify(LiftGpu *g, const LiftState *parents, size_t start, size_t n,
                  unsigned bits, unsigned hi, unsigned lo, unsigned min_pos) {
    if (parents) parents += start;
    else {
        uint32_t first = (g->head + start) % g->rows;
        for (size_t i = 0; i < (n >> bits); i++)
            g->ids[i] = first + i;
        if (gather(g, n >> bits, g->parents)) return -1;
        parents = g->parents;
    }
    for (size_t base = 0; base < n; base += g->read_size) {
        size_t count = n - base < g->read_size ? n - base : g->read_size;
        for (size_t i = 0; i < count; i++) g->ids[i] = g->scratch + (uint32_t)(base + i);
        if (gather(g, count, g->states)) return -1;
        for (size_t j = 0; j < count; j++) {
            size_t i = base + j;
            LiftState ref = parents[i >> bits];
            uint8_t p2 = bits == 16 ? (uint8_t)(i >> 8) : 0;
            unsigned status = lift_step_fast(g->check, &ref, (uint8_t)i, p2);
            if (!status && min_pos && (ref.ram[hi] * 256u + ref.ram[lo]) < min_pos)
                status = GPU_PRUNED;
            if (status != g->marks[i] || !lift_state_eq(&ref, &g->states[j])) {
                fprintf(stderr, "gpu: mismatch at parent %zu pad1=%02x pad2=%02x CPU=%u GPU=%u\n",
                        start + (i >> bits), (unsigned)(uint8_t)i, p2, status, g->marks[i]);
                return -1;
            }
            g->checked++;
        }
    }
    return 0;
}

const uint8_t *gpu_expand(LiftGpu *g, const LiftState *parents, size_t start, size_t nparents,
                          int sweep, unsigned hi, unsigned lo, unsigned min_pos) {
    unsigned bits = sweep ? 16 : 8;
    if (!nparents || nparents > (g->batch >> bits)) return NULL;
    size_t n = nparents << bits;
    size_t planes = sweep ? (g->buf[MASK2] ? 3 : 2) : (hi < LIFT_RAM_SIZE ? 4 : 2);
    if (expand(g, parents, start, n, bits, hi, lo, min_pos) ||
        dedup(g, n, sweep, 1) ||
        (g->buf[MASK2] && dedup(g, n, sweep, 2)) ||
        read_marks(g, n * planes)) return NULL;
    if (g->check && verify(g, parents, start, n, bits, hi, lo, min_pos)) return NULL;
    return g->marks;
}
