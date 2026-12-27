/* Optional batched execution of lift_step_fast for search. */
#ifndef LIFT_GPU_H
#define LIFT_GPU_H

#include "lift.h"

typedef enum { LIFT_CPU, LIFT_AUTO, LIFT_GPU, LIFT_GPU_CHECK } LiftBackend;
typedef struct LiftGpu LiftGpu;

/* Provide either a BFS memory limit or the number of steps in a button sweep. */
LiftGpu *gpu_open(LiftBackend mode, const LiftRom *rom, const uint8_t *mask,
                  const uint8_t *mask2, size_t layer_limit, size_t sweep_steps);
void gpu_close(LiftGpu *gpu);
size_t gpu_batch_size(const LiftGpu *gpu);
size_t gpu_batch_parents(const LiftGpu *gpu, size_t processed, size_t kept);
size_t gpu_capacity(const LiftGpu *gpu);
size_t gpu_layer_bytes(const LiftGpu *gpu, size_t kept);
int gpu_begin_layer(LiftGpu *gpu, size_t parents);
int gpu_end_layer(LiftGpu *gpu);
uint32_t *gpu_winners(LiftGpu *gpu);
int gpu_commit(LiftGpu *gpu, size_t start, size_t count);

enum { GPU_PRUNED = 255 };
/* Rows are ordered by parent, pad2, pad1. Consecutive byte arrays give the
 * status (LiftError or GPU_PRUNED), duplicate flag, and optionally the second
 * duplicate flag (sweep) or high and low progress bytes (budget). NULL means
 * failure. A NULL parents pointer reads the previous GPU frontier. */
const uint8_t *gpu_expand(LiftGpu *gpu, const LiftState *parents, size_t start, size_t nparents,
                          int sweep, unsigned hi, unsigned lo, unsigned min_pos);

#endif
