"""Local capture-clock corrections for the long-run tracker."""
from __future__ import annotations

from dataclasses import dataclass


def record(track, first, step, shift, confirmations):
    track.drift_steps += shift
    track.slips += abs(shift)
    event = dict(video_frame=track.options.skip + first, step=step, shift=shift,
                 drift=track.drift_steps, preview_matches=confirmations)
    track.stats.setdefault("clock_edits", []).append(event)


@dataclass
class Edit:
    previous: list
    replacement: list

    def changes(self):
        """Report each change in offset at the first picture it affects."""
        if self.previous:
            yield self.previous[0], -1, -1
            if self.replacement:
                yield self.replacement[0][0], 0, 1
        elif self.replacement[0]:
            yield self.replacement[1][0], 1, 1
        else:
            shift = len(self.replacement) - 1
            yield self.replacement[-1][0], shift, shift

    def apply(self, track, step, confirmations):
        groups = track.matcher.groups
        for first, offset, shift in self.changes():
            record(track, first, step + offset, shift, confirmations)
        groups[step - 1].extend(self.previous)
        groups[step:step + 1] = self.replacement
        track.n = len(groups)


def prefix(matcher, group, video):
    for i, index in enumerate(group):
        if matcher.measure([index], video) is None:
            return i
    return len(group)


def proposals(track, step, current):
    group = track.matcher.groups[step]
    bound = track.options.jitter
    if track.drift_steps > -bound:
        count = prefix(track.matcher, group, track.last_video)
        if count:
            rest = [group[count:]] if count < len(group) else []
            yield Edit(group[:count], rest)
    if track.drift_steps < bound and len(group) > 1:
        # Two observations rounded to a single row can straddle a transition.
        count = prefix(track.matcher, group, current)
        if 0 < count < len(group):
            yield Edit([], [group[:count], group[count:]])
    for distance in range(1, min(3, bound - track.drift_steps) + 1):
        yield Edit([], [[] for _ in range(distance)] + [group])


def score(track, step, held, forecast, edit):
    # Reuse the same short continuation for every proposed clock. A gap
    # contributes zero evidence. Never drop a picture from the comparison.
    matches = min(3, len(edit.previous))
    tail = edit.replacement + track.matcher.groups[step+1:step+9]
    for offset, indices in enumerate(tail):
        if matches >= 3:
            break
        if not indices:
            continue
        while len(forecast) <= offset:
            video = track.draw(held)
            if video is None:
                return 0
            forecast.append(video)
        if track.matcher.measure(indices, forecast[offset]) is None:
            break
        matches += len(indices)
    return min(matches, 3)


def adjust(track, step, held, current):
    """Prefer the smallest clock change explaining the most nearby pictures."""
    if step <= track.options.lead or not track.matcher.groups[step]:
        return False
    best, count = None, 0
    forecast = [current]
    for edit in proposals(track, step, current):
        matches = score(track, step, held, forecast, edit)
        if track.failure:
            return False
        if matches > count:
            best, count = edit, matches
            if matches == 3:
                break
    if best is None:
        return revisit_gap(track, step)
    best.apply(track, step, count)
    return True


def revisit_gap(track, step):
    """A repeated picture can also coincide with a spurious timestamp gap."""
    groups = track.matcher.groups
    if groups[step - 1]:
        return False
    indices = groups[step]
    earliest = max(track.options.lead, next(iter(track.checkpoints)),
                   step - track.drift_steps - track.options.jitter)
    for j in range(step - 1, earliest - 1, -1):
        choices = [track.pads[j]] if groups[j] else track.choices(track.pads[j])
        for pad in choices:
            if pad == track.pads[j] and j == step - 1:
                continue
            track.machine.restore(track.checkpoints[j][0])
            video = track.draw(pad)
            if video is None:
                return False
            if track.matcher.measure(indices, video) is None:
                continue
            record(track, indices[0], j, j - step, len(indices))
            groups[j].extend(indices)
            del groups[j + 1:step + 1]
            track.n = len(groups)
            track.replace(j, [pad])
            return True
        if groups[j]:
            break
    return False


def change_across_gap(track, step, held):
    """An input edge and one or more missing pictures may coincide."""
    if step <= track.options.lead:
        return False
    group = track.matcher.groups[step]
    for distance in range(1, min(3, track.options.jitter - track.drift_steps) + 1):
        # Prefer continuing the old hold over the unobserved interval.
        for late in (True, False):
            for pad in track.choices(held):
                if pad == held:
                    continue
                pads = [held if late else pad] * distance + [pad]
                track.machine.restore(track.checkpoints[step][0])
                for choice in pads:
                    video = track.draw(choice)
                    if video is None:
                        return False
                if track.matcher.measure(group, video) is not None:
                    edit = Edit([], [[] for _ in range(distance)] + [group])
                    edit.apply(track, step, len(group))
                    track.replace(step, pads)
                    return True
    return delayed_change(track, step)


def delayed_change(track, step):
    """A dropped picture can hide the first response to an earlier input."""
    groups = track.matcher.groups
    current = groups[step]
    for distance in range(1, min(3, track.options.jitter - track.drift_steps) + 1):
        # Temporarily move the observation, preserving its identity in
        # the match cache. Lookahead uses the corresponding shifted clock.
        groups[step:step] = [[] for _ in range(distance)]
        track.n += distance
        try:
            moves = ((i, pads + [pads[-1]] * distance) for i, pads in track.proposals(step))
            fix = track.repair(step + distance, moves)
        finally:
            del groups[step:step + distance]
            track.n -= distance
        if track.failure:
            return False
        if fix is not None:
            edit = Edit([], [[] for _ in range(distance)] + [current])
            edit.apply(track, step, len(current))
            track.replace(*fix)
            return True
    return False
