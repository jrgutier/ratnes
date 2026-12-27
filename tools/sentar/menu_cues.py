"""Time a menu wait by matching cuts on either side of the final Start press."""
from __future__ import annotations

from bisect import bisect_left, bisect_right

from tools.video.movie_util import parse_pad_str
from .menu import pulse

SELECT = parse_pad_str("S")


def peak(ref, measure, interval, channels):
    """Use the largest cut in each interval. Small animations are unreliable anchors."""
    changes = ((measure(ref(i - 1), ref(i)), i) for i in interval)
    strength, at = max(changes, default=(0, 0))
    if strength * 2 < 24 * channels:
        return None
    return strength, at


def observe(side, interval, span, anchor, pattern, video, steps, skip):
    """Use the two adjacent pictures of each cut. Recurrent matches stay unresolved."""
    ref, measure, channels, row, _ = pattern
    cue = peak(ref, measure, interval, channels)
    if not cue:
        return dict(side=side, status="no_cut")
    strength, i = cue
    left, right = ref(i - 1), ref(i)
    expected = steps[anchor] - (row - i)
    lower = max(1, bisect_left(steps, expected - span))
    upper = bisect_right(steps, expected + span, hi=anchor)
    hits = []
    for j in range(lower, upper):
        error = measure(video(j - 1), left) + measure(video(j), right)
        if 2 * error < strength:
            hits.append((error, j))
    hits.sort()
    result = dict(side=side, movie_frame=i, candidates=len(hits))
    if not hits:
        return dict(result, status="missing")
    error, at = hits[0]
    if len(hits) > 1 and (hits[1][0] - error) * 10 <= strength:
        return dict(result, status="ambiguous")
    return dict(result, status="matched", video_frame=skip + at, error=round(error / strength, 6),
                elapsed=round(steps[anchor] - steps[at], 6), delta=round(expected - steps[at], 6))


def find(pads, radius, anchor, pattern, video, steps, skip):
    """Clock changes before the press move both cues. Changes after it vary only one wait."""
    low, press, _ = pulse(pads)
    row = pattern[3]
    # Toggling the cursor can keep a title visible longer. Only the
    # observation window crosses Select, the editable wait still ends there.
    if low and pads[low - 1] == SELECT:
        while low and pads[low - 1] in (0, SELECT):
            low -= 1
        before = range(max(1, low + 1, press - 1200), press)
    else:
        before = range(max(1, low + 1, press - 600), press)
    # A cut earlier than the pulse constrains total duration. A cut
    # immediately after it estimates the time from Start to gameplay.
    after = range(press + 1, min(press + 33, row))
    pre = observe("before", before, radius * 2 + 4, anchor, pattern, video, steps, skip)
    post = observe("after", after, radius + 4, anchor, pattern, video, steps, skip)
    return [pre, post]


def residuals(cues, trial, press, start):
    """Estimate clock error in rows, without claiming a match to unseen menu inputs."""
    change = trial["start_frame"] - start
    wait = change - (trial["press"] - press)
    return {cue["side"]: round((change if cue["side"] == "before" else wait) - cue["delta"], 6)
            for cue in cues if cue["status"] == "matched"}


def choose(attempts, cues, press, start):
    """A timing cue can only break a tie in the original visual comparison."""
    tied = []
    best = min(trial["loss"] for trial in attempts)
    for trial in attempts:
        if trial["loss"] == best:
            errors = residuals(cues, trial, press, start)
            if errors:
                trial["cue_errors"] = errors
            tied.append((sum(abs(e) for e in errors.values()), abs(trial["press"] - press), trial["press"], trial))
    return min(tied)[-1]
