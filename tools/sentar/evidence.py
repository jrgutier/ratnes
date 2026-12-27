"""Full resolution checks on a proposed correspondence with a known movie."""
from __future__ import annotations

from collections import deque
from hashlib import sha256
import sys

from .emulator import format_input
from .capture import HEIGHT, WIDTH
from .search import opposing
from .vision import absolute, outside, population

_DARK = bytes(i <= 64 for i in range(256))
_BRIGHT = bytes(i >= 192 for i in range(256))


def erode(bits):
    """Require a full 5x5 neighbourhood, using one bit at the bottom of each byte."""
    for delta in (8, 8 * WIDTH):
        near = bits & (bits << delta) & (bits >> delta)
        bits = near & (near << delta) & (near >> delta)
    return bits


def interior(view):
    masked = erode(int.from_bytes(view.mask, "little"))
    # Never allow the neighbourhood to wrap to the preceding or following scanline.
    border = b"\0\0" + b"\1" * (WIDTH - 4) + b"\0\0"
    return masked & int.from_bytes(border * HEIGHT, "little")


def contradiction(actual, observed, shift, mask):
    """Count strong local disagreements even when scrolling backgrounds dominate motion."""
    offset = 3 * (shift[0] + WIDTH * shift[1])
    if offset:
        observed = (observed[offset:] + bytes(offset) if offset > 0
                    else bytes(-offset) + observed[:offset])
    wrong = 0
    for channel in range(3):
        a, b = actual[channel::3], observed[channel::3]
        light_a = int.from_bytes(a.translate(_BRIGHT), "little")
        light_b = int.from_bytes(b.translate(_BRIGHT), "little")
        dark_a = int.from_bytes(a.translate(_DARK), "little")
        dark_b = int.from_bytes(b.translate(_DARK), "little")
        wrong |= ((erode(light_a) & dark_b) | (erode(light_b) & dark_a) |
                  (erode(dark_a) & light_b) | (erode(dark_b) & light_a))
    bits = (wrong & mask).to_bytes(WIDTH * HEIGHT, "little")
    counts = {}
    i = bits.find(1)
    while i >= 0:
        tile = i // (WIDTH * 8) * (WIDTH // 8) + i % WIDTH // 8
        counts[tile] = counts.get(tile, 0) + 1
        if counts[tile] == 64:
            break
        i = bits.find(1, i + 1)
    if not counts:
        return 0, None
    at = max(counts, key=counts.get)
    return counts[at], [at % (WIDTH // 8) * 8, at // (WIDTH // 8) * 8]


def registration(capture, reference, path, view):
    """Pick one translation for the whole recording, never chase a moving character."""
    if len(view.shifts) == 1:
        return (0, 0)
    pairs = [(i, j) for i, j in enumerate(path) if j is not None]
    errors = dict.fromkeys(view.shifts, 0)
    for i, j in pairs[::max(1, len(pairs) // 32)]:
        observed = capture.picture(i)
        target = view.extract(reference.picture(j))[::23]
        for shift in view.shifts:
            data = view.extract(observed, *shift)[::23]
            errors[shift] += sum(absolute(target, data))
    return min(errors, key=errors.get)


def motion(previous, actual, observed):
    """Overlap of the changing pixels between consecutive aligned picture pairs."""
    last_actual, last_observed = previous
    ref = outside(absolute(last_actual, actual), 36)
    src = outside(absolute(last_observed, observed), 36)
    a, b, both = population(ref), population(src), population(ref & src)
    # Large changes only in the recording are negative evidence too. Sparse
    # compression noise and completely static images do not earn a match.
    score = 2 * both / (a + b) if max(a, b) >= 24 else None
    return dict(reference_motion=a, recorded_motion=b, shared_motion=both,
                motion_score=round(score, 6) if score is not None else None)


def inspect_path(capture, reference, view, path, steps, shift, info, options):
    rows = []
    window = getattr(options, "motion_window", 1)
    previous = deque(maxlen=window)
    inside = interior(view)
    players = 2 if any(p >> 8 for p in info.get("pads", ())) else 1
    for i, j in enumerate(path):
        seconds = capture.index[i][0]
        row = dict(video_frame=i + options.skip, video_time=capture.time(i),
                   movie_frame=j, nominal_step=steps[i],
                   seconds=None if seconds < 0 else seconds, motion_score=None,
                   continuous=False, mae=None)
        rows.append(row)
        if j is None:
            previous.clear()
            continue
        rendered, recording = reference.picture(j), capture.picture(i)
        actual = view.extract(rendered)
        observed = view.extract(recording, *shift)
        delta = absolute(actual, observed)
        row.update(mae=round(sum(delta) / len(delta), 5), max_error=max(delta),
                   reference_picture=sha256(actual).hexdigest()[:24])
        if "pads" in info:
            row.update(reference_pad=format_input(info["pads"][j], players),
                       reference_opposing=opposing(info["pads"][j]))
        peak, xy = 0, None
        if row["max_error"] >= 128 and row["mae"] <= options.max_mae:
            peak, xy = contradiction(rendered, recording, shift, inside)
        row.update(conflict_pixels=peak if row["mae"] <= options.max_mae else None, conflict_xy=xy)
        if previous:
            advance = j - path[i - 1]
            if 0 <= advance and abs(advance - (steps[i] - steps[i - 1])) <= 2:
                row["continuous"] = True
                if len(previous) == window:
                    row.update(motion(previous[0], actual, observed))
            else:
                previous.clear()
        previous.append((actual, observed))
        if options.progress and (i + 1) % options.progress == 0:
            print(f"sentar verified {i+1}/{len(path)} pictures", file=sys.stderr)
    return rows


def summarize(rows):
    """All endpoints are inclusive. A repeated reference picture is not new evidence."""
    scored = [r for r in rows if r["motion_score"] is not None]
    changes = {r["reference_picture"] for r in scored if r["reference_motion"] >= 24}
    score = sum(r["motion_score"] for r in scored) / len(scored) if scored else None
    steps = [b["movie_frame"] - a["movie_frame"] for a, b in zip(rows, rows[1:])]
    start, end = rows[0], rows[-1]
    return dict(video_start=start["video_frame"], video_end=end["video_frame"],
                movie_start=start["movie_frame"], movie_end=end["movie_frame"],
                seconds_start=start["seconds"], seconds_end=end["seconds"],
                pictures=len(rows), distinct_motion=len(changes), motion_samples=len(scored),
                mean_mae=round(sum(r["mae"] for r in rows) / len(rows), 5),
                mean_conflict=round(sum(r["conflict_pixels"] for r in rows) / len(rows), 3),
                exact_pictures=sum(r["max_error"] == 0 for r in rows),
                motion_score=round(score, 6) if scored else None,
                unsampled_rows=sum(max(0, step - 1) for step in steps),
                repeated_rows=steps.count(0),
                sampled_opposing_rows=sorted({r["movie_frame"] for r in rows if r.get("reference_opposing")}))


def runs(rows, options):
    """Split at restarts and large errors. Reject spans with sustained motion disagreement."""
    current = []
    for row in rows:
        if not row["continuous"] or row["mae"] is None or row["mae"] > options.max_mae:
            if current:
                yield current
                current = []
        if row["mae"] is not None and row["mae"] <= options.max_mae:
            current.append(row)
    if current:
        yield current


def motion_runs(rows, minimum, max_conflict):
    # Split around a sustained loss of motion agreement without requiring
    # every video frame to move. Smooth over up to 31 informative transitions
    # so one badly registered sprite cannot split a long, stable match.
    changes = [(i, row["motion_score"]) for i, row in enumerate(rows)
               if i and row["motion_score"] is not None]
    start = 0
    for k, (i, _) in enumerate(changes):
        block = changes[max(0, k - 15):k + 16]
        conflict = sum(rows[j]["conflict_pixels"] for j, _ in block)
        if len(block) >= 6 and (sum(s for _, s in block) < minimum * len(block) or
                                conflict > max_conflict * len(block)):
            if i > start:
                yield rows[start:i]
            start = i + 1
    if start < len(rows):
        yield rows[start:]


def segments(rows, options):
    result = []
    window = getattr(options, "motion_window", 1)
    for run in runs(rows, options):
        run = [dict(r, motion_score=None) for r in run[:window]] + run[window:]
        for section in motion_runs(run, options.min_motion_score, options.max_conflict):
            if len(section) < options.min_run:
                continue
            # A transition across a cut or into this interval cannot contribute.
            segment = summarize([dict(r, motion_score=None) for r in section[:window]] + section[window:])
            if (segment["distinct_motion"] >= options.min_motion and
                    segment["mean_conflict"] <= options.max_conflict and
                    segment["motion_score"] >= options.min_motion_score):
                result.append(segment)
    return result
