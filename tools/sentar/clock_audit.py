"""All order-preserving placements near a measured clock on one fixed movie."""
from __future__ import annotations

from bisect import bisect_left, bisect_right


def feasible(domains):
    """Intersect a greedy prefix and suffix. Repeating a row is allowed.

    Each value at least as large as the smallest feasible predecessor has
    a prefix. The reverse test supplies a compatible suffix. Domains need
    not be contiguous, and two adjacent choices need not be compatible.
    """
    low = 0
    result = []
    for choices in domains:
        possible = choices[bisect_left(choices, low):]
        if not possible:
            raise ValueError("no ordered placement of the video pictures")
        result.append(possible)
        low = possible[0]
    high = result[-1][-1]
    for i in range(len(result) - 2, -1, -1):
        choices = result[i]
        result[i] = choices[:bisect_right(choices, high)]
        high = result[i][-1]
    return result


class Audit:
    """Stream each rendered row once, testing neighboring observations against it."""

    def __init__(self, matcher, rows, radius):
        self.matcher = matcher
        self.rows = rows
        self.radius = radius
        self.domains = [[] for _ in rows]

    def consider(self, row, video):
        left = bisect_left(self.rows, row - self.radius)
        right = bisect_right(self.rows, row + self.radius)
        prepared = None
        for index in range(left, right):
            # The caller checks the chosen assignment with Matcher.inspect.
            if self.rows[index] != row:
                if prepared is None:
                    prepared = self.matcher.prepare(self.matcher.renderer.rgb(video))
                pixels, high, features = prepared
                score, _ = self.matcher.observe(index).compare(pixels, high, self.matcher.tolerance, features)
                if score is None:
                    continue
            self.domains[index].append(row)

    def report(self, first):
        alternatives = []
        for i, rows in enumerate(feasible(self.domains)):
            if self.rows[i] not in rows:
                raise ValueError("clock audit lost the selected movie row")
            if len(rows) > 1:
                alternatives.append([first + i, rows])
        return dict(radius=self.radius, ambiguous=len(alternatives), pictures=len(self.rows),
                    alternatives=alternatives,
                    scope="For this fixed movie, every listed row belongs to at least one nondecreasing "
                          "alignment within the radius and image limits. Repeats and gaps are unrestricted. "
                          "Choices at different pictures can depend on one another.")


def describe(audit):
    return (f"{audit['ambiguous']}/{audit['pictures']} video pictures can move on this movie "
            f"within ±{audit['radius']} rows while preserving order and image limits.")


def gap(domains):
    """Exact extrema of last minus first across ordered paths through these domains."""
    largest = domains[-1][-1] - domains[0][0]
    if len(domains) == 1:
        return [0, 0]
    # For each first choice, the earliest continuation minimizes the end.
    # The first domain is already restricted to feasible initial choices.
    smallest = largest
    for start in domains[0]:
        value = start
        for choices in domains[1:]:
            position = bisect_left(choices, value)
            if position == len(choices):
                raise ValueError("inconsistent alternative movie rows")
            value = choices[position]
        smallest = min(smallest, value - start)
    return [smallest, largest]


def minimum_edits(domains):
    """Independent lower bounds over feasible paths, allowing both endpoints to move."""
    costs = {row: (0, 0) for row in domains[0]}
    for choices in domains[1:]:
        prior, costs = costs, {}
        for row in choices:
            # Repeating a row costs one observation. Moving forward by d
            # leaves d - 1 intervening rows without a video picture.
            allowed = [r for r in prior if r <= row]
            repeats = min(prior[r][0] + (r == row) for r in allowed)
            skips = min(prior[r][1] + max(0, row - r - 1) for r in allowed)
            costs[row] = repeats, skips
    return dict(repeated=min(v[0] for v in costs.values()), unsampled=min(v[1] for v in costs.values()))


def timing(audit, pictures, first, last):
    """Compare sampled-picture intervals and, separately, first-visible-event bounds."""
    extra = dict(audit["alternatives"])
    start = pictures[0]["video_frame"]
    if audit["pictures"] != len(pictures) or not 1 <= audit["radius"] <= 16:
        raise ValueError("invalid clock audit")
    domains = []
    for i in range(max(0, first - 1), last + 1):
        row = pictures[i]["movie_frame"]
        choices = extra.get(start + i, [row])
        if (not isinstance(choices, list) or row not in choices or
                not all(type(x) is int and x >= 0 and abs(x-row) <= audit["radius"] for x in choices)
                or sorted(set(choices)) != choices):
            raise ValueError("invalid movie rows in clock audit")
        domains.append(choices)
    checked = feasible(domains)
    if checked != domains:
        raise ValueError("inconsistent movie rows in clock audit")
    i = int(first > 0)
    samples = gap(domains[i:])
    bracket = None
    if (i and set(domains[0]).isdisjoint(domains[1])
            and set(domains[-2]).isdisjoint(domains[-1])):
        # An event may have happened one step after its predecessor or
        # on the first sampled row showing the change, inclusive.
        bracket = [gap(domains[1:-1])[0] + 1, gap(domains)[1] - 1]
    return dict(radius=audit["radius"], start_rows=domains[i], end_rows=domains[-1],
                mapped_range=samples, frame_range=bracket, minimum=minimum_edits(domains[i:]))


def check_counter(audit, pictures, readings, offset):
    """Score the masked counter after replay. Also test all its readings jointly."""
    variants = dict(audit["alternatives"])
    possible = 0
    last = 0
    consistent = True
    for picture in pictures:
        frame = picture["video_frame"]
        choices = variants.get(frame, [picture["movie_frame"]])
        if frame in readings:
            wanted = readings[frame] - offset
            if wanted in choices:
                possible += 1
            else:
                consistent = False
            choices = [wanted]
        index = bisect_left(choices, last)
        if index == len(choices):
            consistent = False
        else:
            last = choices[index]
    return dict(included=possible, jointly_possible=consistent)
