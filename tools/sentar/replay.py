"""Recheck the inferred movie from power-on and report which observations it explains."""
from __future__ import annotations

from copy import copy
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile
import zlib

from tools.video.pipe_client import default_ratnes_cmd
from .backtrack import Backtrack
from .capture import digest
from .emulator import Machine, advance, append_inputs, format_input, previous_pad, record_prefix
from .mapping import groups as picture_groups
from .search import Search, Solution, extend, find_start, opposing
from .refine import Sweep
from .review import Gallery, highlights
from .track import Track
from .vision import Matcher, Renderer

ROOT = Path(__file__).resolve().parents[2]


def progress(options, stage, done, total):
    if options.progress and done % options.progress == 0:
        print(f"sentar {stage} {done}/{total} rows", file=sys.stderr, flush=True)


def replay(command, options, movie, capture, matcher, winner, start, gallery, clock=None, cues=None):
    pictures = []
    chain = b""
    position = -1
    loss = 0
    with Machine(command, options.rom, movie, movie.parent) as pipe:
        if pipe.movie_total != start + len(winner.pads):
            raise ValueError("recovered movie has the wrong length")
        if cues and start:
            advance(pipe, start - 1)
            cues.consider(start - 1, matcher.renderer.rgb(pipe.step_movie()[0]))
        else:
            advance(pipe, start)
        for step, target in enumerate(winner.alignment):
            while position < target:
                frame = pipe.step_movie()
                if frame is None:
                    raise ValueError("movie ended during replay")
                video = frame[0]
                chain = extend(chain, video)
                position += 1
                if clock:
                    clock.consider(position + start, video)
                if cues:
                    cues.consider(position + start, matcher.renderer.rgb(video))
                progress(options, "replayed", position + 1, len(winner.pads))
            for index in matcher.groups[step]:
                score, metrics = matcher.inspect(index, video)
                loss = loss + score if options.exhaustive is None else max(loss, score)
                if gallery:
                    gallery.consider(index, video, metrics)
                    if getattr(matcher, "press_samples", None):
                        from .presses import collect
                        collect(matcher, index, video)
                seconds = capture.index[index][0]
                pictures.append(dict(video_frame=index + options.skip, movie_frame=position + start,
                                     seconds=None if seconds < 0 else seconds, **metrics))
        if loss != winner.loss or chain != winner.chain or pipe.save() != winner.state:
            raise ValueError("fresh movie replay disagrees with the search")
    return pictures


def summary(pictures, inputs, lines=None):
    peak = max(pictures, key=lambda p: p["worst_tile_mae"])
    observed = len({p["movie_frame"] for p in pictures})
    brightness = {}
    if "worst_luma_mae" in peak:
        worst = max(pictures, key=lambda p: p["worst_luma_mae"])
        brightness = dict(worst_luma_frame=worst["video_frame"], worst_luma_mae=worst["worst_luma_mae"])
    if lines:
        counts = [len(p["over_limit_lines"]) for p in pictures]
        brightness["line_check"] = dict(limit=lines.limit, allowed=lines.allowed,
                                        affected=sum(n > 0 for n in counts), maximum=max(counts),
                                        violations=sum(n > lines.allowed for n in counts))
    return dict(mean_mae=round(sum(p["mae"] for p in pictures) / len(pictures), 5),
                exact_pictures=sum(p["max_error"] == 0 for p in pictures),
                worst_tile_mae=peak["worst_tile_mae"], worst_video_frame=peak["video_frame"],
                ambiguous_inputs=sum(len(row["possible"]) > 1 for row in inputs),
                missing_pictures=len(inputs) - observed, repeated_pictures=len(pictures) - observed, **brightness)


def count_label(ways):
    # Avoid hitting the interpreter's limit for decimal integer conversion.
    return str(ways) if ways.bit_length() < 12000 else hex(ways)


