"""Measure player appearance on separate blocks of sparse footage.

Use a replay only to propose patch centers and pose classes. A class is
trained on disjoint blocks of the *source*, then located on the opposite
fold. Only coordinates and match quality belong in a measurement plan.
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


class Chips:
    """Keep only 36 by 44 pixel neighbourhoods. Hash every complete picture."""
    preceding = False
    origin = None

    def __init__(self, stream, skip, items):
        self.stream, self.skip = stream, skip
        self.signature = sha256()
        self.by_index = {i: (x, y) for i, x, y, _, _ in items}
        self.index = []

    def append(self, t, data):
        self.signature.update(struct.pack("<d", t))
        self.signature.update(data)
        pos = self.by_index.get(self.skip+len(self.index))
        self.index.append(t)
        if pos:
            x, y = pos
            for v in range(y-14, y+30):
                base = 3*(256*v + x-10)
                self.stream.write(data[base:base+36*3])


def extract(opts, folder, digest, items, temp):
    locations = Path(temp, "labels.json")
    labels = [[key, fold] for _, _, _, key, fold in items]
    locations.write_text(json.dumps(labels))
    samples = Path(temp, "pixels.rgb")
    with samples.open("wb") as stream:
        sink = Chips(stream, opts.skip, items)
        if opts.locate_screen:
            crt = json.loads((folder/"camera.json").read_bytes())["crt"]
            rectify(sink, opts, crt, temp)
        else:
            read_video(sink, opts)
    if sink.signature.hexdigest() != digest:
        raise ValueError("recording changed between the two searches")
    script = Path(__file__).with_suffix(".js")
    output = subprocess.check_output(["node", str(script), str(locations), str(samples)])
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
        matches = extract(opts, folder, digest, items, temp)
    return {i: [x+m[0], y+m[1], m[2], m[3]] for (i, x, y, _, _), m in zip(items, matches) if m}


def survey(opts, folder, digest, packet, rows, scenes, report):
    """Abstain if very few observations have corresponding poses elsewhere."""
    matches = measure(opts, folder, digest, packet, rows, scenes)
    count = sum(v[2] >= MIN_MATCH for v in matches.values())
    use = count >= max(24, len(matches)//4)
    report["patches"] = dict(located=len(matches), supported=count,
                             threshold=MIN_MATCH, used=use)
    from .smb_export import dump
    dump(folder/"initial-patches.json", matches)
    return matches if use else None
