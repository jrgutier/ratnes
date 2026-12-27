"""Read a six-digit 29.97 DF overlay independently of the gameplay crop and alignment."""
from __future__ import annotations

from collections import Counter
import re
import subprocess

from .vision import population


LUT = bytes(i >= 128 for i in range(256))
WIDTH, HEIGHT = 256, 68


def glyphs(image):
    """Find six bright digits, allowing kerning, e.g. a narrow pair of ones."""
    stripe = image[20 * WIDTH:60 * WIDTH].translate(LUT)
    # Sum columns in parallel. Each byte sums at most 40 set bits.
    count = sum(int.from_bytes(stripe[i:i + WIDTH], "little") for i in range(0, len(stripe), WIDTH))
    runs = list(re.finditer(rb"[^\x00]{10,}", count.to_bytes(WIDTH, "little")))
    if len(runs) != 6:
        return ()
    digits = []
    for run in runs:
        x = (run.start() + run.end()) // 2 - 14
        if x < 0 or x + 28 > WIDTH:
            return ()
        data = b"".join(stripe[i:i + 28:2] for i in range(WIDTH + x, len(stripe), 2 * WIDTH))
        digits.append(int.from_bytes(data, "little"))
    return tuple(digits)


def learn(rows):
    """Label the first ten stable seconds after six equal zeros. No frame-rate prior."""
    first = next((i for i, r in enumerate(rows) if r and population(r[3]) >= 55
                  and max(population(d ^ r[3]) for d in r) <= 33), None)
    if first is None:
        return None, []
    digits = []
    for i in range(first, min(first + 600, len(rows)) - 4):
        if not rows[i]:
            continue
        digit = rows[i][3]
        if digits and population(digit ^ digits[-1]) < 23:
            continue
        if all(r and population(digit ^ r[3]) < 12 for r in rows[i + 1:i + 5]):
            if any(population(digit ^ d) < 23 for d in digits):
                break
            digits.append(digit)
            if len(digits) == 10:
                return first, digits
    return None, []


def number(label):
    """29.97 drop-frame labels skip 00 and 01 except on every tenth minute.

    https://developer.apple.com/library/archive/technotes/tn2310/_index.html
    """
    m, s, f = map(int, label.split(";"))
    if s >= 60 or f >= 30 or (m % 10 and s == 0 and f < 2):
        return None
    return (m * 60 + s) * 30 + f - 2 * (m - m // 10)


def reading(row, templates):
    if not row:
        return None
    label = []
    for mask in row:
        top, other = sorted((population(mask ^ m), k) for k, m in enumerate(templates))[:2]
        if top[0] > 35 or other[0] - top[0] < 8:
            return None
        label.append(str(top[1]))
    text = ";".join(label[i] + label[i + 1] for i in (0, 2, 4))
    return text if number(text) is not None else None


def measure(labels, times, skip):
    """Stop at the first picture of a sustained freeze. Keep every skipped or repeated label."""
    first = next((i for i, text in enumerate(labels) if text == "00;00;00"), None)
    if first is None:
        return dict(status="no_zero")
    end = next((i for i in range(first + 1, len(labels) - 14)
                if labels[i] and labels[i:i + 15] == [labels[i]] * 15), None)
    last = end if end is not None else len(labels) - 1
    steps, changes, unreadable = Counter(), [], 0
    for i in range(first + 1, last + 1):
        a, b = labels[i - 1], labels[i]
        if not b:
            unreadable += 1
        if not a or not b:
            continue
        step = number(b) - number(a)
        steps[step] += 1
        if step != 1:
            changes.append(dict(video_frame=skip + i, time=times[i], before=a, after=b, step=step))
    jumps = [r["video_frame"] for r in changes if r["step"] == 2]
    gaps = Counter(b - a for a, b in zip(jumps, jumps[1:]))
    return dict(status="frozen" if end is not None else "no_freeze",
                video_start=first + skip, video_end=last + skip, start_time=times[first],
                end_time=times[last], elapsed=round(times[last] - times[first], 6),
                final_label=labels[last], unreadable=unreadable, steps=dict(steps),
                double_step_intervals=dict(gaps), changes=changes)


def audit(rows, times, skip):
    first, digits = learn(rows)
    if first is None:
        return dict(status="no_templates")
    labels = [None] * first + [reading(row, digits) for row in rows[first:]]
    return measure(labels, times, skip)


def read(options, capture):
    """Use presentation order, including repeats. The timecode never drives the search."""
    x, y, w, h = options.timecode
    chain = (f"trim=start_frame={options.skip},crop={w}:{h}:{x}:{y}:exact=1,"
             f"scale={WIDTH}:{HEIGHT}:flags=area,format=gray")
    command = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(options.video),
               "-map", "0:v:0", "-vf", chain, "-fps_mode", "passthrough", "-frames:v",
               str(len(capture.index)), "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        try:
            rows = [glyphs(proc.stdout.read(WIDTH * HEIGHT)) for _ in capture.index]
        except BaseException:
            proc.kill()
            raise
        if proc.wait():
            raise ValueError("cannot read timecode crop")
    result = audit(rows, [capture.time(i) for i in range(len(rows))], options.skip)
    result.update(crop=options.timecode, format="29.97 DF", freeze_pictures=15)
    return result
