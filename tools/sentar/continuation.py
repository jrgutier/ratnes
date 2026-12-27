"""Select a replayed seam and reuse the last search's capture settings."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from tools.video.movie_util import format_pad_str, parse_pad_str
from .capture import digest
from .record import pack, validate


def controls(choices):
    """Unpack the reported Cartesian product into one ordered list per port."""
    ports = [{}, {}]
    if not isinstance(choices, list) or not choices:
        raise ValueError("no pad choices in the previous report")
    for choice in choices:
        parts = choice.split("/")
        if len(parts) not in (1, 2):
            raise ValueError("invalid player count in the previous report")
        for port, text in zip(ports, parts):
            pad = parse_pad_str(text)
            if format_pad_str(pad) != text:
                raise ValueError("invalid pad in the previous report")
            port[pad] = None
    first, second = list(ports[0]), list(ports[1]) or [0]
    if len(first) * len(second) != len(choices):
        raise ValueError("incomplete pad lists in the previous report")
    return first, second


def seam(report, length, requested):
    """Anchor at the first sample of an observed row, moving earlier across gaps."""
    pictures = report["pictures"]
    available = length - pictures[0]["movie_frame"]
    count = min(96, available) if requested is None else requested
    if not 1 <= count <= available:
        raise ValueError(f"choose a --resume length between 1 and {available} in this report")
    position = len(pictures) - 1
    while pictures[position]["movie_frame"] > length - count:
        position -= 1
    row = pictures[position]["movie_frame"]
    while position and pictures[position - 1]["movie_frame"] == row:
        position -= 1
    return dict(start=row, overlap=length - row, video_frame=pictures[position]["video_frame"],
                previous_pictures=len(pictures) - position)


def defaults(parser, opts, report, record):
    """Read a fixed list of numbers and geometry. No filenames or commands come from a report."""
    from .verify import parameters
    checked = parameters(parser, opts, record)
    settings = report["settings"]
    values = {k: getattr(checked, k) for k in ("fps", "raw", "crop", "corners", "overscan", "shift",
                                                "metric", "scale_filter", "pixel_limit", "bad_lines", "track")}
    if values["track"] is None:
        raise ValueError("missing track limit in previous report")
    if not opts.ignore:
        values["ignore"] = checked.ignore
    for key in ("rewind", "lookback", "max_trials", "max_states", "jitter", "rescue", "rescue_window",
                "rescue_ahead", "lookahead"):
        if key in settings:
            if type(settings[key]) is not int or not 0 <= settings[key] < 2**32:
                raise ValueError(f"invalid {key} in the previous report")
            values[key] = settings[key]
    values["pads"], values["pads2"] = controls(report["pads"])
    values["keep_prefix"] = True
    return values


def parse(parser, argv, opts):
    if (opts.preset or opts.boot or opts.candidate or opts.start is not None or opts.skip or opts.mapping
            or opts.sync or opts.display or opts.lead or opts.backtrack is not None or opts.exhaustive is not None):
        parser.error("--extend takes its opening, starting position and tracking defaults from a previous report")
    path = Path(opts.extend[-1])
    source = path.read_bytes()
    report = json.loads(source)
    try:
        if not isinstance(report, dict) or report.get("tool") != "sentar" or report.get("mode") != "track":
            raise ValueError("--extend needs a full tracking report")
        record = validate(pack(report))
        values = defaults(parser, opts, report, record)
        source_hash = hashlib.sha256(source).hexdigest()
        if len(opts.extend) > 1:
            from .mapping import compose, select
            opts_map = SimpleNamespace(mapping=opts.extend, video_sha256=record["video_sha256"],
                                       skip=0, frames=None)
            combined, hashes = compose(opts_map)
            if hashes[-1] != source_hash:
                raise ValueError("the last --extend report changed during selection")
            select(combined, opts_map)
            info = seam(combined, record["movie_frames"], opts.resume)
            info["reports"] = hashes
        else:
            info = seam(report, record["movie_frames"], opts.resume)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("malformed --extend report") from exc
    if not opts.prefix:
        values["prefix"] = str(path.with_suffix(".rnm"))
    parser.set_defaults(**values)
    opts = parser.parse_args(argv)
    opts.resume, opts.skip = info["overlap"], info["video_frame"]
    if record["offsets"]:
        opts.registration = record["offsets"]
    info["report_sha256"] = source_hash
    for key in ("video_sha256", "rom_sha256", "movie_sha256", "region"):
        info[key] = record[key]
    opts.extend = info
    return opts


def check_source(options):
    prior = options.extend
    if prior["video_sha256"] != options.video_sha256:
        raise ValueError("--extend needs the exact video used in the earlier extraction")
    if not options.builder or options.send_prefix:
        if prior["movie_sha256"] != digest(options.prefix):
            raise ValueError("different prefix movie from the --extend report")


def check_replay(options, region, start):
    info = options.extend
    if info["movie_sha256"] != digest(options.prefix) or info["start"] != start:
        raise ValueError("movie or seam does not agree with --extend")
    if info["region"] != region or info["rom_sha256"] != digest(options.rom):
        raise ValueError("different ROM or region from the --extend report")
