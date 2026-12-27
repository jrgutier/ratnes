"""Register the end of a known opening to a transition in an untrimmed recording."""
from __future__ import annotations

from bisect import bisect_left
from contextlib import contextmanager
from copy import copy
from functools import lru_cache
from math import floor
from pathlib import Path
import sys
import tempfile

from .align import sample_grid
from .capture import Capture, decode, timestamps
from .emulator import append_inputs
from .reference import playback
from .vision import View, _HIGH, _LOW, loss, packed


@contextmanager
def opening(options):
    """A short scripted opening is itself a movie. Keep it separate from inferred rows."""
    if not options.boot:
        yield
        return
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "opening.rnm")
        path.write_text("rnm 1\nregion ntsc\npower-on.ram fill:00\npower-on.alignment 0\n"
                        "port0 gamepad\nport1 gamepad\nport2 none\n", encoding="ascii")
        append_inputs(path, 0, (pad for pad, length in options.boot for _ in range(length)))
        options.prefix = str(path)
        options.send_prefix = options.builder
        yield


def features(capture, view):
    mask = bytes(sample_grid(view.mask, 1))
    if not any(mask):
        raise ValueError("synchronization requires some visible grid points")
    visible = int.from_bytes(mask * 3, "little") * 255

    @lru_cache(maxsize=128)
    def read(i):
        rgb = capture.picture(i)
        grid = b"".join(sample_grid(rgb[c:], 3) for c in range(3))
        return packed(grid, _LOW) & visible

    return read, len(mask) * 3, sum(mask) * 3


def strongest_anchor(reference, distance, count, requested):
    if count < 2 or (requested is not None and not 1 <= requested < count):
        raise ValueError("the synchronization anchor must lie inside the opening after frame 0")
    # Look for a distinctive transition near the *end* of the opening. Earlier
    # timings in a menu can vary independently of when gameplay begins.
    rows = [requested] if requested is not None else range(max(1, count - 90), count)
    strength, row = max((distance(reference(j - 1), reference(j)), j) for j in rows)
    if strength <= 0:
        raise ValueError("no visible change in the opening, choose another --anchor or --prefix")
    return row, strength


def template(reference, view, requested):
    ref, size, channels = features(reference, view)
    bias = int.from_bytes(b"\x80" * size, "little")

    def measure(a, b):
        return loss(bias + a, b, size)

    row, strength = strongest_anchor(ref, measure, len(reference.index), requested)
    return ref, measure, channels, row, strength


def rank_transitions(video, ref, steps, row, count, measure, strength, channels):
    """Prefer observations on the correct side of a change, even under a palette shift."""
    before, after = ref(row - 1), ref(row)

    def preference(i):
        return measure(video(i), before) - measure(video(i), after)

    scores = []
    prior = preference(0)
    for index in range(1, len(steps)):
        current = preference(index)
        contrast = (current - prior) / (2 * strength)
        prior = current
        if contrast >= 0.30:
            scores.append((index, contrast))
    choices = []
    for i, contrast in scores:
        # Quantize relative to the physical transition. Rounding two absolute
        # times first can move a gap by one frame when the intro is trimmed.
        start = bisect_left(steps, steps[i] + (count - row) - 0.5, i)
        while start < len(steps) and floor(steps[start] - steps[i] + 0.5) < count - row:
            start += 1
        if start == len(steps):
            continue
        # Include a few earlier samples to separate e.g. a title, an attract
        # sequence and the real level start with the same fade from black.
        errors = []
        lower = bisect_left(steps, steps[i] - 90, 0, i)
        context = list(range(lower, i - 12, 4))
        context.extend(range(max(0, i - 12), min(start, i + 13)))
        for k in context:
            target = row + floor(steps[k] - steps[i] + 0.5)
            if 0 <= target < count:
                errors.append(measure(video(k), ref(target)))
        residual = sum(errors) * 2 / (len(errors) * channels)
        elapsed = steps[start] - steps[i]
        nearest = floor(elapsed + 0.5)
        choices.append(dict(anchor_video_frame=i, video_frame=start,
                            lead=nearest - (count - row), phase=elapsed - nearest,
                            transition=round(contrast, 6), context_error=round(residual, 6),
                            score=round(contrast - residual / 112, 6)))
    return sorted(choices, key=lambda r: (-r["score"], r["video_frame"]))


def locate(capture, reference, region, view, requested=None, pattern=None):
    video, _, _ = features(capture, view)
    ref, measure, channels, row, strength = pattern or template(reference, view, requested)
    count = len(reference.index)
    steps = capture.timing(region)
    if any(b < a for a, b in zip(steps, steps[1:])):
        raise ValueError("backwards timestamps, specify --fps")
    choices = rank_transitions(video, ref, steps, row, count, measure, strength, channels)
    status = "no_match"
    if choices and choices[0]["context_error"] <= 48:
        status = "aligned"
        if len(choices) > 1 and choices[0]["score"] - choices[1]["score"] <= 0.02:
            status = "ambiguous"
    return dict(status=status, anchor_movie_frame=row, known_frames=count,
                candidates=len(choices), alternatives=choices[:8])


