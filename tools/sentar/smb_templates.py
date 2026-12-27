"""Build temporary small-player and HUD detectors using the selected cartridge.

The neutral title and short constant-pad probes below train visual templates.
None of their controls or saved states are passed to the route search.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import sys
import tempfile

from tools.video.pipe_client import PipeSession
from .smb_lift import check_rom
from .smb_vision import sprite, template
from .vision import Renderer, population


def glyphs(rom):
    """Extract the 36 nonzero-pixel masks of digits and letters in this CHR."""
    data = Path(rom).read_bytes()[-4096:]
    result = []
    for k in range(36):
        tile = data[k * 16:k * 16 + 16]
        result.append([(tile[y] | tile[y + 8]) >> (7 - x) & 1
                       for y in range(8) for x in range(8)])
    return result


def projectile(rom):
    """Assemble the 8-2 missile from its four CHR tiles in right-facing OAM order."""
    pattern = Path(rom).read_bytes()[-8192:-4096]
    result = []
    for y in range(16):
        for x in range(16):
            tile = 232 - x // 8 + 2 * (y // 8)
            row, shift = tile * 16 + y % 8, 7 - x % 8
            result.append(((pattern[row] >> shift) & 1) + 2 * ((pattern[row + 8] >> shift) & 1))
    return result


def entrance(pipe):
    start = False
    for _ in range(320):
        pipe.step(8 if start else 0)
        c = pipe.peek(0, 2048)
        if c[0x770] == 1 and c[14] == 7:
            return c
        start = c[0x772] == 3 and c[0x770] == 0
    raise ValueError("could not start cartridge for pose calibration")


def sites(mask):
    # The internal matcher uses 24 bits per row. Only 16 columns are visible.
    return [16 * y + x for y in range(16) for x in range(16) if (mask >> (24 * y + x)) & 1]


def poses(pipe, path, reference=None):
    renderer = Renderer(pipe.lut)
    first = entrance(pipe)
    pipe._send(f"save {path}")
    if not pipe._readline().startswith("ok saved"):
        raise ValueError("could not save calibration start")
    bank = {}
    for key in (0, 1, 2, 3, 128, 129, 130, 131, 64, 65, 66, 67):
        pipe._send(f"load {path}")
        if not pipe._readline().startswith("ok loaded"):
            raise ValueError("could not repeat calibration start")
        c = first
        for step in range(60):
            img = pipe.step(key)[0]
            if reference is not None and key == 0 and step == 1:
                reference["opening"] = base64.b64encode(renderer.rgb(img)).decode("ascii")
            x, y = sprite(c)
            flip = (c[0x216] >> 6) & 1
            tag = (c[0x215], c[0x219], c[0x21d], c[0x221], flip)
            if x < 230 and y < 212 and tag not in bank:
                masks = template(renderer.rgb(img), x, y)
                if all(masks) and sum(map(population, masks)) > 80:
                    bank[tag] = [flip, *map(sites, masks)]
            c = pipe.peek(0, 2048)
    if not bank or len({k[-1] for k in bank}) != 2:
        raise ValueError("no facing pair found during pose calibration")
    return list(bank.values())


def templates(rom, command, camera=False):
    check_rom(rom)
    with tempfile.TemporaryDirectory() as folder, PipeSession(command, rom) as pipe:
        bank = dict(glyphs=glyphs(rom), projectile=projectile(rom))
        bank["poses"] = poses(pipe, Path(folder, "entrance"), bank if camera else None)
        return bank


if __name__ == "__main__":
    json.dump(templates(sys.argv[1], [sys.argv[2]], "--camera" in sys.argv[3:]), sys.stdout)
