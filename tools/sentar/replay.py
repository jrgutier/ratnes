"""Recheck the inferred movie from power-on and report which observations it explains."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import tempfile

from tools.video.movie_util import PAD_ORDER, format_pad_str
from tools.video.pipe_client import default_ratnes_cmd
from .capture import digest
from .emulator import Machine, advance, append_inputs, record_prefix
from .search import Search, Solution, extend, find_start, opposing
from .refine import Sweep
from .review import Gallery
from .vision import Matcher, Renderer

ROOT = Path(__file__).resolve().parents[2]


def replay(command, options, movie, capture, matcher, winner, start, gallery):
    pictures = []
    chain = b""
    position = -1
    loss = 0
    with Machine(command, options.rom, movie, movie.parent) as pipe:
        if pipe.movie_total != start + len(winner.pads):
            raise ValueError("recovered movie has the wrong length")
        advance(pipe, start)
        for step, target in enumerate(winner.alignment):
            while position < target:
                frame = pipe.step_movie()
                if frame is None:
                    raise ValueError("movie ended during replay")
                video = frame[0]
                chain = extend(chain, video)
                position += 1
            for index in matcher.groups[step]:
                score, metrics = matcher.inspect(index, video)
                loss = loss + score if options.exhaustive is None else max(loss, score)
                if gallery:
                    gallery.consider(index, video, metrics)
                seconds = capture.index[index][0]
                pictures.append(dict(video_frame=index + options.skip, movie_frame=position + start,
                                     seconds=None if seconds < 0 else seconds, **metrics))
        if loss != winner.loss or chain != winner.chain or pipe.save() != winner.state:
            raise ValueError("fresh movie replay disagrees with the search")
    return pictures


def summary(pictures, inputs):
    peak = max(pictures, key=lambda p: p["worst_tile_mae"])
    observed = len({p["movie_frame"] for p in pictures})
    return dict(mean_mae=round(sum(p["mae"] for p in pictures) / len(pictures), 5),
                exact_pictures=sum(p["max_error"] == 0 for p in pictures),
                worst_tile_mae=peak["worst_tile_mae"], worst_video_frame=peak["video_frame"],
                ambiguous_inputs=sum(len(row["possible"]) > 1 for row in inputs),
                missing_pictures=len(inputs) - observed, repeated_pictures=len(pictures) - observed)


def count_label(ways):
    # Avoid hitting the interpreter's limit for decimal integer conversion.
    return str(ways) if ways.bit_length() < 12000 else hex(ways)


def input_row(frame, pad, choices):
    common = list(format_pad_str(pad))
    for bit in range(len(PAD_ORDER)):
        if any((pad ^ other) & (128 >> bit) for other in choices):
            common[bit] = "?"
    return dict(frame=frame, pad=format_pad_str(pad), common="".join(common),
                possible=[format_pad_str(p) for p in sorted(choices)])


def constraints(winner, start):
    stats = winner.directions
    required = [start + i for i, choices in enumerate(winner.possible) if all(map(opposing, choices))]
    return dict(minimum_outliers=winner.loss, minimum_outliers_without_opposites=stats.budget_without,
                histories_without_opposites=count_label(stats.without),
                min_opposing_frames=stats.minimum, max_opposing_frames=stats.maximum,
                forced_opposing_rows=required)


def finish(report, command, options, movie, capture, matcher, winner, gallery):
    start = report["start_frame"]
    append_inputs(movie, report["start_offset"]["idle"], winner.pads)
    pictures = replay(command, options, movie, capture, matcher, winner, start, gallery)
    inputs = [input_row(start + i, pad, winner.possible[i]) for i, pad in enumerate(winner.pads)]
    if winner.raw_possible is not None:
        for row, choices in zip(inputs, winner.raw_possible):
            row["raw_possible"] = [format_pad_str(pad) for pad in sorted(choices)]
    if winner.directions is not None:
        report["constraints"] = constraints(winner, start)
    report.update(status="replayed", movie_sha256=digest(movie),
                  replay_chain_sha256=winner.chain.hex(), slips=winner.slips,
                  history_scope=winner.scope, loss=winner.loss,
                  histories=count_label(winner.histories),
                  inputs=inputs, pictures=pictures, summary=summary(pictures, inputs))
    return movie.read_text(encoding="utf-8")


def describe(options, command, capture, region, matcher, start, offset):
    binary = shutil.which(command[0])
    return dict(tool="sentar", version=1, region=region, rom_sha256=digest(options.rom),
                ratnes_sha256=digest(binary) if binary else None,
                prefix_sha256=digest(options.prefix) if options.prefix else None,
                video_sha256=options.video_sha256, picture_count=len(capture.index),
                compared_pixels=matcher.view.pixels, known_frames=start, start_offset=offset,
                start_frame=start + offset["idle"],
                mode="beam" if options.exhaustive is None else "exhaustive",
                pads=[format_pad_str(pad) for pad in options.pads],
                settings={k: getattr(options, k) for k in
                          ("skip", "frames", "fps", "raw", "crop", "auto_crop", "corners", "overscan", "ignore",
                           "shift", "find_start", "beam", "lookahead", "jitter", "exhaustive",
                           "max_states", "outliers", "audit", "refine")})


def solve(capture, options):
    command = [options.ratnes] if options.ratnes else default_ratnes_cmd(str(ROOT))
    with tempfile.TemporaryDirectory(prefix="sentar-") as folder:
        movie = Path(folder, "candidate.rnm")
        start = record_prefix(command, options, movie)
        with Machine(command, options.rom, movie, folder) as pipe:
            if pipe.movie_total != start:
                raise ValueError("ratnes did not record the requested prefix")
            advance(pipe, start)
            groups = capture.timeline(pipe.region)
            matcher = Matcher(capture, groups, Renderer(pipe.lut), options)
            offset = dict(idle=0, window=0, ties=1)
            if options.find_start:
                offset = find_start(pipe, matcher, options.find_start)
            report = describe(options, command, capture, pipe.region, matcher, start, offset)
            search = Search(pipe, matcher, options)
            initial = pipe.save()
            frontier = search.run()
            if frontier:
                winner = Solution.extract(frontier, search.exhaustive)
                if options.refine or options.audit:
                    sweep = Sweep(pipe, initial, matcher, winner, options)
                    report["refinement"] = sweep.run(report["start_frame"])
        report["search"] = search.stats
        if not frontier:
            search.stats["movie_frame"] = report["start_frame"] + search.stats["stopped_at_step"]
            report["status"] = search.failure
            return report, None, None
        gallery = Gallery(len(capture.index)) if options.review else None
        text = finish(report, command, options, movie, capture, matcher, winner, gallery)
        if hashlib.sha256(text.encode()).hexdigest() != report["movie_sha256"]:
            raise ValueError("movie changed during verification")
        return report, text, gallery.encode(matcher, capture) if gallery else None
