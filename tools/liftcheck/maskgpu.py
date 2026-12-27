"""OpenCL conflict propagation for reprice.py, with bounded query batches."""
from collections import OrderedDict
from contextlib import ExitStack, contextmanager
from itertools import islice
from pathlib import Path
import struct

if __package__:
    from . import maskcl, maskplan
else:
    import maskcl
    import maskplan


GROUP = 128
BITS = 12  # The plan checks the upper bound of 2,051 distinct cells per query.
LIMIT = 64 << 20
RESIDENT = 512 << 20
SUMMARY_CACHE = 8 << 20
SCORE = struct.Struct("<4I")
COUNTS = struct.Struct("<8I")
NONE = 0xffffffff


def distance_bits(plan):
    """A receiver can fail at most once per encoded conflict cell."""
    # Read only the lengths. The normal query reader still validates every
    # cell. Mutable buffers may change between sizing and propagation.
    data = plan.body
    if not isinstance(data.obj, bytes) or plan.count * maskplan.QUERY.size > len(data):
        return BITS
    offset, largest = 0, 0
    for _ in range(plan.count):
        if offset + maskplan.QUERY.size > len(data):
            raise ValueError("truncated mask plan")
        _, _, n = maskplan.QUERY.unpack_from(data, offset)
        if n >= 1 << (BITS - 1):
            return BITS
        largest = max(largest, n)
        offset += maskplan.QUERY.size + n * maskplan.CELL.size
    return max(1, largest.bit_length())


