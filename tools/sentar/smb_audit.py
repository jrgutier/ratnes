"""Compare the *recording* with the verified SMB replay, picture by picture."""
from __future__ import annotations

import csv
import gzip
import json
from math import floor, log1p
from pathlib import Path
from statistics import median
import subprocess
import tempfile

from tools.video.presets import region_fps
from .smb_align import align
from .smb_beam import sprite
from .smb_guide import number
from .smb_trace import decode


# Screen coordinates and colours of this cartridge's status bar.
FIELDS = {"w": (152, 168), "c": (104, 112), "s": range(24, 72, 8), "t": (208, 216, 224)}
WHITE = bytes(int(i in (32, 48)) for i in range(256))


def counters(pixels, tiles):
    """Read exact digit patterns after display. RAM changes can precede display."""
    top = pixels[24*256:32*256].translate(WHITE)
    result = {}
    for key, positions in FIELDS.items():
        value = 0
        for x in positions:
            tile = b"".join(top[x+i:x+i+8] for i in range(0, 8*256, 256))
            if tile not in tiles:
                value = -1
                break
            value = value*10 + tiles[tile]
        result[key] = value
    return result


def observations(file):
    measured, times, repeats = [], [], set()
    with gzip.open(file, "rt", encoding="ascii") as stream:
        for i, line in enumerate(stream):
            row = json.loads(line)
            measured.append({k: number(row["hud"][k]) for k in FIELDS})
            if row.get("repeat"):
                repeats.add(i)
            t = row["seconds"]
            times.append(t*float(region_fps("ntsc")) if t is not None else i)
    return measured, times, repeats


def compare(packet, scenes, samples, times, skip, radius, titles=()):
    groups = [dict(offsets=g["offsets"], span=[v-skip for v in g["span"]]) for g in scenes]
    args = dict(video=packet["video"], palette=packet["palette"], scenes=groups,
                nominal=times, radius=radius, titles=titles)
    with tempfile.TemporaryDirectory(dir=samples.parent) as root:
        path = Path(root, "replay.json")
        path.write_text(json.dumps(args, allow_nan=False))
        cmd = ["node", str(Path(__file__).with_name("smb_compare.js")), str(path), str(samples)]
        result = json.loads(subprocess.check_output(cmd))
    if len(result["rows"]) != len(times):
        raise ValueError("incomplete colour comparison")
    return result


def pose(point, c):
    """A position from the prepared sprite and a strong on-screen detection."""
    if (not point or point[8] < 925 or not 31 <= point[3] < 200 or not 7 < point[2] < 235
            or c[14] != 8 or c[0x770] != 1):
        return None
    x, y = sprite(c)
    mismatch = int(bool(c[0x216] & 64) != (point[9] < 0)) if abs(point[9]) >= 100 else None
    return round(x-point[2], 3), round(y-point[3], 3), mismatch


def mismatches(recorded, rendered):
    return [k for k in FIELDS if recorded[k] >= 0 and recorded[k] != rendered[k]]


def loss(scores, t, scale, displayed, ram, point=None, hud=None):
    """Two uses: RGB alone, or RGB with measured HUD and pose as extra cues."""
    root, costs = scores["root"], scores["scores"]
    best = min(costs)
    out = []
    for j, v in enumerate(costs, root):
        offset = abs(j-t)
        q = 1.42 * log1p((v-best) / (scale*1.75))
        q += .035 * offset + .095*max(0., offset-4.)**2
        if hud is not None:
            bad = mismatches(hud, displayed[j])
            q += min(1.6, sum(.96 if k in "st" else .63 for k in bad))
            diff = pose(point, ram[j-1])
            if diff:
                dx, dy, _ = diff
                q += .16*min(10, max(0, abs(dx)-.9)) + .19*min(12, max(0, abs(dy)-.9))
        out.append(q)
    return root, out


def match(rgb, times, repeats, displayed, ram, points, source, skip):
    length = next((i for i, row in enumerate(rgb["rows"]) if not row["scores"]), len(times))
    costs, combined = [], []
    for i, row in enumerate(rgb["rows"][:length]):
        args = row, times[i], rgb["pixels"], displayed, ram
        costs.append(loss(*args))
        combined.append(loss(*args, points.get(i+skip), source[i]))
    prior = align(costs, times[:length], repeats)
    path = align(combined, times[:length], repeats)
    return prior, path


