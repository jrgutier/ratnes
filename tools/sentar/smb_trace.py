"""Short-lived evidence from the reference and from independent RNM replay."""
from __future__ import annotations

import base64
from hashlib import sha256
import zlib

from .smb_lift import RAM


def encode(data):
    return base64.b64encode(zlib.compress(data, 1)).decode("ascii")


def decode(text):
    try:
        return zlib.decompress(base64.b64decode(text, validate=True))
    except zlib.error as exc:
        raise ValueError("damaged SMB trace") from exc


class Trace:
    def __init__(self, audio):
        self.ram = []
        self.audio = audio
        self.pcm = bytearray()
        self.samples = [0]

    def append(self, pipe, sound):
        ram = pipe.peek(0, RAM)
        if len(ram) != RAM:
            raise ValueError("incomplete RAM read from Ratnes")
        self.ram.append(ram)
        if self.audio:
            self.pcm.extend(sound)
            self.samples.append(len(self.pcm) // 2)
        return ram

    def pack(self):
        ram = b"".join(self.ram)
        return dict(ram=encode(ram), pcm=encode(self.pcm), samples=self.samples,
                    ram_sha256=sha256(ram).hexdigest(), pcm_sha256=sha256(self.pcm).hexdigest())

    @classmethod
    def unpack(cls, packet, frames):
        ram = decode(packet["ram"])
        samples = packet["samples"]
        result = cls(len(samples) > 1)
        result.pcm = decode(packet["pcm"])
        if (len(ram) != RAM * frames or sha256(ram).hexdigest() != packet["ram_sha256"]
                or sha256(result.pcm).hexdigest() != packet["pcm_sha256"]
                or len(samples) != (frames + 1 if result.audio else 1) or samples[0] != 0
                or samples != sorted(samples) or samples[-1] * 2 != len(result.pcm)):
            raise ValueError("incomplete or changed SMB trace")
        result.samples = samples
        result.ram = [ram[i:i + RAM] for i in range(0, len(ram), RAM)]
        return result
