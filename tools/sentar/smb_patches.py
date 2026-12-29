"""Measure player appearance on separate blocks of sparse footage.

Use a replay only to propose patch centers and pose classes. A class is
trained on disjoint blocks of the *source*, then located on the opposite
fold. Independently re-detect the pose near the original video track.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from .capture import decode as read_video
from .smb_beam import sprite
from .smb_screen import rectify
from .smb_trace import decode

MIN_MATCH = .68


def centers(packet, matches, scenes):
    raw = decode(packet["trace"]["ram"])
    if len(raw) != 2048*packet["rows"]:
        raise ValueError("wrong number of RAM images for player patches")
    classes = {}
    for group in scenes:
        kind = "dark" if group["sky"] <= 400 else "swim" if group["level"] == 84 else "sky"
        classes.update((p[0], kind) for p in group["points"])
    for r in matches:
        i, j = r["picture"], r.get("row")
        if not j or i not in classes:
            continue
        c = raw[(j-1)*2048:j*2048]
        x, y = sprite(c)
        if c[14] != 8 or c[0x770] != 1 or not 10 <= x <= 230 or not 14 <= y <= 202:
            continue
        tag = c[0x215:0x224:4]+c[0x216:0x224:4]
        yield i, x, y, classes[i]+tag.hex(), (i//24)%2


def detections(scenes):
    """Propose a second search center from the survey, independently of replay."""
    result = {}
    for scene in scenes:
        for p in scene["points"]:
            if p[8] >= 700 and 10 <= p[2] <= 230 and 14 <= p[3] <= 202:
                result[p[0]] = round(p[2]), round(p[3])
    return result


class Chips:
    """Keep only 36 by 44 pixel neighbourhoods. Hash every complete picture."""
    preceding = False
    origin = None

    def __init__(self, stream, skip, items, second=None, detected=None):
        self.stream, self.skip = stream, skip
        self.second, self.detected = second, detected or {}
        self.signature = sha256()
        self.by_index = {i: (x, y) for i, x, y, _, _ in items}
        self.index = []

    def append(self, t, data):
        self.signature.update(struct.pack("<d", t))
        self.signature.update(data)
        i = self.skip+len(self.index)
        pos = self.by_index.get(i)
        self.index.append(t)
        if pos:
            self.write(self.stream, data, *pos)
            if self.second is not None:
                self.write(self.second, data, *self.detected.get(i, pos))

    @staticmethod
    def write(stream, data, x, y):
        for v in range(y-14, y+30):
            base = 3*(256*v + x-10)
            stream.write(data[base:base+36*3])


def extract(opts, folder, digest, items, temp, detected=None):
    locations = Path(temp, "labels.json")
    labels = []
    for i, x, y, key, fold in items:
        delta = None
        if detected and i in detected:
            a, b = detected[i]
            delta = [a-x, b-y]
        labels.append([key, fold, delta])
    locations.write_text(json.dumps(labels))
    samples = Path(temp, "pixels.rgb")
    nearby = Path(temp, "nearby.rgb")
    with samples.open("wb") as stream, nearby.open("wb") as other:
        sink = Chips(stream, opts.skip, items, other if detected else None, detected)
        if opts.locate_screen:
            crt = json.loads((folder/"camera.json").read_bytes())["crt"]
            rectify(sink, opts, crt, temp)
        else:
            read_video(sink, opts)
    if sink.signature.hexdigest() != digest:
        raise ValueError("recording changed between the two searches")
    script = Path(__file__).with_suffix(".js")
    args = ["node", str(script), str(locations), str(samples)]
    if detected:
        args.append(str(nearby))
    output = subprocess.check_output(args)
    values = json.loads(output)
    if len(values) != len(items):
        raise ValueError("incomplete player measurements")
    return values


def measure(opts, folder, digest, packet, rows, scenes):
    items = list(centers(packet, rows, scenes))
    if not items:
        return {}
    if any(a[0] >= b[0] for a, b in zip(items, items[1:])):
        raise ValueError("player patch pictures are out of order")
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        matches = extract(opts, folder, digest, items, temp, detections(scenes))
    return {i: [x+m[0], y+m[1], *m[2:]] for (i, x, y, _, _), m in zip(items, matches) if m}


def survey(opts, folder, digest, packet, rows, scenes, report):
    """Abstain if very few observations have corresponding poses elsewhere."""
    matches = measure(opts, folder, digest, packet, rows, scenes)
    count = sum(v[2] >= MIN_MATCH for v in matches.values())
    use = count >= max(24, len(matches)//4)
    report["patches"] = dict(located=len(matches), supported=count,
                             redetected=sum(len(v) > 6 and v[6] for v in matches.values()),
                             classified=sum(len(v) > 4 and v[4] is not None for v in matches.values()),
                             threshold=MIN_MATCH, used=use)
    if use:
        from .smb_fit import stable_clock
        report["patches"]["clock"] = "regular" if stable_clock(rows) else "local"
    from .smb_export import dump
    dump(folder/"initial-patches.json", matches)
    return matches if use else None