def confidence(diff):
    if diff is None:
        return None
    return max(abs(diff[0]), abs(diff[1]))


def summary(rows, key):
    available = [row for row in rows if row.get(key) is not None]
    distances = sorted(v[key] for v in available)
    if not distances:
        return dict(comparable=0)
    return dict(comparable=len(available), within_one=sum(v <= 1 for v in distances),
                within_two=sum(v <= 2 for v in distances), within_four=sum(v <= 4 for v in distances),
                median=distances[len(distances)//2], p95=distances[int(.95*len(distances))],
                worst=distances[-1])


def metric(i, rgb, times, source, point, displayed, ram, ref, fitted):
    j, feasible, gap = fitted
    scores = rgb["rows"][i]
    diff = pose(point, ram[j-1])
    scale = 3*rgb["pixels"]
    best = scores["root"] + scores["scores"].index(min(scores["scores"]))
    before = confidence(pose(point, ram[ref-1]))
    issues = []
    if diff and confidence(diff) > 4:
        issues.append("position")
    if diff and diff[2]:
        issues.append("facing")
    if abs(j-times[i]) >= 6:
        issues.append("timing")
    miss = mismatches(source[i], displayed[j])
    independently = mismatches(source[i], displayed[ref])
    return dict(row=j, rgb_row=ref, local_best=best, offset=round(j-times[i], 4),
                candidates=" ".join(map(str, feasible)), gap=gap,
                error=round(scores["scores"][j-scores["root"]] / scale, 4),
                dx=diff[0] if diff else None, dy=diff[1] if diff else None,
                face_diff=diff[2] if diff else None, pose_error=confidence(diff), rgb_pose_error=before,
                hud_diff="".join(miss), rgb_hud_diff="".join(independently),
                flags=" ".join(issues + (["hud"] if miss else [])))


def records(rgb, times, repeats, displayed, ram, points, source, skip):
    prior, path = match(rgb, times, repeats, displayed, ram, points, source, skip)
    for i, hud in enumerate(source):
        p = points.get(i+skip)
        row = dict(picture=i+skip, nominal=round(times[i], 4), repeat=int(i in repeats))
        if i < len(path):
            j = path[i][0]
            row.update(metric(i, rgb, times, source, p, displayed, ram, prior[i][0], path[i]))
            row.update(zip(("replay_x", "replay_y"), sprite(ram[j-1])))
            row.update({"replay_"+k: v for k, v in displayed[j].items()})
            row.update({"rgb_replay_"+k: v for k, v in displayed[prior[i][0]].items()})
        else:
            row.update(flags="outside")
        # Same rounding as the centre in smb_compare.js. Do not clamp
        # missing pictures to the first or last state in the movie.
        fixed = floor(times[i]+.5)
        if 0 <= fixed < len(displayed):
            row.update(fixed_row=fixed, fixed_hud_diff="".join(mismatches(hud, displayed[fixed])))
            row.update({"fixed_replay_"+k: v for k, v in displayed[fixed].items()})
            if fixed:
                row.update(fixed_pose_error=confidence(pose(p, ram[fixed-1])))
        if p and p[8] > 0:
            row.update(x=p[2], y=p[3], position_strength=p[8], facing=p[9])
        row.update({"source_"+k: v for k, v in hud.items()})
        yield row


def hud_check(rows, prefix):
    """Count only legible pairs. Report missing pictures and digits separately."""
    paired = [r for r in rows if prefix+"row" in r]
    counts = {}
    for k in FIELDS:
        pairs = [(r["source_"+k], r[prefix+"replay_"+k]) for r in paired if r["source_"+k] >= 0]
        counts[k] = dict(both_readable=sum(b >= 0 for _, b in pairs),
                         different=sum(b >= 0 and a != b for a, b in pairs),
                         replay_unreadable=sum(b < 0 for _, b in pairs))
    totals = {name: sum(c[name] for c in counts.values()) for name in counts["w"]}
    return dict(pictures=len(paired), outside=len(rows)-len(paired), fields=counts, **totals)


def save(file, rows):
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with file.open("x", encoding="ascii", newline="") as stream:
        writer = csv.DictWriter(stream, columns)
        writer.writeheader()
        writer.writerows(rows)
    paired = [r for r in rows if "row" in r]
    fields = {}
    for k in FIELDS:
        visible = [r for r in paired if r["source_"+k] >= 0]
        fields[k] = dict(readable=len(visible), differences=sum(k in r["hud_diff"] for r in visible),
                         rgb_differences=sum(k in r["rgb_hud_diff"] for r in visible),
                         replay_unreadable=sum(r["replay_"+k] < 0 for r in visible))
    checks = {name: hud_check(rows, prefix) for name, prefix in
              (("aligned", ""), ("colour", "rgb_"), ("fixed", "fixed_"))}
    return dict(pictures=len(rows), compared=len(paired), repeats=sum(r["repeat"] for r in rows),
                ambiguous_rows=sum(" " in r["candidates"] for r in paired),
                first=paired[0]["row"], last=paired[-1]["row"], hud=fields, hud_checks=checks,
                fixed_pose=summary(rows, "fixed_pose_error"),
                rgb_pose=summary(paired, "rgb_pose_error"), pose=summary(paired, "pose_error"))


def registration(rgb, times, scenes, skip):
    """Fit one display offset from moving backgrounds, without using the HUD.

    Sparse capture can straddle the first visible digit by several rows.
    A single consensus across the attempt preserves local timing residuals.
    """
    offsets = []
    for scene in scenes:
        rows = scene["points"]
        for a, b in zip(rows, rows[1:]):
            if b[4]-a[4] < 3:
                continue
            i = b[0]-skip
            row = rgb["rows"][i]
            choices = row["scores"]
            if choices:
                offsets.append(row["root"]+choices.index(min(choices))-times[i])
    if len(offsets) < 30:
        return 0
    center = round(median(offsets))
    if abs(center) > 5 or sum(abs(v-center) <= 1 for v in offsets) < .65*len(offsets):
        return 0
    return center


def audit(folder, packet, scenes, glyphs, skip, samples, radius=10, initial=False, titles=()):
    if not samples.is_file():
        raise ValueError("missing screen samples for recording comparison")
    tiles = {bytes(g): j for j, g in enumerate(glyphs[:10])}
    displayed = [counters(decode(q), tiles) for q in packet["video"]]
    source, times, repeats = observations(folder / "features.jsonl.gz")
    start = packet["complete"][-packet["t0"]]
    cue = next((j for j in range(start, min(start+16, packet["rows"]))
                if displayed[j]["t"] == 400 and displayed[j]["w"] == 11), None)
    if cue is None:
        raise ValueError("no opening 400 in the replay")
    from .smb_sparse import eligible
    sparse = eligible(scenes)
    if sparse:
        from .smb_cadence import Display
        display = Display(scenes)
        # Preserve the same dropped-picture phase through fades. The
        # comparison still selects actual display rows by RGB and HUD.
        times = [display.row(i+skip) for i in range(len(times))]
    times = [t+cue for t in times]
    rgb = compare(packet, scenes, samples, times, skip, radius, titles)
    offset = registration(rgb, times, scenes, skip) if sparse else 0
    times = [t+offset for t in times]
    points = {p[0]: p for g in scenes for p in g["points"]}
    ram = decode(packet["trace"]["ram"])
    states = [ram[i:i+2048] for i in range(0, len(ram), 2048)]
    rows = list(records(rgb, times, repeats, displayed, states, points, source, skip))
    report = save(folder / ("initial-alignment.csv" if initial else "alignment.csv"), rows)
    report.update(shift=rgb["shifts"], samples=rgb["pixels"], radius=radius, cue=cue)
    if sparse:
        report["display_offset"] = offset
    if initial:
        report["opening"] = sorted(rgb["ranking"], key=lambda r: (r["error"], r["delay"]))
    return report, rows
