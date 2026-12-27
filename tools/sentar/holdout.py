"""Measure regions that were hidden during the search, keeping the recovered RNM fixed."""
from __future__ import annotations

from .onset import area
from .vision import View


def regions(options):
    """Only pixels outside the original playfield comparison can serve as a holdout."""
    if options.track is None and options.backtrack is None:
        raise ValueError("--holdout needs a recorded --track or --backtrack tile limit")
    visible = View(options)
    areas = []
    for box in options.holdout:
        view = area(options, box)
        if any(a and b for a, b in zip(visible.mask, view.mask)):
            raise ValueError("each --holdout rectangle must lie entirely inside an ignored region")
        areas.append(view)
    return areas


def minimize(rows, domains):
    """Minimize rejected pictures on one nondecreasing clock, then changes, then distance.

    Each sorted domain maps replay row to a bit mask of failed regions. Prefix
    minima allow a repeated row, and keep this linear in the number of choices.
    """
    if not rows or len(domains) != len(rows):
        raise ValueError("expected one holdout domain per picture")
    history = []
    scores = [(0, (0, 0, 0, -1))]
    for original, choices in zip(rows, domains):
        prior, scores = scores, []
        parents = {}
        best = None
        i = 0
        for row in sorted(choices):
            while i < len(prior) and prior[i][0] <= row:
                value = prior[i][1]
                if best is None or value < best:
                    best = value
                i += 1
            if best is None:
                continue
            failures, moved, distance, parent = best
            parents[row] = parent
            score = (failures + bool(choices[row]), moved + (row != original),
                     distance + abs(row - original), row)
            scores.append((row, score))
        if not scores:
            raise ValueError("no ordered clock for the holdout check")
        history.append(parents)
    row = min(score for _, score in scores)[-1]
    path = []
    for parents in reversed(history):
        path.append(row)
        row = parents[row]
    return list(reversed(path))


def runs(numbers):
    """Inclusive intervals in the original video."""
    result = []
    for number in numbers:
        if result and result[-1][1] + 1 == number:
            result[-1][1] = number
        else:
            result.append([number, number])
    return result


def describe(check):
    total = check["pictures"]
    message = (f"Hidden regions fit together on {total - check['failed']}/{total} pictures "
               "at the recorded positions.")
    if check["radius"]:
        count = check["minimum_failed"]
        message += (f" At least {count} pictures still disagree within ±{check['radius']} rows "
                    f"on one ordered clock. A best fit moves {len(check['moves'])} pictures.")
    return message + " " + check["scope"]


def summarize(boxes, pictures, domains, radius):
    rows = [p["movie_frame"] for p in pictures]
    path = minimize(rows, domains)
    failures, remaining, moves = [], [], []
    missed = [[] for _ in boxes]
    for picture, choices, old, new in zip(pictures, domains, rows, path):
        frame = picture["video_frame"]
        if choices[old]:
            failures.append(frame)
        if choices[new]:
            remaining.append(frame)
        if new != old:
            moves.append([frame, new])
        for k, numbers in enumerate(missed):
            if choices[old] & (1 << k):
                numbers.append(frame)
    regions = [dict(box=list(box), failed=len(errors), intervals=runs(errors))
               for box, errors in zip(boxes, missed)]
    return dict(pictures=len(rows), radius=radius, regions=regions, moves=moves,
                failed=len(failures), intervals=runs(failures), minimum_failed=len(remaining),
                remaining=runs(remaining),
                scope="Each region uses the original tile and scanline limits separately. "
                      "The movie, screen offsets and saved clock stay unchanged. "
                      "Overlays, encoding errors and missing frames can also cause mismatches.")


def measure(views, field, observed, reference, point, choices):
    """Keep the primary replay's chosen registration, even on alternative rows."""
    shift = point["shift"]
    actual = [view.project(observed, *shift) for view in views]
    visible = None
    result = {}
    for row in choices:
        frame = reference.picture(row)
        # The clock audit accepts any original shift. Recheck the fixed
        # shift for alternative rows when more than one shift was allowed.
        if row != point["movie_frame"] and len(field.shifts) > 1:
            if visible is None:
                visible = field.project(observed, *shift)
            if not field.tiles_fit(field.project(frame), visible):
                continue
        result[row] = sum(1 << k for k, view in enumerate(views)
                          if not view.tiles_fit(view.project(frame), actual[k]))
    return result


def check(capture, reference, matcher, opts, report, preview=False):
    views = regions(opts)
    choices = dict(report.get("clock_audit", {}).get("alternatives", []))
    domains = []
    examples = [None] * len(views)
    for i, point in enumerate(report["pictures"]):
        original, frame = point["movie_frame"], point["video_frame"]
        rows = choices.get(frame, [original])
        observed = capture.picture(i)
        scores = measure(views, matcher.view, observed, reference, point, rows)
        domains.append(scores)
        if preview and scores[original]:
            from .review import png
            for k, view in enumerate(views):
                if scores[original] & (1 << k) and examples[k] is None:
                    size = opts.holdout[k][2:]
                    examples[k] = dict(frame=frame, row=original,
                                       observed=png(view.extract(observed, *point["shift"]), *size),
                                       replay=png(view.extract(reference.picture(original)), *size))
    if preview:
        report["holdout_examples"] = examples
    return summarize(opts.holdout, report["pictures"], domains, opts.audit_clock)
