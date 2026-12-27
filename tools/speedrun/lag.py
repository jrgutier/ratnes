"""Match one pair of pad records per frame with a controller read to movie frames."""
import hashlib
import json
from pathlib import Path
import tempfile

from . import movies, retime, shift
from .emulator import Replay, Unjudged, complaint, read_replay


def read_pads(path, connected):
    try:
        lines = Path(path).read_text(encoding="ascii").split("\n")
    except UnicodeError:
        raise movies.MovieError("the pad file must be ASCII")
    if lines[-1] == "":
        lines.pop()
    if not lines:
        raise movies.MovieError("the pad file needs at least one record")
    rows = []
    for number, line in enumerate(lines, 1):
        if len(line) != 17 or line[8] != "|":
            raise movies.MovieError("expected two eight-button fields separated by | on line %d" % number)
        try:
            pair = (movies.read_pad(line[:8]), movies.read_pad(line[9:]))
        except movies.MovieError:
            raise movies.MovieError("bad controller field in pad file on line %d" % number)
        for i in range(2):
            if not connected[i] and pair[i]:
                raise movies.MovieError("controller %d is unplugged but used on line %d" % (i + 1, number))
        rows.append(pair)
    return rows


def pad_bytes(pairs):
    return "".join(movies.written(pair).replace(" ", "|") + "\n" for pair in pairs).encode("ascii")


def read_hint(path):
    """A prior report can suggest a first attempt. No replay result is reused."""
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        raise movies.MovieError("--lag-hint needs a JSON report from lag or align")
    positions = report.get("lag-frames") if isinstance(report, dict) else None
    if not isinstance(positions, list):
        raise movies.MovieError("--lag-hint needs a lag-frames list")
    previous = -1
    for pos in positions:
        if type(pos) is not int or not previous < pos < (1 << 64):
            raise movies.MovieError("--lag-hint frame numbers must be nonnegative and strictly increasing")
        previous = pos
    return positions


def scan(count, prefix, insert=None):
    """Bisect mixed spans. Only reuse a later count if its whole prefix is unchanged.

    In align mode the unconsumed pad rows stand in for future movie frames.
    Each insertion moves them to the right. Revisit the tail until every row
    has been used on a frame with a read.
    """
    found = []

    def visit(first, end, total):
        before = len(found)
        missing = total - before
        if not 0 <= missing <= end - first:
            raise Unjudged("inconsistent lag counts between frames %d and %d" % (first, end))
        if not missing:
            return
        if missing == end - first:
            if insert:
                insert(first, missing)
                if prefix(end) != total:
                    raise Unjudged("adding blank input changed lag within frames %d to %d" % (first, end - 1))
            found.extend(range(first, end))
            return
        mid = (first + end) // 2
        left = prefix(mid)
        if not total - (end - mid) <= left <= total:
            raise Unjudged("inconsistent lag totals at frame %d" % mid)
        visit(first, mid, left)
        if insert and len(found) != before:
            total = prefix(end)
        visit(mid, end, total)

    initial, first = count, 0
    while first < count:
        visit(first, count, prefix(count))
        first = count
        if insert:
            count = initial + len(found)
    return found


def measure(timeline, align, hint=None):
    """Use the per-frame report if present. Older releases only print a total."""
    inserted = timeline.replace(hint[:timeline.limit]) if align and hint else []
    observed = timeline.report()
    if observed is None:
        if inserted:
            timeline.replace([])
        return scan(len(timeline.frames), timeline.prefix, timeline.insert if align else None)
    if not align:
        return observed
    fixed = -1
    while inserted != observed:
        # Inserting blanks can change the rest of the run. Earlier inputs are
        # unchanged, so require the first disagreement to move forward.
        proposed = observed[:timeline.limit]
        if proposed == inserted:
            raise movies.MovieError("alignment would exceed --max-lag %d" % timeline.limit)
        change = min(set(inserted) ^ set(proposed))
        if change <= fixed:
            raise Unjudged("lag did not stabilize at frame %d" % change)
        fixed = change
        inserted = timeline.replace(proposed)
        observed = timeline.report()
        if observed is None:
            raise Unjudged("ratnes stopped reporting lag frames")
    return inserted