def shape(width, kinds, cuts, bits=BITS):
    """Cap each allocation and keep all OpenCL word offsets in 32 bits."""
    if not 1 <= bits <= BITS:
        raise ValueError("invalid GPU distance width")
    if min(width, kinds, cuts) <= 0:
        raise ValueError("expected nonempty receivers, masks and filters")
    blocks = (width + 32 * GROUP - 1) // (32 * GROUP)
    words = blocks * GROUP
    if words * 4 * max(kinds, cuts) > LIMIT:
        raise ValueError("mask or fee table exceeds the GPU batch limit, use the CPU")
    # One term per bit of a weight, at most one term per original cell.
    stride = max(4 * words * bits, SCORE.size * blocks * cuts, 4 * 2051)
    if stride > LIMIT:
        raise ValueError("one GPU query exceeds the batch limit, use the CPU")
    return words, min(1024, LIMIT // stride)


def bitsets(values, words):
    return b"".join(x.to_bytes(4 * words, "little") for x in values)


def integers(values):
    return struct.pack("<%dI" % len(values), *values)


def packed(rows, masks, words, bits=BITS):
    """Charge the common terms once, without losing repeated equal masks."""
    if bits < BITS and any(sum(weights.values()) >= 1 << bits for _, _, weights in rows):
        raise ValueError("batch exceeds GPU distance width")
    common, initial = maskplan.shared(rows, masks)
    initial.extend([0] * (bits - len(initial)))
    # Use direct indexing when the batch has at least as many shared terms
    # as there are masks. Keep sparse lookups for large or unrelated tables.
    dense = None
    if len(masks) <= min(4096, len(rows) * len(common)):
        dense = [0] * len(masks)
        for i, n in common.items():
            dense[i] = n
    offsets = [0]
    terms = []
    for _, _, weights in rows:
        for i, n in weights.items():
            n -= dense[i] if dense is not None else common.get(i, 0)
            # Most residual counts fit in two bits. Emit their terms in
            # the same low-to-high order as the general loop below.
            if n == 1:
                terms.append(i)
                continue
            if not n:
                continue
            if n <= 3:
                if n == 3:
                    terms.append(i)
                terms.append((1 << 28) | i)
                continue
            while n:
                bit = (n & -n).bit_length() - 1
                terms.append((bit << 28) | i)
                n &= n - 1
        offsets.append(len(terms))
    # A batch can consist entirely of shared contributions. No reads from
    # the unused term occur, but OpenCL forbids allocating a zero-size buffer.
    return integers(offsets), integers(terms or [0]), bitsets(initial, words)


def queries(plan):
    # The device already has the mask table in encoded order.
    yield from plan.weights(indexed=True)


def upload(q, stack, data):
    return q.buffer(stack, len(data), data)


def propagate(q, stack, plan, rows, words, masks, bits):
    pcs = upload(q, stack, integers([pc for _, pc, _ in rows]))
    costs = q.buffer(stack, len(rows) * words * bits * 4)
    with ExitStack() as temp:
        parts = packed(rows, plan.masks, words, bits)
        offsets, terms, initial = [upload(q, temp, data) for data in parts]
        q.launch("propagate", len(rows) * words, GROUP, masks, offsets, terms, initial, costs)
    return pcs, costs


def scan(q, size, words, masks, pcs, costs, filters, cuts, width=None, start=0):
    with ExitStack() as stack:
        length = size * cuts * SCORE.size
        partial = q.buffer(stack, length * (words // GROUP))
        out = q.buffer(stack, length)
        q.launch("scan", size * cuts * words, GROUP, masks, pcs, costs,
                 filters, partial, maskcl.U32(cuts), maskcl.U32(start))
        q.launch("collect", size * cuts, 0, partial, out)
        if width is not None:
            length = COUNTS.size * cuts
            totals = q.buffer(stack, length)
            q.launch("totals", cuts * GROUP, GROUP, out, totals,
                     maskcl.U32(size), maskcl.U32(width))
            return q.read(totals, length)
        return q.read(out, length)


def accumulate(batches, cuts):
    """Check each device reduction before combining disjoint query batches."""
    totals = [[0] * 5 for _ in range(cuts)]
    for rows, data in batches:
        if len(data) != COUNTS.size * cuts:
            raise RuntimeError("incomplete GPU summary")
        for bucket, counts in zip(totals, COUNTS.iter_unpack(data)):
            exact, one, many, missing, distance, bad, pad1, pad2 = counts
            if (bad or pad1 or pad2 or exact + one + many + missing != len(rows)
                    or not one + 2 * many <= distance <= one + 2051 * many):
                raise RuntimeError("invalid GPU summary")
            for i in range(5):
                bucket[i] += counts[i]
    return totals


def unpack(data, rows, cuts, width):
    if len(data) != SCORE.size * len(rows) * cuts:
        raise RuntimeError("incomplete GPU result")
    stream = SCORE.iter_unpack(data)
    for key, _, _ in rows:
        scores = []
        for _ in range(cuts):
            distance, first, tied, eligible = next(stream)
            if (distance, first, tied, eligible) == (NONE, NONE, 0, 0):
                scores.append((None, -1, 0, 0))
            elif distance <= 2051 and first < width and 1 <= tied <= eligible <= width:
                scores.append((distance, first, tied, eligible))
            else:
                raise RuntimeError("invalid GPU score")
        yield key, scores


def setup(stack, plan, words, name, bits):
    flags = ("-cl-std=CL1.2 -DWORDS=%du -DBITS=%d" % (words, bits)).encode()
    source = Path(__file__).with_name("maskrank.cl").read_bytes()
    q = maskcl.Queue(stack, name, source, flags)
    return q, upload(q, stack, bitsets(plan.masks, words))


def validate(width, active):
    if any(mask < 0 or mask.bit_length() > width for mask in active):
        raise ValueError("invalid receiver filter")


def stream_batches(plan, active, name, summary):
    width, cuts = len(plan.receivers), len(active)
    bits = distance_bits(plan)
    words, limit = shape(width, len(plan.masks), cuts, bits)
    validate(width, active)
    stream = queries(plan)
    with ExitStack() as stack:
        q, masks = setup(stack, plan, words, name, bits)
        filters = upload(q, stack, bitsets(active, words))
        while True:
            rows = list(islice(stream, limit))
            if not rows:
                return
            with ExitStack() as batch:
                pcs, costs = propagate(q, batch, plan, rows, words, masks, bits)
                data = scan(q, len(rows), words, masks, pcs, costs, filters, cuts,
                            width if summary else None)
            yield rows, data


def gpu(plan, active, name):
    for rows, data in stream_batches(plan, active, name, False):
        yield from unpack(data, rows, len(active), len(plan.receivers))


def totals(plan, active, name):
    return accumulate(stream_batches(plan, active, name, True), len(active))


def save_batches(q, stack, plan, words, masks, limit, bits):
    stream = queries(plan)
    batches = []
    while True:
        rows = list(islice(stream, limit))
        if not rows:
            break
        pcs, costs = propagate(q, stack, plan, rows, words, masks, bits)
        batches.append(([(key, pc, None) for key, pc, _ in rows], pcs, costs))
    if sum(len(keys) for keys, _, _ in batches) != plan.count:
        raise ValueError("unexpected resident GPU query count")
    return batches


def _summary(active, results, cache, capacity):
    """Reuse whole-plan totals for identical eligible sets in one session."""
    if len(active) > capacity:
        return accumulate(results(active, True), len(active))
    missing = {}
    for mask in active:
        if mask in cache:
            cache.move_to_end(mask)
        else:
            missing[mask] = None
    if missing:
        # Validate every batch before storing any totals from this scan.
        counts = accumulate(results(list(missing), True), len(missing))
        # The current request fits. Its hits are now the most recent keys.
        while len(cache) + len(missing) > capacity:
            cache.popitem(last=False)
        for mask, row in zip(missing, counts):
            cache[mask] = tuple(row)
    return [list(cache[mask]) for mask in active]


@contextmanager
def resident(plan, name):
    """Retain fixed distances across price changes. Stream the individual reports."""
    width, kinds = len(plan.receivers), len(plan.masks)
    bits = distance_bits(plan)
    words, limit = shape(width, kinds, 1, bits)
    if 4 * (kinds * words + plan.count * (1 + words * bits)) > RESIDENT:
        raise ValueError("plan exceeds resident GPU storage, use streaming reprice.py")
    with ExitStack() as stack:
        q, masks = setup(stack, plan, words, name, bits)
        batches = save_batches(q, stack, plan, words, masks, limit, bits)
        cache = OrderedDict()
        # Allow twice the raw filter size plus space for the counters,
        # Python objects and ordered dictionary entry on the host.
        capacity = min(4096, SUMMARY_CACHE // (8 * words + 512))

        def results(active, summary):
            if q is None:
                raise RuntimeError("GPU session is closed")
            cuts = len(active)
            _, capacity = shape(width, kinds, cuts, bits)
            validate(width, active)
            with ExitStack() as edit:
                filters = upload(q, edit, bitsets(active, words))
                for keys, pcs, costs in batches:
                    # The scratch space per row grows with the number of
                    # filters. Scan a slice of the same saved distances.
                    for start in range(0, len(keys), capacity):
                        if q is None:
                            raise RuntimeError("GPU session is closed")
                        rows = keys[start:start + capacity]
                        data = scan(q, len(rows), words, masks, pcs, costs, filters,
                                    cuts, width if summary else None, start)
                        yield rows, data

        def details(active):
            for keys, data in results(active, False):
                yield from unpack(data, keys, len(active), width)

        def evaluate(active, *, summary=False):
            if q is None:
                raise RuntimeError("GPU session is closed")
            if summary:
                shape(width, kinds, len(active), bits)
                validate(width, active)
                return _summary(active, results, cache, capacity)
            return details(active)

        try:
            yield evaluate
        finally:
            cache.clear()
            q = None