def calibrate(result, capture, reference, view, options):
    """Fit the last aligned picture of the opening, before any unknown controller rows."""
    from .calibrate import estimate, excluded
    choice = result["alternatives"][0]
    steps = capture.timing(result["region"])
    i = choice["video_frame"] - 1
    j = result["anchor_movie_frame"] + floor(steps[i] - steps[choice["anchor_video_frame"]] + 0.5)
    fit = estimate(reference.picture(j), capture.picture(i), view, options.calibrate)
    fit.update(video_frame=options.skip + i, movie_frame=j, ignore=list(excluded(fit["offsets"], options)))
    result["calibration"] = fit


def stamp(result, capture, source, options, info):
    pts = None
    if source.fps is None and not source.raw:
        pts = [capture.time(i) for i in range(len(capture.index))]
    elif not source.raw:
        try:
            pts = timestamps(str(Path(options.video).resolve()), options.skip,
                             len(capture.index), relative=False)
        except ValueError:
            pass  # A supplied frame rate still locates the opening without PTS.
    for cut in result.get("menu_cues", []):
        if cut["status"] == "matched":
            i = cut["video_frame"] - options.skip
            if pts is not None and i < len(pts):
                cut["seconds"] = pts[i]
                cut["transition_window_seconds"] = [pts[i - 1], pts[i]]
            elif options.fps:
                cut["seconds"] = cut["video_frame"] / options.fps
    for choice in result["alternatives"]:
        prev = choice["anchor_video_frame"] - 1
        for key in ("", "anchor_"):
            i = choice[key + "video_frame"]
            choice[key + "video_frame"] += options.skip
            if pts is not None and i < len(pts):
                choice[key + "seconds"] = pts[i]
            elif options.fps:
                choice[key + "seconds"] = (options.skip + i) / options.fps
            else:
                choice[key + "seconds"] = None
        if pts is not None and choice["anchor_seconds"] is not None:
            choice["transition_window_seconds"] = [pts[prev], choice["anchor_seconds"]]
        choice["movie_frame"] = info["frames"] + choice["lead"]


def synchronize(options):
    """Render the opening only. The recording stays local, even with --builder."""
    source = copy(options)
    source.frames = options.sync
    source.up_to = True
    source.limit = options.start
    source.candidate = options.prefix or options.candidate
    source.send_candidate = options.send_prefix or options.send_candidate
    source.send_prefix = False
    with tempfile.TemporaryFile() as file:
        capture = Capture(file)
        screen = None
        with playback(source) as (info, ref):
            view = View(source)
            pattern = template(ref, view, options.anchor)
            if source.crop == "sync":
                from .viewport import discover
                _, _, _, row, _ = pattern
                screen = discover(source, ref, row, view)
                source.crop = screen["crop"]
            decode(capture, source)
            options.crop = source.crop
            result = locate(capture, ref, info["region"], view, pattern=pattern)
            if screen:
                result["screen"] = screen
            result["region"] = info["region"]
            if result["status"] == "aligned" and options.calibrate:
                calibrate(result, capture, ref, view, options)
            if result["status"] == "aligned" and getattr(options, "menu_cues", False):
                from .menu_cues import find
                anchor = result["alternatives"][0]["anchor_video_frame"]
                result["menu_cues"] = find(info["pads"], options.fit_menu, anchor, pattern,
                                           features(capture, view)[0], capture.timing(info["region"]), options.skip)
        result.update(tool="sentar", version=1, mode="sync", skip=options.skip,
                      searched=len(capture.index), region=info["region"], fps=source.fps,
                      video_sha256=options.video_sha256, prefix_sha256=info["tas_sha256"],
                      rom_sha256=info["rom_sha256"], ratnes_sha256=info["ratnes_sha256"],
                      capture_sha256=capture.signature.hexdigest(), crop=source.crop,
                      corners=source.corners, overscan=source.overscan, ignore=source.ignore.copy(),
                      scale_filter=source.scale_filter)
        stamp(result, capture, source, options, info)
        return result


def describe_sync(result):
    if result["status"] != "aligned":
        return f"Synchronization {result['status']}. Narrow the range with --skip or select --anchor."
    choice = result["alternatives"][0]
    stamp = "" if choice["seconds"] is None else f" ({choice['seconds']:.6f} s)"
    report = (f"Opening transition at video {choice['anchor_video_frame']} ↔ movie {result['anchor_movie_frame']}. "
              f"Start at video {choice['video_frame']}{stamp} ↔ movie {choice['movie_frame']}.")
    if "screen" in result:
        report += " Detected crop " + ",".join(map(str, result["crop"])) + "."
    if "calibration" in result:
        report += f" Fitted edge offsets {result['calibration']['offsets']}."
    return report


def align_start(options):
    if not options.sync:
        return None
    result = synchronize(options)
    if result["status"] != "aligned":
        raise ValueError(describe_sync(result))
    print(describe_sync(result), file=sys.stderr)
    selected = result["alternatives"][0]
    options.skip = selected["video_frame"]
    options.lead = selected["lead"]
    options.phase = selected["phase"]
    if "menu_cues" in result:
        options.observed_menu_cuts = result["menu_cues"]
    if "calibration" in result:
        options.registration = result["calibration"]["offsets"]
        options.ignore.extend(result["calibration"]["ignore"])
    return result
