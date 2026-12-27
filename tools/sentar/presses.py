"""Does deleting one complete button press still fit the recorded pictures?"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import sys

from tools.video.movie_util import PAD_ORDER
from .events import ReplayIndex
from .vision import absolute

# Include the 8x8 tile plus context on both sides. A small crop can hide
# the sprite's destination entirely when it moves a few tiles in one row.
PATCH = 80


def buttons(text):
    parts = text.upper().split("/")
    if (len(parts) > 2 or any(not token or token != "." and
            (len(set(token)) != len(token) or not set(token) <= set(PAD_ORDER)) for token in parts)):
        raise argparse.ArgumentTypeError("choose buttons like A, BA, RLDUTSBA or ./A for player two")
    mask = sum((128 >> PAD_ORDER.index(c)) << (8 * i)
               for i, token in enumerate(parts) for c in token if c != ".")
    if not mask:
        raise argparse.ArgumentTypeError("choose at least one button to test")
    return mask


def holds(pads, mask):
    """Maximal holds in the measured interval, including holds across either boundary."""
    active = {}
    for step in range(len(pads) + 1):
        current = pads[step] & mask if step < len(pads) else 0
        for bit in list(active):
            if not current & bit:
                yield active.pop(bit), step, bit
        while current:
            bit = current & -current
            active.setdefault(bit, step)
            current ^= bit


def independent(events, end):
    """Earliest finish selects a maximum number of disjoint tested intervals."""
    trials = [(e.get("rejoined", end), -e["movie_frame"], i) for i, e in enumerate(events)
              if e["status"] in ("fits", "unsampled", "unchanged")]
    result, left = [], 0
    for stop, negative_start, i in sorted(trials):
        if -negative_start >= left:
            result.append(i)
            left = stop
    return result


def detail(matcher, video, index):
    """Show the unshifted errors after testing every allowed shift."""
    actual = matcher.renderer.rgb(video)
    seen = matcher.observe(index)
    view = matcher.view
    metrics = view.metrics(actual, seen.rgb, (0, 0), matcher.tolerance)
    if view.lines:
        delta = absolute(view.project(actual), seen.center)
        metrics["over_limit_lines"] = view.lines.rows(delta)
    return metrics


def patch(rgb, x, y):
    from .review import png
    w = PATCH
    pixels = b"".join(rgb[(j * 256 + x) * 3:(j * 256 + x + w) * 3] for j in range(y, y + w))
    return png(pixels, w, w)


def illustrate(target, number, matcher, index, video, metrics):
    """Compare the capture and omitted press with the fresh replay at the same location."""
    x, y = metrics.get("worst_luma_xy") or metrics.get("worst_tile_xy") or (124, 116)
    margin = (PATCH - 8) // 2
    x, y = max(0, min(256 - PATCH, x - margin)), max(0, min(240 - PATCH, y - margin))
    rgb = matcher.renderer.rgb(video)
    target.setdefault(index, []).append(dict(event=number, xy=[x, y], size=PATCH,
                                             observed=patch(matcher.observe(index).rgb, x, y),
                                             without=patch(rgb, x, y)))


def collect(matcher, index, video):
    """Add a crop from the verified movie to any alternate predictions for this picture."""
    samples = getattr(matcher, "press_samples", {}).get(index)
    if samples:
        rgb = matcher.renderer.rgb(video)
        for sample in samples:
            sample["replay"] = patch(rgb, *sample["xy"])


class PressAudit(ReplayIndex):
    """Keep the original timeline fixed. Start every experiment from the original movie."""

    def __init__(self, machine, initial, solution, matcher, options):
        super().__init__(machine, initial, solution, matcher, options)
        self.options, self.matcher = options, matcher
        self.groups = {}
        for step, indices in zip(solution.alignment, matcher.groups):
            self.groups.setdefault(step, []).extend(indices)
        self.preview = {}
        self.count = 0

    def trial(self, event, first, start, end, bit):
        """Stop at a concrete conflict or an exact rejoin after the button was released."""
        base = start - start % self.stride
        self.machine.restore(self.states[base])
        evidence = None
        for i in range(base, len(self.pads)):
            if self.steps >= self.options.max_trials:
                return "trial_limit", None
            pad = self.pads[i] & ~bit if start <= i < end else self.pads[i]
            video = self.machine.play(pad)
            self.steps += 1
            if i >= start and sha256(video).digest() != self.images[i]:
                event.setdefault("first_raw_change", first + i)
                for index in self.groups.get(i, ()):
                    event.setdefault("first_sampled_change", first + i)
                    if self.matcher.measure([index], video) is None:
                        return "conflict", (index, first + i, video)
                    if evidence is None:
                        evidence = (index, first + i, video)
            if i + 1 >= end and i + 1 in self.states and self.machine.save() == self.states[i + 1]:
                event["rejoined"] = first + i + 1
                break
        if evidence:
            return "fits", evidence
        return ("unsampled" if "first_raw_change" in event else "unchanged"), None

    def test(self, first, start, end, bit, number):
        n = bit.bit_length() - 1
        event = dict(movie_frame=first + start, length=end - start, player=n // 8 + 1,
                     button=PAD_ORDER[7 - n % 8], at_start=start == 0, at_end=end == len(self.pads))
        before = self.steps
        status, evidence = self.trial(event, first, start, end, bit)
        event.update(status=status, trials=self.steps - before)
        if evidence:
            index, row, video = evidence
            metrics = detail(self.matcher, video, index)
            event.update(comparison=dict(movie_frame=row, video_frame=self.options.skip + index, **metrics))
            if self.options.review and self.count < 256:
                illustrate(self.preview, number, self.matcher, index, video, metrics)
                self.count += 1
        return event

    def run(self, first):
        events = []
        tests = sorted(holds(self.pads, self.options.audit_presses))
        for start, end, bit in tests:
            row = self.test(first, start, end, bit, len(events))
            events.append(row)
            if row["status"] == "trial_limit":
                break
            if self.options.progress and len(events) % self.options.progress == 0:
                print(f"sentar checked {len(events)}/{len(tests)} button holds, {self.steps} steps", file=sys.stderr)
        self.matcher.press_samples = self.preview
        counts = Counter(row["status"] for row in events)
        return dict(status="trial_limit" if counts["trial_limit"] else "complete", total=len(tests),
                    tested=len(events) - counts["trial_limit"], trials=self.steps, events=events, counts=dict(counts),
                    first_row=first, end_row=first + len(self.pads) - 1,
                    independent=independent(events, first + len(self.pads)),
                    scope="One button hold deleted at a time. Other buttons, initial state and timing stay fixed. "
                          "A conflict rules out only that edit. Successful edits may interact.")


def describe(report):
    counts = report["counts"]
    unchanged, unseen, different = [counts.get(k, 0) for k in ("unchanged", "unsampled", "fits")]
    return (f"Tested {report['tested']}/{report['total']} individual button holds. "
            f"Without the button, {counts.get('conflict', 0)} trials exceed the recording limits. "
            f"{unchanged} leave all raw pictures unchanged, {unseen} change only unsampled rows "
            f"and {different} still fit with changed sampled pictures. "
            f"{len(report['independent'])} omissions have disjoint replay intervals.")