def analyze(emulator, rom, movie, *, pads=None, max_lag=240, save=None, hint=None):
    align = pads is not None
    command = "align" if align else "lag"
    parsed, lines, positions = shift.edit_source(emulator, movie, command)
    if not positions or not all(retime.ordinary(f) for f in parsed.frames):
        raise movies.MovieError(command + " needs ordinary frames without resets, power or extra commands")
    ports = [parsed.header.get("port%d" % i) for i in range(2)]
    if any(p not in ("gamepad", "none") for p in ports) or parsed.header.get("port2") != "none":
        raise movies.MovieError(command + " only supports two standard controller ports")
    connected = [p == "gamepad" for p in ports]
    header = "\n".join(lines[:positions[0]]) + "\n"
    pairs = read_pads(pads, connected) if align else [frame.pads for frame in parsed.frames]
    with tempfile.TemporaryDirectory(prefix="ratnes_lag_") as folder:
        run = Timeline(emulator, rom, parsed.region, Path(folder) / "input.rnm", header, connected, pairs)
        run.limit = max_lag
        lag = measure(run, align, read_hint(hint) if hint is not None else None)
        skipped = set(lag)
        records = [pair for i, pair in enumerate(run.frames) if i not in skipped]
        if align and records != pairs:
            raise Unjudged("the aligned movie did not use the pad records in order")
        data = run.path.read_bytes()
    exported = pad_bytes(records)
    if save is not None:
        with open(save, "xb") as f:
            f.write(data if align else exported)
    return {"frames": len(run.frames), "lag": len(lag), "lag-frames": lag, "records": len(records),
            "movie-sha256": hashlib.sha256(data).hexdigest(),
            "pads-sha256": hashlib.sha256(exported).hexdigest(), "replays": run.replays}


class Timeline:
    def __init__(self, emulator, rom, region, path, header, connected, pairs):
        self.emulator, self.rom, self.region = emulator, rom, region
        self.path, self.header, self.connected = path, header, connected
        self.frames = pairs.copy()
        self.original = pairs
        self.replays = 0
        self.write_movie()

    def frame(self, pair):
        fields = movies.written(pair).split()
        return "f . %s %s\n" % tuple(v if on else "-" for v, on in zip(fields, self.connected))

    def write_movie(self):
        body = "".join(self.frame(pair) for pair in self.frames)
        self.path.write_bytes((self.header + body).encode("utf-8"))

    def insert(self, first, count):
        if len(self.frames) - len(self.original) + count > self.limit:
            raise movies.MovieError("alignment would exceed --max-lag %d" % self.limit)
        self.frames[first:first] = [(0, 0)] * count
        self.write_movie()

    def replace(self, positions):
        """Always start from the pad records. Stop at the last consumed one."""
        frames = []
        blanks = set(positions)
        for pair in self.original:
            while len(frames) in blanks:
                frames.append((0, 0))
            frames.append(pair)
        self.frames = frames
        self.write_movie()
        return positions[:len(frames) - len(self.original)]

    def total(self, out, end):
        result = Replay()
        read_replay(result, out, self.region, [], None, False)
        if result.totals["frames"] != end or out.count("lag: ") != 1 or out.count("frames: ") != 1:
            raise Unjudged("ratnes gave the wrong frame count or ambiguous lag totals")
        self.replays += 1
        return result.totals["lag"]

    def prefix(self, end):
        out = self.emulator.succeed("run", self.rom, "--movie", str(self.path), "--time", "--frames", str(end))
        return self.total(out, end)

    def report(self):
        args = ("run", self.rom, "--movie", str(self.path), "--time", "--lag-frames")
        code, out, errors = self.emulator.call(*args)
        if code:
            if (code == 1 and not out and errors[:1] == ["usage: ratnes --version"]
                    and "--lag-frames" not in "\n".join(errors)):
                return None
            raise Unjudged(complaint(code, errors, args))
        lag, timing = [], []
        for line in out.splitlines():
            if line.startswith("lag-frame "):
                field = line[10:]
                if not field.isascii() or not field.isdigit() or len(field) > 20:
                    raise Unjudged("ratnes printed an invalid lag frame")
                n = int(field)
                if n >= len(self.frames) or (lag and n <= lag[-1]):
                    raise Unjudged("ratnes printed lag frames out of order or outside the movie")
                lag.append(n)
            else:
                timing.append(line)
        if self.total("\n".join(timing), len(self.frames)) != len(lag):
            raise Unjudged("lag frame list disagrees with the total")
        return lag