def input_row(frame, pad, choices, players):
    difference = 0
    for other in choices:
        difference |= pad ^ other
    chosen = format_input(pad, players)
    varied = format_input(difference, players)
    common = "".join(c if d in "./" else "?" for c, d in zip(chosen, varied))
    return dict(frame=frame, pad=chosen, common=common,
                possible=[format_input(p, players) for p in sorted(choices)])


def constraints(winner, start):
    stats = winner.directions
    required = [start + i for i, choices in enumerate(winner.possible) if all(map(opposing, choices))]
    return dict(minimum_outliers=winner.loss, minimum_outliers_without_opposites=stats.budget_without,
                histories_without_opposites=count_label(stats.without),
                min_opposing_frames=stats.minimum, max_opposing_frames=stats.maximum,
                forced_opposing_rows=required)


def recheck(report, command, options, movie, capture, matcher, winner, gallery):
    start = report["start_frame"]
    if "available_pictures" in report:
        report["available_sha256"] = report["capture_sha256"]
        report["capture_sha256"] = capture.prefix_digest(report["picture_count"])
    append_inputs(movie, report["start_offset"]["idle"], winner.pads)
    clock = cues = None
    stop = report.get("through", {}).get("match")
    if stop or options.audit_clock:
        rows = [start + position for group, position in zip(matcher.groups, winner.alignment) for _ in group]
    if stop:
        from .cue_transfer import Locator
        cues = Locator(capture, rows, options, dict(offsets=getattr(options, "registration", None)))
    if options.audit_clock:
        from .clock_audit import Audit
        clock = Audit(matcher, rows, options.audit_clock)
    pictures = replay(command, options, movie, capture, matcher, winner, start, gallery, clock, cues)
    if clock:
        report["clock_audit"] = clock.report(options.skip)
    if cues:
        report["location"] = cues.aligned(stop)
        if gallery and report["location"]["aligned"] and report["location"]["confirmed"] == [1, 1]:
            report["cue_patches"] = cues.preview()
    if gallery and getattr(matcher, "press_samples", None):
        report["press_patches"] = [sample for group in matcher.press_samples.values() for sample in group]
    return pictures


def finish(report, command, options, movie, capture, matcher, winner, gallery):
    pictures = recheck(report, command, options, movie, capture, matcher, winner, gallery)
    start = report["start_frame"]
    inputs = [input_row(start + i, pad, winner.possible[i], options.players)
              for i, pad in enumerate(winner.pads)]
    for row, previous in zip(inputs, getattr(options, "seed", ())):
        row["previous_pad"] = format_input(previous, options.players)
    if winner.flips is not None:
        for row, flips in zip(inputs, winner.flips):
            row["flips"] = flips
    if winner.raw_possible is not None:
        for row, choices in zip(inputs, winner.raw_possible):
            row["raw_possible"] = [format_input(pad, options.players) for pad in sorted(choices)]
    if winner.directions is not None:
        report["constraints"] = constraints(winner, start)
    if options.mapping and options.mapping.get("source_chain") and "requested_pictures" not in report:
        report["mapping"]["same_raw"] = winner.chain.hex() == options.mapping["source_chain"]
    report.update(status="partial" if "requested_pictures" in report else "replayed", movie_sha256=digest(movie),
                  replay_chain_sha256=winner.chain.hex(), slips=winner.slips,
                  history_scope=winner.scope, loss=winner.loss,
                  histories=count_label(winner.histories),
                  inputs=inputs, pictures=pictures, summary=summary(pictures, inputs, matcher.view.lines))
    return movie.read_text(encoding="utf-8")


