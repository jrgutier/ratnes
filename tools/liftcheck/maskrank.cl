// Each work item represents 32 receivers. The host verifies the dimensions
// and chooses enough planes to represent the largest possible exact sum.
#define GROUP 128u
#define BLOCKS (WORDS / GROUP)
#define NONE 0xffffffffu

__kernel void propagate(__global const uint *masks, __global const uint *offsets,
                        __global const uint *terms, __global const uint *initial,
                        __global uint *costs) {
    const uint index = get_global_id(0);
    const uint row = index / WORDS, j = index % WORDS;
    uint sum[BITS];
    #pragma unroll
    for (int bit = 0; bit < BITS; bit++)
        sum[bit] = initial[bit * WORDS + j];

    for (uint i = offsets[row]; i < offsets[row + 1]; i++) {
        const uint term = terms[i];
        const uint start = term >> 28;
        uint carry = masks[(term & 0x0fffffffu) * WORDS + j];
        #pragma unroll
        for (int bit = 0; bit < BITS; bit++) {
            if (start <= bit) {
                uint old = sum[bit];
                sum[bit] ^= carry;
                carry &= old;
            }
        }
    }
    #pragma unroll
    for (int bit = 0; bit < BITS; bit++)
        costs[(row * BITS + bit) * WORDS + j] = sum[bit];
}

// A score holds the distance, first receiver, number tied and eligible count.
inline uint4 combine(uint4 a, uint4 b) {
    uint4 best = a.x < b.x ? a : b;
    if (a.x == b.x) {
        best.y = min(a.y, b.y);
        best.z = a.z + b.z;
    }
    best.w = a.w + b.w;
    return best;
}

__kernel void scan(__global const uint *masks, __global const uint *pcs,
                   __global const uint *costs, __global const uint *filters,
                   __global uint4 *partial, uint cuts, uint first_row) {
    const uint lane = get_local_id(0), group = get_group_id(0);
    const uint j = (group % BLOCKS) * GROUP + lane;
    const uint pair = group / BLOCKS, row = first_row + pair / cuts;
    uint hit = masks[pcs[row] * WORDS + j] & filters[(pair % cuts) * WORDS + j];
    const uint eligible = popcount(hit);
    uint distance = 0;
    if (hit) {
        #pragma unroll
        for (int bit = BITS - 1; bit >= 0; bit--) {
            const uint zero = hit & ~costs[(row * BITS + bit) * WORDS + j];
            if (zero)
                hit = zero;
            else
                distance |= 1u << bit;
        }
    }
    const uint id = hit ? 32u * j + 31u - clz(hit & (-hit)) : NONE;
    __local uint4 scores[GROUP];
    scores[lane] = (uint4)(hit ? distance : NONE, id, popcount(hit), eligible);
    for (uint stride = GROUP / 2; stride; stride >>= 1) {
        barrier(CLK_LOCAL_MEM_FENCE);
        if (lane < stride)
            scores[lane] = combine(scores[lane], scores[lane + stride]);
    }
    if (lane == 0)
        partial[group] = scores[0];
}

__kernel void collect(__global const uint4 *partial, __global uint4 *out) {
    const uint pair = get_global_id(0);
    uint4 best = partial[pair * BLOCKS];
    for (uint i = 1; i < BLOCKS; i++)
        best = combine(best, partial[pair * BLOCKS + i]);
    out[pair] = best;
}

// One group per distinct filter. Keep the detailed score checks when the
// caller only wants counts. Each batch has at most 1,024 * 2,051 misses.
__kernel void totals(__global const uint4 *scores, __global uint8 *out,
                     uint size, uint width) {
    const uint lane = get_local_id(0), cut = get_group_id(0);
    const uint cuts = get_num_groups(0);
    uint8 count = (uint8)(0);
    for (uint row = lane; row < size; row += GROUP) {
        uint4 s = scores[row * cuts + cut];
        if (s.x == NONE && s.y == NONE && !s.z && !s.w) {
            count.s3++;
        } else if (s.x <= 2051 && s.y < width && s.z && s.z <= s.w && s.w <= width) {
            count.s0 += s.x == 0;
            count.s1 += s.x == 1;
            count.s2 += s.x > 1;
            count.s4 += s.x;
        } else {
            count.s5++;
        }
    }
    __local uint8 sums[GROUP];
    sums[lane] = count;
    for (uint stride = GROUP / 2; stride; stride >>= 1) {
        barrier(CLK_LOCAL_MEM_FENCE);
        if (lane < stride)
            sums[lane] += sums[lane + stride];
    }
    if (lane == 0)
        out[cut] = sums[0];
}
