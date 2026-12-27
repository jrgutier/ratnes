"""Fast forward through holds. At a mismatch, test changes to recent inputs."""
from __future__ import annotations

from collections import OrderedDict
import sys

from .backtrack import Backtrack
from . import history
from .search import Node, Trace, extend, opposing


class Track(Backtrack):
    """Keep a rolling interval of exact emulator checkpoints and one accepted path."""

    def __init__(self, machine, matcher, options):
        super().__init__(machine, matcher, options)
        self.n = len(matcher.groups)
        limit = min(options.max_states, options.rewind)
        # Share long trial prefixes within the same budget as the checkpoint ring.
        # In a short window the extra row of history is more useful than this cache.
        self.cache_prefix = limit >= 8
        self.width = limit - int(self.cache_prefix)
        self.checkpoints = OrderedDict()
        self.history = OrderedDict()
        self.pads = []
        self.miss = None
        self.last_video = None
        self.drift_steps = 0
        self.slips = 0
        self.nominal = [i for i, g in enumerate(matcher.groups) for _ in g] if options.jitter else []
        self.seed = getattr(options, "seed", ())
        if len(self.seed) > self.n:
            raise ValueError("--resume exceeds the number of selected console steps")
        self.stats = dict(trials=0, corrections=0, proposals=0, reused_steps=0, peak_states=1, deepest=0)

    def retained(self):
        return len(self.checkpoints) + len(self.history)

    def choices(self, pad):
        # An apparently held chord can hide an earlier reversal. Prefer a
        # single direction for a long hold. Still try the complete alphabet.
        for chord in (False, True):
            for choice in super().choices(pad):
                if opposing(choice) == chord:
                    yield choice

    def draw(self, pad):
        if self.stats["trials"] >= self.options.max_trials:
            self.failure = "trial_limit"
            return None
        self.stats["trials"] += 1
        if self.options.progress and self.stats["trials"] % 20000 == 0:
            print(f"sentar {self.stats['trials']} trials, testing repairs at step {len(self.pads)}",
                  file=sys.stderr, flush=True)
        return self.machine.play(pad)

    def try_step(self, i, pad):
        video = self.draw(pad)
        if video is None or self.matcher.compare(i, video) is None:
            return None
        return video

    def proposals(self, end, distant=False):
        """A change can be held to the present or released back into the current path."""
        for i in reversed(self.checkpoints):
            if (end - i >= 8) != distant:
                continue
            original = self.pads[i] if i < end else self.held()
            for new in self.choices(original):
                if new == original:
                    continue
                hold = [new] * (end - i + 1)
                if i < end:
                    tap = [new, *self.pads[i + 1:end], self.held()]
                    if tap != hold and opposing(new):
                        yield i, tap
                yield i, hold
                if i < end and tap != hold and not opposing(new):
                    yield i, tap

    def pivots(self, end):
        """Clean up one short excursion before retrying the latest held value."""
        path = [*self.pads, self.held()]
        for i in reversed(self.checkpoints):
            if i + 1 >= end or i == 0 or path[i - 1] == path[i]:
                continue
            for new in self.choices(path[i]):
                yield i, [new] + [self.held()] * (end - i)
            if path[i] == path[i + 1]:
                continue
            for k in range(i + 1, min(i + 4, end)):
                if path[k] == path[k + 1]:
                    continue
                for new in self.choices(path[i]):
                    yield i, [new, *([path[k + 1]] * (k - i)), *path[k + 1:]]

    def pairs(self, end):
        """Try two short changes, including pulses separated by an accepted input."""
        path = [*self.pads, self.held()]
        for gap in (1, 2):
            for i in reversed(self.checkpoints):
                if i + gap > end or end - i >= 8:
                    continue
                j = i + gap
                for new in self.choices(path[i]):
                    if new == path[i]:
                        continue
                    for after in self.choices(new):
                        if after != path[j] and (gap > 1 or after != new):
                            yield i, [new, *path[i + 1:j], after, *path[j + 1:]]

    def taps(self, end):
        """A late tap can compensate for a missed earlier change for many frames."""
        path = [*self.pads, self.held()]
        first = next(iter(self.checkpoints))
        for i in range(end - 1, max(0, first - 1), -1):
            base = path[i - 1]
            if path[i] == base or path[i + 1] != base:
                continue
            for direction in (-1, 1):
                j = i + direction
                while first <= j < end and path[j] == base:
                    start = min(i, j)
                    revised = path[start:]
                    revised[i - start] = base
                    for new in self.choices(base):
                        if new != base:
                            revised[j - start] = new
                            yield start, revised.copy()
                    j += direction

    def slides(self, end):
        """Adjust the duration of either hold at an earlier edge. Preserve later events."""
        path = [*self.pads, self.held()]
        first = next(iter(self.checkpoints))
        for i in range(end - 1, first, -1):
            before, after = path[i - 1], path[i]
            if before == after:
                continue
            for duration in range(1, min(i - first, 12) + 1):
                if path[i - duration] != before:
                    break
                yield i - duration, [after] * duration + path[i:]
            for duration in range(1, min(end - i, 12) + 1):
                if path[i + duration - 1] != after:
                    break
                yield i, [before] * duration + path[i + duration:]

    def endings(self, start, base, durations=(2, 1, 3)):
        """A correction to an old event can still need a fresh button change."""
        yield start, base
        for duration in durations:
            if duration >= len(base):
                continue
            for last in self.choices(base[-duration]):
                if last != base[-duration]:
                    yield start, base[:-duration] + [last] * duration

    def filled(self, end):
        """Remove a single interruption before a new input."""
        path = [*self.pads, self.held()]
        first = next(iter(self.checkpoints))
        for i in range(end - 2, max(first - 1, 0, end - 12), -1):
            if path[i - 1] == path[i + 1] and path[i] != path[i - 1]:
                yield from self.endings(i, [path[i - 1], *path[i + 1:]])

    def chords(self, end):
        """An entire hold may have missed one button even after the direction changed."""
        first = next(iter(self.checkpoints))
        path = [*self.pads, self.held()]
        stop = end
        for start in range(end - 1, first - 1, -1):
            if start != first and path[start] == path[start - 1]:
                continue
            length, stop = stop - start, start
            if length < 8 or not path[start]:
                continue
            for index in range(16):
                bit = 1 << index
                held = path[start] ^ bit
                if held not in self.allowed:
                    continue
                revised = [(p & ~bit) | (held & bit) for p in path[start:]]
                if not all(p in self.allowed for p in revised):
                    continue
                # Close isolated one-row interruptions as a separate trial.
                closed = revised.copy()
                for k in range(1, len(closed) - 1):
                    if revised[k - 1] == revised[k + 1]:
                        closed[k] = revised[k - 1]
                if revised != closed:
                    yield from self.endings(start, closed)
                yield from self.endings(start, revised)

    def releases(self, end):
        """Try a return to neutral after an old tap before enumerating distant starts."""
        if 0 not in self.allowed:
            return
        first = next(iter(self.checkpoints))
        for i in range(end - 8, first - 1, -1):
            if i == first or self.pads[i] != self.pads[i - 1]:
                if i + 1 < end:
                    yield i + 1, [0] * (end - i)
                yield i, [0] * (end - i + 1)

    def interruptions(self, end):
        """Lift one button for a short interval before the most recent switch."""
        first = next(iter(self.checkpoints))
        path = [*self.pads, self.held()]
        for duration in range(1, 7):
            for i in range(end - duration - 2, max(first - 1, end - 14), -1):
                pad = path[i]
                if not pad or any(x != pad for x in path[i:i + duration + 1]):
                    continue
                for index in range(pad.bit_length() - 1, -1, -1):
                    lifted = pad & ~(1 << index)
                    if lifted != pad and lifted in self.allowed:
                        yield from self.endings(i, [lifted] * duration + path[i + duration:])

    def rolls(self, end, distant=False):
        """Split a change into two taps. An older pair may be followed by a new change."""
        if 0 not in self.allowed:
            return
        first = next(iter(self.checkpoints))
        for i in range(end - 1, first, -1):
            if (end - i >= 8) != distant:
                continue
            a, b = self.pads[i - 1:i + 1]
            if a == b or not a or not b:
                continue
            if distant and self.pads[i - 1] != self.pads[max(0, i - 2)]:
                # A long pause after a reversal is plausible at the end of
                # a hold. Trying it at every switch in a rapid alternation
                # would crowd out the other proposals.
                continue
            for new in self.subsets(b):
                for old in self.subsets(a):
                    for start in (i - 1, i):
                        if start + 2 > end:
                            continue
                        base = [new, 0, old] + [0] * (end - start - 2)
                        if distant:
                            yield from self.endings(start, base)
                        else:
                            yield start, base

    def subsets(self, pad):
        """Visit small subchords first."""
        choices = [v for v in self.allowed if v and v & pad == v]
        return sorted(choices, key=lambda v: (bin(v).count("1"), v))

    def echoes(self, end):
        """Reuse a previously observed pair of taps where the first press recurs."""
        if 0 not in self.allowed:
            return
        first = next(iter(self.checkpoints))
        path = [*self.pads, self.held()]
        # Learn from earlier inputs on this path only. A chord may gain
        # another button the next time a short movement repeats.
        for i in range(end - 2, first + 2, -1):
            if not path[i] or path[i - 1]:
                continue
            for k in range(i - 3, max(-1, first - 33), -1):
                a, pause, b = path[k:k + 3]
                if not a or pause or not b or a & path[i] != a:
                    continue
                base = [path[i], 0, b] + [0] * (end - i - 2)
                yield i, base
                for j in range(i + 3, min(i + 10, end - 1)):
                    if (path[j] == path[j - 1] or path[j] & a != a):
                        continue
                    revised = base.copy()
                    revised[j-i:j-i+3] = [path[j], 0, b]
                    yield i, revised
                    # A single press may have been prolonged in the model
                    # while the game was ignoring the controller.
                    if k + 3 >= first and k + 3 < i and path[k + 3] == b:
                        p = k + 3
                        while p < i and path[p] == b:
                            p += 1
                        yield k + 3, [0] * (p - k - 3) + path[p:i] + revised

    def pauses(self, end):
        """Try a missed release before a short reversal, with a tap on either side."""
        if 0 not in self.allowed:
            return
        first = next(iter(self.checkpoints))
        for turn in range(end - 1, max(first, end - 6), -1):
            before, after = self.pads[turn - 1:turn + 1]
            if not before or before == after:
                continue
            for i in range(turn - 2, max(first - 1, turn - 10), -1):
                if self.pads[i] != before:
                    break
                pause = [0] * (turn - i - 1)
                for press in self.choices(before):
                    for resume in self.choices(before):
                        yield i, [*pause, press, after] + [resume] * (end - turn)

    def pulses(self, end):
        """Try releasing a long hold interrupted by one more tap of the old chord."""
        for i in reversed(self.checkpoints):
            if i < 1 or not 2 <= end - i <= 10:
                continue
            prior = self.pads[i - 1]
            if self.pads[i] != prior:
                continue
            for release in self.choices(prior):
                if release == prior or release & prior != release:
                    continue
                for tap in self.choices(prior):
                    if tap != release and tap & prior == tap:
                        yield i, [release, tap] + [release] * (end - i - 1)

    def rejoin(self, i, pads, j, stop):
        """Skip a checked hold only after the entire emulator state converges."""
        k = j - i
        if j + 8 > stop or pads[k:k + 8] != self.pads[j:j + 8]:
            return j
        # Probe near the start of each common run. Testing at every
        # matching row would save a state even on paths that never merge.
        if k > 4 and pads[k - 4:k] == self.pads[j - 4:j]:
            return j
        if self.machine.save() != self.checkpoints[j][0]:
            return j
        at = j + 8
        while at < stop and pads[at - i] == self.pads[at]:
            at += 1
        self.machine.restore(self.checkpoints[at][0])
        self.stats["rejoined_steps"] = self.stats.get("rejoined_steps", 0) + at - j
        return at

    def evaluate(self, i, pads, target, shared, cache, verified):
        """Score by first failing step. The lookahead is advisory and never committed."""
        self.stats["proposals"] += 1
        count = 0
        state = self.checkpoints[i][0]
        if cache and cache[0] == i and pads[:len(cache[1])] == cache[1]:
            count, state = len(cache[1]), cache[2]
            self.stats["reused_steps"] += count
            if state is None:
                return i + count - 1
        self.machine.restore(state)
        j = i + count
        stop = min(verified, i + len(pads), target) if self.cache_prefix and self.options.rescue else 0
        while j < target:
            pad = pads[min(j - i, len(pads) - 1)]
            if self.try_step(j, pad) is None:
                if j < i + shared:
                    cache[:] = [i, pads[:j - i + 1], None]
                return j
            if j + 1 == i + shared:
                cache[:] = [i, pads[:shared], self.machine.save()]
                self.stats["peak_states"] = max(self.stats["peak_states"], self.retained() + 1)
            j += 1
            if j < stop:
                after = self.rejoin(i, pads, j, stop)
                if j < i + shared <= after:
                    cache[:] = [i, pads[:shared], self.checkpoints[i + shared][0]]
                j = after
        return target

    def repair(self, end, proposals, verified=None, extra_preview=0):
        if verified is None:
            verified = len(self.pads)
        best = end
        chosen = None
        target = min(self.n, end + self.options.lookahead + extra_preview + 1)
        cache = []
        item = next(proposals, None)
        while item is not None:
            i, pads = item
            item = next(proposals, None)
            shared = 0
            if item and item[0] == i and self.cache_prefix:
                for a, b in zip(pads, item[1]):
                    if a != b:
                        break
                    shared += 1
            reached = self.test_move(i, pads, target, shared, cache, verified)
            if self.failure:
                return None
            if reached > best:
                best = reached
                chosen = i, pads
                if reached == target:
                    break
        return chosen

    def test_move(self, i, pads, target, shared, cache, verified):
        """Remember short failures only on the unchanged part of this repair's clock."""
        if not self.cache_prefix or not self.options.rescue:
            return self.evaluate(i, pads, target, shared, cache, verified)
        # During follow(), the checkpoints are fixed until a repair is
        # accepted. An alternative clock may have reassigned observations
        # from 'verified' onwards. Do not use or remember those failures.
        size = min(verified - i, target - i, len(pads), 8)
        for k in range(1, size + 1):
            if (i, tuple(pads[:k])) in self.dead:
                self.stats["rejected_prefixes"] = self.stats.get("rejected_prefixes", 0) + 1
                return i + k - 1
        reached = self.evaluate(i, pads, target, shared, cache, verified)
        if not self.failure and reached < i + size:
            self.dead[i, tuple(pads[:reached - i + 1])] = True
            if len(self.dead) > 4096:
                self.dead.popitem(last=False)
        return reached

    def held(self):
        pad = self.pads[-1] if self.pads else getattr(self.options, "initial_hold", self.options.previous_pad)
        if pad in self.allowed:
            # Do not prolong a menu press or an opposing pair by default.
            if pad & 0x0c0c and 0 in self.allowed:
                return 0
            if opposing(pad):
                # Prefer the previous direction if a one-row chord interrupted a hold.
                if len(self.pads) >= 2:
                    previous = self.pads[-2]
                    if not opposing(previous) and previous & pad == previous:
                        return previous
                for choice in self.choices(pad):
                    if not opposing(choice):
                        return choice
            return pad
        return 0 if 0 in self.allowed else self.options.pads[0]

    def accept(self, pad, video):
        self.dead.clear()
        self.last_video = video
        i = len(self.pads)
        chain = extend(self.checkpoints[i][1], video)
        self.pads.append(pad)
        if len(self.checkpoints) == self.width:
            history.archive(self, *self.checkpoints.popitem(last=False))
        self.checkpoints[i + 1] = self.machine.save(), chain
        self.stats["peak_states"] = max(self.stats["peak_states"], self.retained())
        self.stats["deepest"] = max(self.stats["deepest"], i + 1)

    def replace(self, start, choices):
        self.replaced_from = start
        self.machine.restore(self.checkpoints[start][0])
        while len(self.pads) > start:
            self.checkpoints.popitem()
            self.pads.pop()
        for pad in choices:
            video = self.machine.play(pad)
            if self.matcher.compare(len(self.pads), video) is None:
                raise ValueError("correction changed during replay")
            self.accept(pad, video)
        self.stats["corrections"] += 1

    def frontier(self):
        if self.seed:
            self.stats["resumed"] = min(len(self.seed), len(self.pads))
            self.stats["revised"] = sum(a != b for a, b in zip(self.seed, self.pads))
        trace = Trace(0)
        for i, pad in enumerate(self.pads):
            trace = Trace(i + 1, [(trace, pad)])
        state, chain = self.checkpoints[len(self.pads)]
        return [Node(state, trace, chain=chain, slips=self.slips)]

    def alternatives(self, end):
        """Use spare states for a local beam only when the user requested one."""
        width = min(self.options.rescue, (self.options.max_states - self.retained() - 1) // 2)
        if width <= 0:
            return
        from .rescue import axes, coast, reopen
        self.stats["reopened"] = self.stats.get("reopened", 0) + 1
        result = coast(self, end, width) if self.options.jitter or self.seed else None
        if not result and not self.failure:
            result = reopen(self, end, width)
        if not result and not self.failure:
            result = axes(self, end, width)
        if result:
            self.stats["repaired_windows"] = self.stats.get("repaired_windows", 0) + 1
            yield result

    def drift(self, end):
        if self.options.rescue:
            from .rescue import drift, turns
            if self.options.jitter:
                from .long_hold import after_tap, combined, interrupted_turn, pauses
                from .long_hold import simplified, turn_and_release, two_edges
                yield from turns(self, end)
                yield from after_tap(self, end)
                yield from two_edges(self, end)
                yield from turn_and_release(self, end)
                yield from combined(self, end)
                yield from pauses(self, end)
                if not interrupted_turn(self, end):
                    yield from simplified(self, end)
            yield from drift(self, end)

    def methods(self, i):
        """Prioritize local changes over increasingly expensive edits to older holds."""
        return (self.proposals(i), self.rolls(i), self.pulses(i), self.slides(i), self.releases(i),
                self.echoes(i), self.filled(i), self.chords(i), self.pivots(i), self.taps(i),
                self.drift(i), self.alternatives(i), self.pairs(i), self.interruptions(i),
                self.pauses(i), self.rolls(i, True),
                self.proposals(i, True))

    def action_edits(self, i):
        from .long_hold import interrupted_turn, pulse_lengths, retap, simplified, turn_on_press
        yield from pulse_lengths(self, i)
        yield from turn_on_press(self, i)
        yield from retap(self, i)
        if interrupted_turn(self, i):
            yield from simplified(self, i)

    def retry_clock(self, i, held):
        from .retime import change_across_gap, retry_burst, stutter, undo_gap
        if self.options.rescue:
            release = self.repair(i, self.action_edits(i))
            if release is not None:
                self.replace(*release)
                return True
            if self.failure:
                return False
        if change_across_gap(self, i, held):
            return True
        if self.options.rescue:
            from .late_clock import balance, revisit
            for recover in (stutter, retry_burst, undo_gap, revisit, balance):
                if self.failure:
                    return False
                if recover(self, i):
                    return True
        return False

    def follow(self, i):
        """A resumed guess and the usual hold must start at the same checkpoint."""
        self.dead.clear()
        self.miss = None
        held = self.held()
        if i < len(self.seed) and self.seed[i] != held:
            video = self.try_step(i, self.seed[i])
            if video is not None:
                self.accept(self.seed[i], video)
                return True
            if self.failure:
                return False
            self.machine.restore(self.checkpoints[i][0])
        video = self.draw(held)
        if video is None:
            return False
        if self.matcher.compare(i, video) is not None:
            self.accept(held, video)
            return True
        self.miss = held, video
        if self.options.jitter:
            from .retime import adjust
            if adjust(self, i, held, video):
                self.machine.restore(self.checkpoints[len(self.pads)][0])
                return True
        methods = iter(self.methods(i))
        if not self.failure:
            quick = self.repair(i, next(methods))
            if quick is not None:
                self.replace(*quick)
                return True
        if self.options.jitter and not self.failure and self.retry_clock(i, held):
            return True
        if not self.failure and history.retry(self, i):
            return True
        for proposals in methods:
            if self.failure:
                break
            choice = self.repair(i, proposals)
            if choice is not None:
                self.replace(*choice)
                return True
        return False

    def tally(self, i, observed, cost, ok):
        """Keep a short list of places where the search spent the most time."""
        if cost < 100 or not observed:
            return
        first = i if self.replaced_from is None else self.replaced_from
        entry = dict(video_frame=self.options.skip + observed[0], trials=cost,
                     rewind=i - first, resolved=ok)
        largest = self.stats.setdefault("costliest", [])
        largest.append(entry)
        largest.sort(key=lambda item: item["trials"], reverse=True)
        del largest[10:]

    def run(self):
        finish = None
        if getattr(self.options, "through", None):
            from .cue_transfer import Finish
            finish = Finish(self.options)
        self.checkpoints[0] = self.machine.save(), b""
        while len(self.pads) < self.n:
            i = len(self.pads)
            before = self.stats["trials"]
            observed = self.matcher.groups[i]
            self.replaced_from = None
            ok = self.follow(i)
            self.tally(i, observed, self.stats["trials"] - before, ok)
            if not ok:
                self.stop(self.failure or "tracking_lost", i)
                return self.frontier() if i and self.options.keep_prefix else []
            if len(self.pads) <= i:
                continue
            if finish:
                step = len(self.pads) - 1
                event = finish.entered(self.matcher, self.last_video, self.matcher.groups[step])
                if event:
                    self.stats["finish"] = event
                    break
            if self.options.progress and (i + 1) % self.options.progress == 0:
                print(f"sentar tracked {i+1}/{self.n} steps, {self.stats['corrections']} corrections, "
                      f"{self.stats['trials']} trials", file=sys.stderr, flush=True)
        return self.frontier()
