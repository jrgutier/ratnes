"""Retest the time of a menu press while keeping the gameplay inputs fixed."""
from __future__ import annotations

from copy import copy
from itertools import groupby

from tools.video.movie_util import parse_pad_str
from .align import sample_grid
from .emulator import advance, append_inputs, format_input, gamepads, split_candidate
from .search import extend
from .vision import Matcher, _LOW, loss, packed

START = parse_pad_str("T")


class Limit(ValueError):
    """A menu test spent its independent frame budget."""


def pulse(pads):
    """Require a final, isolated player-one Start press and a wait afterwards."""
    stop = len(pads)
    while stop and not pads[stop - 1]:
        stop -= 1
    first = stop
    while first and pads[first - 1] == START:
        first -= 1
    if first == stop or len(pads) - stop < 2:
        raise ValueError("menu testing needs an opening ending with Start alone, then at least two idle rows")
    low = first
    while low and not pads[low - 1]:
        low -= 1
    if low and pads[low - 1] & START and first > low:
        low += 1
    return low, first, stop


class Menu:
    """Find the same transition again, then score the original proposed gameplay."""

    def __init__(self, machine, matcher, options):
        self.machine, self.matcher = machine, matcher
        self.radius = options.fit_menu
        self.cues = getattr(options, "observed_menu_cuts", ())
        self.budget = options.max_trials
        self.trials = 0
        mask = bytes(sample_grid(matcher.view.mask, 1))
        if not any(mask):
            raise ValueError("menu fitting needs some visible grid points")
        self.mask = int.from_bytes(mask * 3, "little") * 255
        self.size = len(mask) * 3
        self.bias = int.from_bytes(b"\x80" * self.size, "little")

    def spend(self, count):
        if self.trials + count > self.budget:
            raise Limit("--fit-menu exceeded --max-trials, shorten the sample or increase the budget")
        self.trials += count

    def advance(self, count, pad=0):
        if count:
            self.spend(count)
            self.machine.step_n(count, pad & 255, pad >> 8)

    def picture(self):
        self.spend(1)
        rgb = self.matcher.renderer.rgb(self.machine.play(0))
        grid = b"".join(sample_grid(rgb[c:], 3) for c in range(3))
        return packed(grid, _LOW) & self.mask

    def distance(self, a, b):
        return loss(self.bias + a, b, self.size)

    def transition(self, length, anchor):
        """Select an onset in the *original* idle tail before changing its length."""
        if anchor is not None and not 1 <= anchor < length:
            raise ValueError("--anchor must have two adjacent pictures in the final menu wait")
        first = max(1, length - 90) if anchor is None else anchor
        self.advance(first - 1)
        previous = self.picture()
        best = None
        for i in range(first, length if anchor is None else anchor + 1):
            image = self.picture()
            best = max(best or (0,), (self.distance(image, previous), i, previous, image))
            previous = image
        if not best[0]:
            raise ValueError("no visible menu transition, check --start or choose --anchor")
        return best

    def align(self, template):
        """Search the neighboring idle lengths. Do not skip ambiguous onsets silently."""
        strength, offset, before, after = template
        first = max(1, offset - self.radius)
        self.advance(first - 1)
        previous = self.picture()
        choices = []
        for i in range(first, offset + self.radius + 1):
            image = self.picture()
            error = self.distance(previous, before) + self.distance(image, after)
            if 2 * error < strength:
                choices.append((error, i))
            previous = image
        return sorted(choices)

    def score(self, pads):
        value, chain = 0, b""
        for i, pad in enumerate(pads):
            self.spend(1)
            video = self.machine.play(pad)
            score = self.matcher.compare(i, video)
            if score is None:
                self.miss = video
                return None, i
            value += score
            chain = extend(chain, video)
        return value, chain.hex()

    def pilot(self, start, options):
        """Rank initial holds on a short sample, before applying any hard image cutoff."""
        count = min(48, len(self.matcher.groups))
        if not any(self.matcher.groups[:count]):
            raise ValueError("--fit-menu needs an observation within the first 48 steps")
        advance(self.machine, start)
        state = self.machine.save()
        scores = []
        for pad in options.pads:
            self.machine.restore(state)
            cost, _ = self.score([pad] * count)
            scores.append((cost, bin(pad).count("1"), pad))
        best, _, pad = min(scores)
        tied = [format_input(p, options.players) for score, _, p in scores if score == best]
        return [pad] * count, dict(steps=count, hold=format_input(pad, options.players),
                                   tied=tied, tested=len(scores))

    def attempt(self, state, wait, hold, template, tail, pads):
        self.machine.restore(state)
        self.advance(wait)
        self.advance(hold, START)
        pressed = self.machine.save()
        options = self.align(template)
        if not options:
            return dict(status="no_transition")
        error, offset = options[0]
        if len(options) > 1 and options[1][0] == error:
            return dict(status="ambiguous_transition")
        self.machine.restore(pressed)
        idle = offset + tail
        self.advance(idle)
        score, result = self.score(pads)
        trial = dict(idle=idle, transition_error=round(error / template[0], 6))
        if score is None:
            return dict(trial, status="mismatch", step=result)
        return dict(trial, status="scored", loss=score, chain=result)

    def prepare(self, opening, anchor):
        low, press, stop = pulse(opening)
        low = max(low, press - self.radius)
        hold = stop - press
        self.machine.restore(self.machine.cold)
        for pad, rows in groupby(opening[:low]):
            self.advance(sum(1 for _ in rows), pad)
        state = self.machine.save()
        self.advance(press - low)
        self.advance(hold, START)
        template = self.transition(len(opening) - stop, None if anchor is None else anchor - stop)
        tail = len(opening) - stop - template[1]
        return low, press, hold, state, template, tail

    def positions(self, setup, pads, rows):
        low, _, hold, state, template, tail = setup
        for row in rows:
            trial = self.attempt(state, row - low, hold, template, tail, pads)
            trial["press"] = row
            if "idle" in trial:
                trial["start_frame"] = row + hold + trial["idle"]
                trial["anchor"] = trial["start_frame"] - tail
            yield trial

    def run(self, opening, pads, anchor):
        setup = self.prepare(opening, anchor)
        low, press, hold, _, template, tail = setup
        stop = press + hold
        attempts = list(self.positions(setup, pads, range(low, press + self.radius + 1)))
        ranked = [a for a in attempts if "loss" in a]
        if not any(a["press"] == press for a in ranked):
            raise ValueError("ambiguous original menu transition, choose another --anchor")
        from .menu_cues import choose
        best = choose(ranked, self.cues, press, len(opening))
        ties = [a["press"] for a in ranked if a["loss"] == best["loss"]]
        selected_chain = best["chain"]
        for trial in ranked:
            trial["same_raw"] = trial.pop("chain") == selected_chain
        result = dict(original_press=press, duration=hold, original_start=len(opening),
                      original_anchor=stop + template[1], radius=self.radius,
                      press=best["press"], start_frame=best["start_frame"], anchor=best["anchor"],
                      trials=self.trials, tied_presses=ties, attempts=attempts)
        if self.cues:
            result["cues"] = self.cues
            result["cue_errors"] = best.get("cue_errors", {})
        revised = opening[:low] + [0] * (best["press"] - low) + [START] * hold + [0] * best["idle"]
        return revised, result