def describe(options, command, capture, region, matcher, start, offset):
    binary = shutil.which(command[0])
    mode = "beam" if options.exhaustive is None else "exhaustive"
    if options.backtrack is not None:
        mode = "backtrack"
    if options.track is not None:
        mode = "track"
    if options.display:
        mode = "display"
    if options.candidate:
        mode = "candidate"
    return dict(tool="sentar", version=1, region=region, rom_sha256=digest(options.rom),
                ratnes_sha256=digest(binary) if binary else None,
                prefix_sha256=digest(options.prefix) if options.prefix else None,
                candidate_sha256=digest(options.candidate) if options.candidate else None,
                video_sha256=options.video_sha256, capture_sha256=capture.signature.hexdigest(),
                picture_count=len(capture.index),
                compared_pixels=matcher.view.pixels, known_frames=start, start_offset=offset,
                start_frame=start + offset["idle"],
                mode=mode,
                players=options.players, pads=[format_input(pad, options.players) for pad in options.pads],
                settings={k: getattr(options, k) for k in
                          ("skip", "frames", "fps", "raw", "crop", "auto_crop", "corners", "overscan", "ignore",
                           "shift", "find_start", "lead", "beam", "metric", "lookahead", "jitter", "exhaustive",
                           "max_states", "outliers", "fold_final", "audit", "audit_edges", "refine", "backtrack",
                           "preset", "scale_filter", "audit_opposites", "audit_menu", "pixel_limit", "bad_lines",
                           "track", "rewind", "lookback", "rescue", "rescue_window", "rescue_ahead", "resume", "keep_prefix",
                           "max_trials")})


def unpack_rom(source, target):
    """Select one cartridge. Never use an archive member as a filesystem path."""
    try:
        with zipfile.ZipFile(source) as archive:
            roms = [entry for entry in archive.infolist()
                    if entry.filename.lower().endswith(".nes")
                    and not Path(entry.filename).name.startswith("._")]
            if len(roms) != 1:
                raise ValueError(f"expected exactly one .nes image in the ZIP, found {len(roms)}")
            with archive.open(roms[0]) as src, target.open("xb") as dest:
                shutil.copyfileobj(src, dest)
    except (zipfile.BadZipFile, RuntimeError, zlib.error) as exc:
        raise ValueError(f"cannot read cartridge ZIP: {exc}") from exc


def solve(capture, options):
    # Form the Cartesian product here, so the builder command line stays small.
    options = copy(options)
    options.players = 1 if options.pads2 == [0] else 2
    options.pads = [a | (b << 8) for a in options.pads for b in options.pads2]
    if Path(options.rom).suffix.lower() != ".zip":
        return solve_rom(capture, options)
    with tempfile.TemporaryDirectory(dir="/tmp" if options.builder else None) as folder:
        target = Path(folder, "cartridge.nes")
        unpack_rom(options.rom, target)
        archive = options.rom
        options.rom = str(target)
        report, text, gallery = solve_rom(capture, options)
        report["rom_archive_sha256"] = digest(archive)
        return report, text, gallery


def candidate_alphabet(pads, options):
    if options.audit or options.refine or options.trim_holds:
        if not set(pads).issubset(options.pads):
            raise ValueError("include all candidate inputs in --pads and --pads2 to audit, refine or trim")
    else:
        options.pads = sorted(set(pads))
        options.players = 2 if any(pad >> 8 for pad in pads) else 1


def check_candidate(pipe, matcher, pads, options):
    """Score the supplied rows once, with exactly the same replay checks as a search."""
    if len(pads) != len(matcher.groups):
        raise ValueError("candidate length disagrees with the picture timestamps")
    chain = b""
    loss = 0
    for i, pad in enumerate(pads):
        video = pipe.play(pad)
        score = matcher.compare(i, video)
        if score is None:
            raise ValueError(f"candidate violates the image limit at comparison step {i}")
        loss += score
        chain = extend(chain, video)
        progress(options, "checked", i + 1, len(pads))
    return Solution(pads, list(range(len(pads))), [{pad} for pad in pads],
                    1, pipe.save(), chain, loss, 0, "candidate", None)


