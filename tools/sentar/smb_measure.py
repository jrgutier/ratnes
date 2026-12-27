"""Compare fresh room replays with the recording and issue sentar verify records."""
from __future__ import annotations

from copy import copy
from statistics import mean

from . import calibrate, record, smb_hud
from .capture import Capture
from .evidence import motion
from .smb_search import positions, retime
from .verify import RGB
from .vision import Matcher


def registration(geometry):
    sx, tx, sy, ty = geometry
    params = (tx + .5 * (sx - 1), ty + .5 * (sy - 1), tx + 255.5 * (sx - 1), ty + 239.5 * (sy - 1))
    return [max(-24, min(24, round(x, 5))) for x in params]


def settings(options, offsets):
    opts = copy(options)
    opts.lookahead, opts.metric, opts.track = 1, "rgb", None
    opts.bad_lines, opts.pixel_limit = 0, None
    opts.ignore = list(calibrate.excluded(offsets, opts))
    return opts


def elapsed(source, first, i, fps):
    if fps is None:
        # FFprobe's absolute best_effort_timestamp_time has microsecond precision.
        return round(source.time(i), 6) - round(source.time(first), 6)
    return (i - first) / fps if fps else -1.


def compare(source, other, trace, options, job, check, digits):
    """Compare *all* consecutive pictures, including those missing a sprite."""
    offsets = registration(job["geometry"])
    opts = settings(options, offsets)
    aligned = calibrate.Registered(source, offsets)
    matcher = Matcher(aligned, [], RGB, opts)
    measured, rows, previous = [], [], None
    signature = Capture(None)
    offset = check["offset"]
    ram = trace.ram[offset:offset + check["predicted_rows"]]
    proposal = retime(job, check["trial"]["extra_steps"])
    for i, k, error, scroll in positions(ram, proposal, check["trial"]["phase"]):
        # RAM after row k describes sprites in the picture output one frame later.
        video = other.picture(offset + k + 1)
        frame = check["start"] + k + 2
        image = source.picture(i)
        if not rows:
            first = i
        seconds = elapsed(source, first, i, opts.fps)
        signature.identify(seconds, image)
        _, metrics = matcher.inspect(i, video)
        measured.append(dict(video_frame=opts.skip + i, movie_frame=frame,
                             seconds=seconds if seconds >= 0 else None, **metrics))
        actual = matcher.view.extract(video)
        seen = matcher.view.extract(aligned.remap(image), *metrics["shift"])
        movement = motion(previous, actual, seen)["motion_score"] if previous else None
        previous = actual, seen
        rows.append(dict(video_frame=opts.skip + i, video_time=source.time(i), movie_frame=frame,
                         sprite_px=error, scroll_px=scroll, mae=metrics["mae"], motion=movement,
                         observed=smb_hud.read(image, digits), replayed=smb_hud.read(video, digits)))
    if not rows:
        raise ValueError("no room pictures to verify")
    compact = dict(tool="sentar", format="check-v1", video_sha256=opts.video_sha256, region="ntsc",
                   movie_sha256=check["movie_sha256"], replay_chain_sha256=check["replay_chain_sha256"],
                   start_frame=check["start"] + 1, movie_frames=check["frames"], marks=[], offsets=offsets,
                   picture_count=len(rows), settings={k: getattr(opts, k) for k in record.SETTINGS},
                   changes=record.schedule(measured), capture_sha256=signature.signature.hexdigest(),
                   measurements_sha256=record.fingerprint(measured))
    return rows, compact


def summarize(check, rows, scene, geometry):
    visible = [max(r["sprite_px"], r["scroll_px"]) for r in rows if r["sprite_px"] is not None]
    movement = [r["motion"] for r in rows if r["motion"] is not None]
    matched = check["predicted_rows"] == check["ram_matches"]
    status = "reproduced" if matched else "ram_mismatch"
    return dict(check, scene=scene, geometry=geometry, pictures=rows, status=status,
                video_start=rows[0]["video_frame"], video_end=rows[-1]["video_frame"],
                visible=len(visible), within_four=sum(e <= 4 for e in visible),
                mean_px=round(mean(visible), 4) if visible else None,
                mean_mae=round(mean(r["mae"] for r in rows), 4),
                mean_motion=round(mean(movement), 4) if movement else None,
                hud=smb_hud.disagreements(rows))


def transition(other, check, rows, scene):
    """Compare nearest blackout timing after the pipe. An edit may omit a fade."""
    from .smb_rooms import black
    first = check["offset"] + check["predicted_rows"]
    stop = first + check["tail"]
    dark = next((i for i in range(first, stop) if black(other.picture(i))), None)
    expected = dark - first if dark is not None else None
    observed = scene["stop"] - max(row[0] for row in rows.values()) if scene["blackout_seen"] else None
    difference = None
    if expected is not None and observed is not None:
        difference = scene["stride"] * observed - expected
    return dict(steps_to_black=expected, pictures_to_black=observed, difference_steps=difference)
