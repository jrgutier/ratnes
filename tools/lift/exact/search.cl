/* Built as OpenCL C 1.2. Keep the step, its limits and its errors in lift.c. */
#include "lift.c"

/* The host sends plain LiftRom/LiftState objects. Within each tile, neighboring
 * lanes write neighboring 16-byte vectors. Reading the same masked RAM word
 * across a warp is then contiguous, even though a host state is 2070 bytes. */
typedef char check_state_size[sizeof(LiftState) == 2070 ? 1 : -1];
typedef char check_rom_size[sizeof(LiftRom) == 40965 ? 1 : -1];
#define TILE 32u
#define BLOCKS (sizeof(LiftState) / 16)
#define KEY_WORDS (LIFT_RAM_SIZE / 16)
#define PRUNED 255

/* The driver limits a single allocation to a quarter of VRAM. Distribute
 * entire tiles over four buffers, keeping adjacent lanes in the same bank. */
#define BANKS uint capacity, __global uint4 *b0, __global uint4 *b1, __global uint4 *b2, __global uint4 *b3
#define ROW(i) arena_row((i), capacity, b0, b1, b2, b3)
static __global uint4 *arena_row(uint i, BANKS) {
    /* Each range begins within the ring and can wrap at most once. */
    if (i >= capacity) i -= capacity;
    uint tile = i / TILE;
    __global uint4 *bank = (tile & 2) ? ((tile & 1) ? b3 : b2) : ((tile & 1) ? b1 : b0);
    return bank + (tile / 4) * TILE * (BLOCKS + 1) + (i % TILE);
}

static void store_state(__global uint4 *row, const LiftState *state) {
    const uchar *src = (const uchar *)state;
    for (uint w = 0; w < BLOCKS; w++)
        row[w * TILE] = as_uint4(vload16(w, src));
    row[BLOCKS * TILE] = (uint4)(0);
    __global uchar *tail = (__global uchar *)(row + BLOCKS * TILE);
    for (uint j = 0; j < sizeof(*state) % 16; j++)
        tail[j] = src[BLOCKS * 16 + j];
}

static void load_state(LiftState *state, __global const uint4 *row) {
    uchar *dst = (uchar *)state;
    for (uint w = 0; w < BLOCKS; w++)
        vstore16(as_uchar16(row[w * TILE]), w, dst);
    __global const uchar *tail = (__global const uchar *)(row + BLOCKS * TILE);
    for (uint j = 0; j < sizeof(*state) % 16; j++)
        dst[BLOCKS * 16 + j] = tail[j];
}

__kernel void expand(__global const LiftRom *rom, __global const LiftState *parents,
                     __global uchar *marks, uint bits, uint hi, uint lo, uint min_pos,
                     uint first, uint resident, uint scratch, BANKS) {
    uint i = get_global_id(0);
    uint n = get_global_size(0);
    LiftState child;
    if (resident) load_state(&child, ROW(first + (i >> bits)));
    else child = parents[i >> bits];
    uchar p2 = bits == 16 ? (uchar)(i >> 8) : 0;
    LiftError err = lift_step_fast(rom, &child, (uchar)i, p2);
    uchar status = (uchar)err;
    if (bits == 8 && hi < LIFT_RAM_SIZE) {
        marks[i + 2*n] = child.ram[hi];
        marks[i + 3*n] = child.ram[lo];
        if (err == LIFT_OK && ((uint)child.ram[hi] * 256 + child.ram[lo]) < min_pos)
            status = PRUNED;
    } else if (bits == 16) marks[i + 2*n] = 0;
    store_state(ROW(scratch + i), &child);
    marks[i] = status;
    marks[i + n] = 0;
}

static uint hash_key(__global const uint4 *a, __constant const uint4 *mask) {
    uint4 h = (uint4)(2166136261u);
    for (uint w = 0; w < KEY_WORDS; w++) {
        if (any(mask[w] != 0u))
            h = (h ^ (a[w * TILE] & mask[w])) * 16777619u;
    }
    uint x = h.x + 31u * (h.y + 31u * (h.z + 31u * h.w));
    x = (x ^ (x >> 16)) * 0x7feb352du;
    x = (x ^ (x >> 15)) * 0x846ca68bu;
    return x ^ (x >> 16);
}

static int equal_key(__global const uint4 *a, __global const uint4 *b,
                     __constant const uint4 *mask) {
    for (uint w = 0; w < KEY_WORDS; w++) {
        if (any(mask[w] != 0u) && any(((a[w * TILE] ^ b[w * TILE]) & mask[w]) != 0u))
            return 0;
    }
    return 1;
}

/* Each occupied slot always names an immutable row of the same exact key.
 * Atomic min chooses the first (parent, pad) in serial order. Each loser is
 * marked once, either on arrival or when displaced by an earlier row.
 * Rows from previous batches have indices below capacity and always win.
 * The sweep uses a separate table per movie step, so its first 256 winners are
 * exactly the set with controller two released. */
__kernel void dedup(__global uchar *marks, __constant const uint4 *mask,
                    __global uint *table, uint slot_mask, uint sweep, uint key,
                    __global uint *locations, uint scratch, BANKS) {
    uint i = get_global_id(0);
    if (marks[i] != 0) return;
    if (sweep) table += (i >> 16) * 131072u;
    __global const uint4 *a = ROW(scratch + i);
    uint slot = hash_key(a, mask) & slot_mask;
    for (;;) {
        uint old = atomic_cmpxchg(table + slot, 0xffffffffu, capacity + i);
        if (old == 0xffffffffu) {
            if (!sweep) locations[i] = slot;
            return;
        }
        __global const uint4 *b = ROW(old < capacity ? old : scratch + (old - capacity));
        if (equal_key(a, b, mask)) {
            uint loser = i;
            if (old > capacity + i) {
                loser = max(capacity + i, atomic_min(table + slot, capacity + i)) - capacity;
                if (!sweep) locations[i] = slot;
            }
            marks[key * get_global_size(0) + loser] = 1;
            return;
        }
        slot = (slot + 1) & slot_mask;
    }
}

/* Fold a batch into the new frontier without copying states over PCIe.
 * The host supplies winning indices in order. Each winner owns one slot. */
__kernel void compact(__global const uint *ids, __global uint *table,
                      __global const uint *locations, uint first,
                      uint scratch, BANKS) {
    uint i = get_global_id(0);
    uint id = ids[i], dest = first + i;
    if (dest >= capacity) dest -= capacity;
    __global const uint4 *src = ROW(scratch + id);
    __global uint4 *dst = ROW(dest);
    for (uint w = 0; w <= BLOCKS; w++)
        dst[w * TILE] = src[w * TILE];
    table[locations[id]] = dest;
}

/* Diagnostic readback for --gpu-check. */
__kernel void gather(__global const uint *ids, __global LiftState *out, BANKS) {
    uint i = get_group_id(0);
    __global const uchar *src = (__global const uchar *)ROW(ids[i]);
    __global uchar *dst = (__global uchar *)(out + i);
    for (uint j = get_local_id(0); j < sizeof(LiftState); j += get_local_size(0))
        dst[j] = src[(j / 16) * 16 * TILE + (j % 16)];
}