def rejection(search, start, options):
    """Keep one failed prediction separate from the verified prefix and its scores."""
    if not search.miss:
        return
    pad, video = search.miss
    matcher = search.matcher
    step = search.stats["stopped_at_step"]
    for index in matcher.groups[step]:
        if matcher.measure([index], video) is not None:
            continue
        prediction = matcher.renderer.rgb(video)
        observation = matcher.observe(index)
        stats = matcher.view.metrics(prediction, observation.rgb, (0, 0))
        if matcher.view.lines:
            from .vision import absolute
            delta = absolute(matcher.view.project(prediction), observation.center)
            stats["over_limit_lines"] = matcher.view.lines.rows(delta)
        search.stats["rejected"] = dict(movie_frame=start + step, video_frame=options.skip + index,
                                        pad=format_input(pad, options.players), **stats)
        if options.review:
            matcher.rejected = index, video
        break


def infer(pipe, matcher, options, report, choices):
    from .lift import observer
    engine = {"track": Track, "backtrack": Backtrack}.get(report["mode"], Search)
    search = engine(pipe, matcher, options)
    if choices:
        search.schedule = choices
    with observer(pipe, options) as probe:
        if probe:
            search.probe = probe
        frontier = search.run()
        if probe:
            probe.account(search.stats["trials"])
            search.stats["lift"] = probe.stats
    report["search"] = search.stats
    if getattr(options, "through", None):
        event = search.stats.pop("finish", None)
        if event:
            event["movie_frame"] = report["start_frame"] + len(search.pads) - 1
        report["through"] = dict(options.through, match=event)
    if search.failure:
        if options.track is not None:
            rejection(search, report["start_frame"], options)
        search.stats["movie_frame"] = report["start_frame"] + search.stats["stopped_at_step"]
        search.stats["reason"] = search.failure
        report["status"] = search.failure
    if not frontier:
        return None
    winner = Solution.extract(frontier, search.exhaustive)
    if options.backtrack is not None or options.track is not None:
        winner.scope = "first_match"
    if search.failure or report.get("through", {}).get("match"):
        matcher.groups = matcher.groups[:len(winner.pads)]
        checked = sum(len(group) for group in matcher.groups)
        if not checked:
            return None
        key = "requested_pictures" if search.failure else "available_pictures"
        report[key] = report["picture_count"]
        report["picture_count"] = checked
    if "clock_edits" in search.stats:
        # A cut-off during the forecast may leave a pending edit past
        # the last verified picture. Only describe the returned movie.
        edits = [e for e in search.stats["clock_edits"] if e["video_frame"] < options.skip + report["picture_count"]]
        for edit in edits:
            edit["movie_frame"] = report["start_frame"] + edit.pop("step")
        search.stats["clock_edits"] = edits
        winner.slips = sum(abs(event["shift"]) for event in edits)
    return winner


def audit_inputs(pipe, initial, matcher, winner, options, report):
    start = report["start_frame"]
    alternative = shorter = None
    if options.trim_holds:
        from .holds import Holds
        report["holds"] = Holds(pipe, winner, options).run(initial, winner, start)
        if options.resume:
            report["search"]["revised"] = sum(a != b for a, b in zip(options.seed, winner.pads))
    if options.refine or options.audit:
        report["refinement"] = Sweep(pipe, initial, matcher, winner, options).run(start)
    if options.audit_edges:
        from .events import EdgeAudit
        report["edge_audit"] = EdgeAudit(pipe, initial, winner, matcher, options).run(options, start)
    if options.audit_presses:
        from .presses import PressAudit
        report["press_audit"] = PressAudit(pipe, initial, winner, matcher, options).run(start)
        if options.save_fewer:
            from .fewer import test
            shorter = test(pipe, initial, winner, matcher, report["press_audit"])
    if options.audit_opposites:
        from .opposition import Removal
        report["direction_audit"], alternative = Removal(pipe, initial, winner, matcher, options).run(start)
    return alternative, shorter


def verify_alternative(command, options, other, capture, matcher, alternative, report, text):
    from .opposition import companion
    audit = report["direction_audit"]
    other.write_bytes(companion(text, audit).encode())
    pictures = replay(command, options, other, capture, matcher, alternative, report["start_frame"], None)
    if pictures != report["pictures"]:
        raise ValueError("direction audit changed the observed replay")
    audit["movie_sha256"] = digest(other)