def fit(machine, matcher, options, movie, start, candidate, capture):
    """The working copy is private to the invocation. Never rewrite the source movie."""
    pilot = None
    if options.track is not None:
        scoring = copy(options)
        scoring.track = scoring.pixel_limit = None
        matcher = Matcher(capture, matcher.groups, matcher.renderer, scoring)
    menu = Menu(machine, matcher, options)
    if candidate is None:
        candidate, pilot = menu.pilot(start, options)
        options.initial_hold = candidate[0]
    opening = split_candidate(movie, start)
    revised, result = menu.run(opening, candidate, options.anchor)
    if pilot is not None:
        result["pilot"] = pilot
    append_inputs(movie, 0, revised)
    machine.restore(machine.cold)
    if machine.movie_total != len(revised):
        raise ValueError("revised menu has the wrong movie length")
    return result


def nearby(first, press, radius):
    """Nearest neighbors first, without constructing an unbounded list."""
    for delta in range(1, radius + 1):
        if first <= press - delta:
            yield press - delta
        yield press + delta


def keep_failure(menu, trial):
    """Retain a sample of late divergences. Several Start positions may fail together."""
    matcher = menu.matcher
    for index in matcher.groups[trial["step"]]:
        if matcher.measure([index], menu.miss) is not None:
            continue
        images = matcher.menu_misses
        if index not in images:
            images[index] = trial["press"], trial["start_frame"] + trial["step"], menu.miss
            if len(images) > 8:
                del images[min(images)]
        break


def audit(machine, matcher, options, movie, winner, report):
    """Test other Start positions on the final movie's controls and video clock."""
    start = report["start_frame"]
    if start < 3:
        raise ValueError("--audit-menu needs an opening with a Start press")
    opening = gamepads(movie.read_bytes().splitlines()[-start:])
    anchor = report.get("menu_fit", {}).get("anchor", options.anchor)
    menu = Menu(machine, matcher, options)
    menu.radius = options.audit_menu
    if options.review:
        matcher.menu_misses = {}
    low, press, stop = pulse(opening)
    low = max(low, press - menu.radius)
    attempts = []
    status = "complete"
    try:
        setup = menu.prepare(opening, anchor)
        rows = nearby(low, press, menu.radius)
        for trial in menu.positions(setup, winner.pads, rows):
            if "step" in trial:
                step = trial["step"]
                trial["video_frames"] = [i + options.skip for i in matcher.groups[step]]
                if options.review:
                    keep_failure(menu, trial)
            elif "chain" in trial:
                trial.update(status="fits", same_raw=trial.pop("chain") == winner.chain.hex())
            attempts.append(trial)
    except Limit:
        status = "trial_limit"
    checked = sum(t["status"] in ("mismatch", "fits") for t in attempts)
    images = getattr(matcher, "menu_misses", {})
    return dict(status=status, press=press, start_frame=start, duration=stop - press,
                radius=menu.radius, alternatives=press - low + menu.radius, trials=menu.trials,
                tested=checked, unresolved=press - low + menu.radius - checked,
                review_pictures=sorted(options.skip + i for i in images),
                fits=[t["press"] for t in attempts if t["status"] == "fits"],
                steps=len(winner.pads), attempts=attempts,
                scope="Vary only the last Start position and align one visible menu transition. "
                      "Keep the recovered gameplay inputs, relative picture clock and image limits fixed. "
                      "Missing or ambiguous transitions remain untested.")