def prepare_movie(command, options, movie, capture):
    start, candidate = record_prefix(command, options, movie, capture)
    if options.track is not None:
        options.previous_pad = previous_pad(movie)
        if options.resume:
            if not set(candidate).issubset(options.pads):
                raise ValueError("include all resumed inputs in --pads and --pads2")
            options.seed, candidate = candidate, None
    if candidate is not None:
        candidate_alphabet(candidate, options)
    return start, candidate


def attach_opening(report, options, menu):
    if menu is not None:
        report["menu_fit"] = menu
    if options.extend:
        report["continuation"] = options.extend
    if getattr(options, "registration", None):
        report["registration"] = options.registration
    if options.mapping:
        if report["rom_sha256"] != options.mapping["rom_sha256"]:
            raise ValueError("--map was made with a different ROM")
        report["mapping"] = dict(options.mapping)


def attach_display(report, choices, sources, display):
    report["display"] = display
    report["history_scope"] = "display"
    for row, source, allowed in zip(report["inputs"], sources, choices):
        row["source"] = source
        if source != "display":
            row["tried"] = [format_input(p, 1) for p in allowed]


def check_opening(pipe, start, options):
    if pipe.movie_total != start:
        raise ValueError("ratnes did not record the requested prefix")
    if options.extend:
        from .continuation import check_replay
        check_replay(options, pipe.region, start)


def solve_rom(capture, options):
    command = [options.ratnes] if options.ratnes else default_ratnes_cmd(str(ROOT))
    with tempfile.TemporaryDirectory(prefix="sentar-") as folder:
        movie = Path(folder, "candidate.rnm")
        start, candidate = prepare_movie(command, options, movie, capture)
        with Machine(command, options.rom, movie, folder) as pipe:
            check_opening(pipe, start, options)
            choices = menu = None
            if options.display:
                from .display import schedule
                groups, choices, sources, display = schedule(capture, pipe.region, options)
                options.pads = sorted({pad for row in choices for pad in row})
            else:
                groups = picture_groups(capture, pipe.region, options)
            matching = capture
            if getattr(options, "registration", None):
                from .calibrate import Registered
                matching = Registered(capture, options.registration)
            matcher = Matcher(matching, groups, Renderer(pipe.lut), options)
            if options.fit_menu:
                from .menu import fit
                menu = fit(pipe, matcher, options, movie, start, candidate, matching)
                start = menu["start_frame"]
            advance(pipe, start)
            offset = dict(idle=0, window=0, ties=1)
            if options.find_start:
                offset = find_start(pipe, matcher, options.find_start)
            initial = pipe.save()
            report = describe(options, command, capture, pipe.region, matcher, start, offset)
            attach_opening(report, options, menu)
            if candidate is None:
                winner = infer(pipe, matcher, options, report, choices)
                if winner is None:
                    return report, None, None
            else:
                winner = check_candidate(pipe, matcher, candidate, options)
                report["search"] = dict(trials=0, candidate_steps=len(candidate))
            alternative, shorter = audit_inputs(pipe, initial, matcher, winner, options, report)
            if options.audit_menu:
                from .menu import audit
                report["menu_audit"] = audit(pipe, matcher, options, movie, winner, report)
        gallery = None
        if options.review:
            marks = highlights(report, options, winner, matcher.groups)
            gallery = Gallery(report["picture_count"], marks)
        text = finish(report, command, options, movie, capture, matcher, winner, gallery)
        if alternative is not None:
            verify_alternative(command, options, Path(folder, "reduced.rnm"), capture,
                               matcher, alternative, report, text)
        if shorter is not None:
            from .fewer import verify
            verify(command, options, Path(folder, "fewer.rnm"), capture, matcher, shorter, report, text)
        if choices:
            attach_display(report, choices, sources, display)
        if hashlib.sha256(text.encode()).hexdigest() != report["movie_sha256"]:
            raise ValueError("movie changed during verification")
        return report, text, gallery.encode(matcher, matching) if gallery else None
