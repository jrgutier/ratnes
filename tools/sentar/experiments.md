# What can sentar recover?

These experiments use a generated test cartridge and two **known** source movies.
We used recordings from ratnes and Mesen and checked the results with the
development build of ratnes. Several experiments use input sets or thresholds
chosen after inspecting the source. They show what is possible on these
clips. They give no estimate of accuracy on arbitrary runs or real cameras.

| Experiment | Result to look for |
| --- | --- |
| [Test cartridge](#when-the-buttons-are-visible) | 12/12 bytes recovered uniquely from noisy H.264 |
| [Long noisy recording](#five-minutes-of-noisy-input-recovery) | 18,000/18,000 controller bytes recovered and checked independently |
| [Missing and duplicated pictures](#drop-and-repeat-pictures-then-replace-all-timestamps) | 18,001/18,001 assigned to the correct row, six wrong pad bytes on missing pictures |
| [Scanning a TAS](#scanning-a-full-movie-and-locating-edits) | Aligned all 6,056 pictures of a known reference and found both edits in a 30 Hz cut |
| [Withholding that TAS](#withhold-the-tas-and-recover-a-long-prefix) | 2,646 raw pictures reproduced from H.264. A clean run inferred five extra Left+Right rows |
| [Opening from power-on](#from-power-on) | 270/270 pictures restored, 245/270 pad bytes |
| [Later gameplay](#later-gameplay-with-the-default-inputs) | Reopening the last 30 rows corrected a drift at the end |
| [Different emulator](#independent-mesen-recording) | Different colors still permitted the same picture sequence in ratnes |
| [30 Hz capture](#dropping-every-second-picture) | A button affected 22 pictures that were never recorded |
| [Camera simulation](#simulated-off-axis-capture) | Supplied corners and an opening, recovered 75/75 pictures |
| [Opposing directions](#testing-a-specific-input-restriction) | Measured a 39-pixel gap, a failed calibration and a control |
| [Two players](#a-second-game-and-two-controllers) | 30/30 pictures restored, 29/30 joint inputs |

Picture counts here compare **raw ratnes outputs** from the original and
recovered movies. The CLI's `exact pictures` compares the replay with the
decoded recording instead. Ordinary compression can make that number zero.

## When the buttons are visible

This example uses only the [test harness](../../tests/test_sentar.py), the
project builder and local FFmpeg. It makes a temporary cartridge that moves
one sprite for each controller bit. All eight bits affect the picture at
once. It gives a useful check on bit order and timing before trying games
where some inputs can be invisible. Start from the repository root.

```sh
tools/builder.sh dev
export TMPDIR="$(mktemp -d "$HOME/nas/mini/scratch/sentar.XXXXXXXX")"
PYTHONPATH=tests python3 -B -c '
import os
from pathlib import Path
from test_sentar import sprite_rom
Path(os.environ["TMPDIR"], "buttons.nes").write_bytes(sprite_rom())
'
tools/builder.sh run env RATNES=/work/build/ratnes-dev PYTHONPATH=tests python3 -B -c '
import sys, tempfile
from pathlib import Path
from test_sentar import frames, sprite_rom
with tempfile.TemporaryDirectory() as folder:
    game = Path(folder, "buttons.nes")
    game.write_bytes(sprite_rom())
    keys = bytes.fromhex("00 ff a5 5a 01 02 04 08 10 20 40 80")
    sys.stdout.buffer.write(b"".join(frames(game, keys, start=7)))
' | ffmpeg -nostdin -v error -f rawvideo -pix_fmt rgb24 -s 256x240 -r 60 -i pipe:0 \
    -vf 'scale=640:480:flags=neighbor,noise=alls=12:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 28 "$TMPDIR/buttons.mp4"
python3 -B tools/sentar --builder --send-rom "$TMPDIR/buttons.nes" "$TMPDIR/buttons.mp4" \
    --start 7 --frames 12 --pads all --exhaustive 80 --review "$TMPDIR/buttons.html" -o "$TMPDIR/buttons.rnm"
python3 -B - "$TMPDIR/buttons.json" <<'PY'
import json, sys
from tools.video.movie_util import parse_pad_str
with open(sys.argv[1]) as f:
    report = json.load(f)
recovered = bytes(parse_pad_str(row["pad"]) for row in report["inputs"])
print(recovered.hex(" "))
assert recovered == bytes.fromhex("00 ff a5 5a 01 02 04 08 10 20 40 80")
assert report["histories"] == "1"
assert report["constraints"]["forced_opposing_rows"] == [8]
PY
```

The search tried all 256 bytes at every step. Just one survived each
picture, so it needed 3,072 trials in total. The largest observed absolute
channel difference was 52. A bound of 80 still admitted only the original
history. Inspect row 8 in the review for the second byte, `ff`, which holds
all buttons including both pairs of opposing directions. This result depends
on the cartridge making every bit visible, a known seven-row opening, fixed
timing and the stated tolerance. The same conditions rarely hold in a game.

```text
0/12 exact pictures, mean RGB error 0.04763, worst 8x8 error 8.17188 at video frame 5
1 matching history, 0/12 inputs with alternatives. No cheating verdict.
Smallest per-picture outlier budget is 0. Without opposing directions, no match within budget.
Every match has 1 inferred row with opposing directions.
All matches require opposing directions on movie row 8.
00 ff a5 5a 01 02 04 08 10 20 40 80
```

## Five minutes of noisy input recovery

The same test cartridge also lets us check a much longer trace with ground
truth. Each of the 18,000 pictures comes from a known input. Holds last
18–75 rows. There are 20 distinct button combinations and 363 changes.
Scaling, uniform noise and H.264 compression changed **every picture**.

`--track 30` recovered **18,000/18,000 pad bytes** with all 256 choices
available. It took 29,264 trials and 364 corrections, including the first
press. The fresh replay's mean RGB error was 0.10636 and its largest
8×8 mean was 11.95312. The search stopped at the first complete solution.
This test checks the output against an independent input log. It does not
check uniqueness or predict accuracy on games with hidden state.

Use a fresh scratch directory after building as above. The short zlib pipe
keeps the uncompressed video off the network. The key file is used to
generate and check the video. The search has access to the ROM and MP4.

```sh
export TMPDIR="$(mktemp -d "$HOME/nas/mini/scratch/sentar.XXXXXXXX")"
set -e -o pipefail
PYTHONPATH=tests python3 -B - <<'PY'
from pathlib import Path
from test_sentar import sprite_rom
import os,random
d = Path(os.environ["TMPDIR"])
rng = random.Random(570)
keys = bytearray()
while len(keys) < 18000:
    pad = rng.choice([0, 16, 32, 64, 128]) | rng.randrange(4)
    keys.extend(bytes([pad]) * rng.randint(18, 75))
(d / "buttons.nes").write_bytes(sprite_rom())
(d / "buttons.keys").write_bytes(keys[:18000])
PY
tools/builder.sh run env RATNES=/work/build/ratnes-dev PYTHONPATH=tests python3 -B -c '
import sys,tempfile,zlib
from pathlib import Path
from test_sentar import RATNES, sprite_rom
from tools.sentar.vision import Renderer
from tools.video.pipe_client import PipeSession
with tempfile.TemporaryDirectory() as folder:
    rom=Path(folder,"test.nes")
    rom.write_bytes(sprite_rom())
    with PipeSession([RATNES],str(rom)) as pipe:
        render=Renderer(pipe.lut)
        pipe.step_n(7)
        z=zlib.compressobj(1)
        for key in sys.stdin.buffer.read():
            sys.stdout.buffer.write(z.compress(render.rgb(pipe.step(key)[0])))
        sys.stdout.buffer.write(z.flush())
' < "$TMPDIR/buttons.keys" | python3 -B -c '
import sys,zlib
z=zlib.decompressobj()
for block in iter(lambda:sys.stdin.buffer.read(8192),b""):
    sys.stdout.buffer.write(z.decompress(block))
assert z.eof
' | ffmpeg -nostdin -v error -f rawvideo -pix_fmt rgb24 -s 256x240 -r 60 -i pipe:0 \
    -vf 'scale=512:480:flags=neighbor,noise=alls=14:allf=t+u:all_seed=37' \
    -c:v libx264 -pix_fmt yuv420p -crf 28 -threads 3 "$TMPDIR/five-min.mp4"
python3 -B tools/sentar --builder --send-rom "$TMPDIR/buttons.nes" "$TMPDIR/five-min.mp4" \
    --start 7 --fps native --track 30 --pads all --rewind 16 --max-trials 120000 \
    --keep-prefix --progress 2000 --review "$TMPDIR/five-min.html" -o "$TMPDIR/five-min.rnm"
python3 -B - <<'PY'
from tools.video.movie_util import inspect_movie
from pathlib import Path
import os
d = Path(os.environ["TMPDIR"])
pads = inspect_movie(str(d / "five-min.rnm")).pads
assert bytes(p[0] for p in pads[7:]) == (d / "buttons.keys").read_bytes()
print(len(pads) - 7, "matching pad bytes")
PY
```

### Drop and repeat pictures, then replace all timestamps

Now edit the compressed five-minute test above. In each group of 137
pictures repeat number 17 once and remove number 83. Encode the result
again at a steady 60 fps. The output contains **18,001 pictures**.
The tracker receives only this new file and the cartridge, with the
same initial wait, pad set and error bound. We allow drift from the
nominal NTSC clock and ask it to check each one-row change of button
timing against the final replay.

```sh
set -eo pipefail
ffmpeg -nostdin -v error -i "$TMPDIR/five-min.mp4" -f rawvideo -pix_fmt yuv420p pipe:1 |
python3 -B -c '
import sys
for n in range(18000):
    data = sys.stdin.buffer.read(512*480*3//2)
    assert len(data) == 512*480*3//2
    if n % 137 != 83:
        sys.stdout.buffer.write(data)
    if n % 137 == 17:
        sys.stdout.buffer.write(data)
assert not sys.stdin.buffer.read(1)
' | ffmpeg -nostdin -v error -f rawvideo -s 512x480 -pix_fmt yuv420p -r 60 -i pipe:0 \
  -c:v libx264 -crf 24 -threads 3 "$TMPDIR/retimed.mp4"
ffprobe -v error -show_entries stream=nb_frames,r_frame_rate "$TMPDIR/retimed.mp4"
python3 -B tools/sentar --builder --send-rom "$TMPDIR/buttons.nes" "$TMPDIR/retimed.mp4" \
    --start 7 --track 30 --jitter 36 --pads all --rewind 16 --max-trials 210000 \
    --keep-prefix --progress 1000 --audit-edges 1 --time 1000 17000 \
    --review "$TMPDIR/retimed.html" -o "$TMPDIR/retimed.rnm"
```

| Check | Result |
| --- | ---: |
| Observations assigned to the correct movie row | 18,001 / 18,001 |
| Distinct observed rows with the original pad byte | 17,869 / 17,869 |
| Expected repeats and gaps | 132 repeats, 131 missing rows |
| All input rows with the original pad byte | 17,994 / 18,000 |
| Decoded pictures identical to the replay | 0 / 18,001 |

The tracker tried 60,109 steps, including alternate clocks. It made 292
clock adjustments spanning 293 rows. One repeat coincided with a gap
predicted by the timestamps. The video marks 1,000 and 17,000 spanned
16,000 video intervals and 16,001 console frames. Direct rounding of
the recording clock to the NTSC rate would give 16,026 console frames.

All six pad differences occurred on missing pictures. They involved
20 button bits. Each of these changes could be moved onto its original
row **in isolation** with no effect on any observed picture. Of the
894 edges tested in total, 25 could move one row if we checked only
recorded times. None could move if we included the unseen pictures.
The test cartridge has a visible clock sprite and responds to every
button. A game with pauses or hidden state can be much more ambiguous.

```sh
python3 -B - <<'PY'
from pathlib import Path
from tools.video.movie_util import PAD_ORDER, inspect_movie
import json, os
d = Path(os.environ["TMPDIR"])
source = (d / "buttons.keys").read_bytes()
expected = [i for i in range(len(source)) if i % 137 != 83 for _ in range(1 + (i % 137 == 17))]
r = json.loads((d / "retimed.json").read_bytes())
assert [p["movie_frame"] - 7 for p in r["pictures"]] == expected
inferred = inspect_movie(str(d / "retimed.rnm")).pads[7:]
assert len(inferred) == len(source)
assert all(inferred[i][0] == source[i] for i in expected)
wrong = [i for i, (pad, _) in enumerate(inferred) if pad != source[i]]
assert wrong == [2960, 3097, 4193, 8440, 8988, 12687]
events = r["edge_audit"]["events"]
for i in wrong:
    for k, button in enumerate(PAD_ORDER):
        if (inferred[i][0] ^ source[i]) & (128 >> k):
            assert any(e["button"] == button and e["movie_frame"] == i + 8
                       and i + 7 in e["sampled_matches"] for e in events)
print(len(expected), "positions checked,", len(source) - len(wrong), "original pad bytes")
PY
```

## Scanning a full movie and locating edits

This time we give sentar the TAS and ask where it fits. The control uses
**all 6,056 rows** of the repository's Mario movie, rendered at an artificial
60 Hz to introduce a small clock difference. A second encode takes three
parts out of order and drops every other frame. We supply no start time,
cut points or crop rectangle to the scanner.

| Recording | Expected source | Result |
| --- | --- | --- |
| Uncut | 0–6,055 | One span. 5,999 exact row numbers, 57 one row early with identical reference pictures |
| Cut, pictures 0–299 | 320, 322, …, 918 | 300/300 row numbers correct |
| Cut, pictures 300–599 | 2,700, 2,702, …, 3,298 | 300/300 correct |
| Cut, pictures 600–899 | 1,450, 1,452, …, 2,048 | 300/300 correct |

On the full clip, the original inputs beat the hold intervention on 90
of 90 visibly affected blocks. They beat release on 114 of 114. Of 504
complete blocks, most did not change visibly. For opposing directions,
nine blocks favored the original over all tested replacements, two were
inconclusive and three exceeded the three-axis search limit.

The last piece of the cut recording had the highest motion overlap (0.915).
**None of its 49 blocks** responded visibly to holding or releasing the
buttons. The scanner can find the right picture sequence even in a section
with little evidence about the inputs.

Use a new scratch directory and the same builder as above. First render
and encode the two inputs.

```sh
export TMPDIR="$(mktemp -d "$HOME/nas/mini/scratch/sentar.XXXXXXXX")"
set -eo pipefail
rom='/games/Super Mario Bros. (World).nes'
movie=runs/mario-3416.fm2
tools/builder.sh run python3 -B -c '
import sys, zlib
from tools.sentar.vision import Renderer
from tools.video.pipe_client import PipeSession
rom, movie = sys.argv[1:]
with PipeSession(["/work/build/ratnes-dev"], rom, movie=movie) as pipe:
    renderer = Renderer(pipe.lut)
    z = zlib.compressobj(1)
    for row in range(pipe.movie_total):
        video, audio = pipe.step_movie()
        sys.stdout.buffer.write(z.compress(renderer.rgb(video)))
    sys.stdout.buffer.write(z.flush())
' "$rom" "$movie" | python3 -B -c '
import sys,zlib
z = zlib.decompressobj()
for block in iter(lambda:sys.stdin.buffer.read(8192),b""):
    sys.stdout.buffer.write(z.decompress(block))
assert z.eof
' | ffmpeg -nostdin -v error -f rawvideo -pix_fmt rgb24 -s 256x240 -r 60 -i pipe:0 -pix_fmt bgr0 -c:v ffv1 "$TMPDIR/full.mkv"
ffmpeg -nostdin -v error -i "$TMPDIR/full.mkv" \
    -vf 'scale=640:480:flags=neighbor,pad=854:480:106:0,noise=alls=8:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 24 -threads 3 "$TMPDIR/long.mp4"
ffmpeg -nostdin -v error -i "$TMPDIR/long.mp4" \
    -filter_complex '[0:v]split=3[a][b][c];
    [a]trim=start_frame=320:end_frame=920,setpts=PTS-STARTPTS[v1];
    [b]trim=start_frame=2700:end_frame=3300,setpts=PTS-STARTPTS[v2];
    [c]trim=start_frame=1450:end_frame=2050,setpts=PTS-STARTPTS[v3];
    [v1][v2][v3]concat=n=3:v=1:a=0,select=not(mod(n\,2)),setpts=N/(30*TB)[out]' \
    -map '[out]' -r 30 -c:v libx264 -crf 20 -threads 3 "$TMPDIR/splice.mp4"
```

Scan both and independently check the reported source positions.

```sh
for take in long splice
do
    python3 -B tools/sentar scan --builder "$rom" "$TMPDIR/$take.mp4" \
        --tas "$movie" --crop auto -o "$TMPDIR/$take-new.json" --review "$TMPDIR/$take-new.html"
done
python3 -B - <<'PY'
from pathlib import Path
import hashlib, os, json, subprocess
d = Path(os.environ["TMPDIR"])
rows = json.loads((d / "long-new.json").read_bytes())["pictures"]
cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(d / "full.mkv"),
       "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
assert len(rows) == 6056
with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
    for row in rows:
        data = proc.stdout.read(256 * 240 * 3)
        assert len(data) == 256 * 240 * 3
        assert hashlib.sha256(data).hexdigest()[:24] == row["reference_picture"]
print(len(rows), "identical source images")
print(sum(i == r["movie_frame"] for i, r in enumerate(rows)), "exact row numbers")
cut = json.loads((d / "splice-new.json").read_bytes())["pictures"]
expected = [start + i*2 for start in (320, 2700, 1450) for i in range(300)]
assert [p["movie_frame"] for p in cut] == expected
print(len(cut), "aligned after editing")
PY
```

## Withhold the TAS and recover a long prefix

Use `full.mkv` and `long.mp4` from the previous experiment. Here the search
starts at power-on and receives **no reference inputs**. We chose the pad
alphabet and tested the settings while working with this movie. This is a
development benchmark. Both runs return exit 3 and keep only the verified
prefix. Neither reconstructs the whole TAS.

| Measurement | Lossless RGB | Noisy H.264 |
| --- | ---: | ---: |
| Inferred rows | 2,693 | 2,646 |
| Exact matches against decoded video | 2,693 | 0 |
| Raw emulator pictures matching the source TAS | 2,693 | 2,646 |
| Controller bytes matching the source TAS | 1,898 | 1,821 |
| Trials | 257,835 | 145,000 |
| Reason for stopping | Lost track | Trial limit |

The compressed video had a worst RGB tile error of 49.39. Sampling pixel
centers and comparing brightness brought the worst luma tile error to 13.39.
The search allowed 15. The independent comparison below checks the full
9-bit output of the emulator, including color.

**Why a controller replay can mislead.** In the clean run the original
pressed Left+Right on 11 rows. The recovered movie reproduced all 11, plus
five extra rows at 469 and 2,678–2,681. The same video therefore admits
histories that disagree about opposing directions. Even the overall
controller agreement is inflated by long holds. From row 195 through
1,449 the clean replay agreed on just 470 of 1,255 pad bytes.

```sh
pads=.,T,A,B,BA,R,RA,RB,RBA,L,LA,LB,LBA,D,DB,DBA,RD,RDB,RDBA,RL,RLB
python3 -B tools/sentar --builder "$rom" "$TMPDIR/full.mkv" \
    --fps native --frames 6056 --pads "$pads" --track 0 --lookahead 3 --rewind 96 \
    --max-trials 310000 --keep-prefix --progress 50 -o "$TMPDIR/clean.rnm" || test "$?" -eq 3
python3 -B tools/sentar --builder "$rom" "$TMPDIR/long.mp4" \
    --fps native --crop auto --metric luma --scale-filter neighbor --frames 6056 \
    --pads "$pads" --track 15 --lookahead 3 --rewind 96 --max-trials 145000 \
    --keep-prefix --progress 50 -o "$TMPDIR/noisy.rnm" || test "$?" -eq 3
```

Render the source independently and check the accumulated picture hash
at the end of each prefix. A single changed pixel at any earlier row
changes the chain.

```sh
tools/builder.sh run python3 -B -c '
import hashlib, sys
from tools.video.pipe_client import PipeSession
with PipeSession(["/work/build/ratnes-dev"],sys.argv[1],movie=sys.argv[2]) as p:
    chain = b""
    for i in range(p.movie_total):
        frame = p.step_movie()[0]
        chain = hashlib.sha256(chain + hashlib.sha256(frame).digest()).digest()
        print(chain.hex())
' "$rom" "$movie" > "$TMPDIR/source-chains.txt"
python3 -B - <<'PY'
import json, os
from pathlib import Path
from tools.video.movie_util import inspect_movie
d = Path(os.environ["TMPDIR"])
chains = (d / "source-chains.txt").read_text().splitlines()
original = inspect_movie("runs/mario-3416.fm2").pads
for name in ["clean", "noisy"]:
    r = json.loads((d / (name + ".json")).read_text())
    recovered = inspect_movie(str(d / (name + ".rnm"))).pads
    assert len(recovered) == len(r["pictures"]) and r["start_frame"] == 0
    assert chains[len(recovered)-1] == r["replay_chain_sha256"]
    print(name, len(recovered), "pictures,", sum(a == b for a,b in zip(original,recovered)), "pads")
    print("extra Left+Right", [i for i,(a,b) in enumerate(zip(original,recovered))
                               if b[0] & 192 == 192 and a[0] & 192 != 192])
PY
```

### Can five extra opposing rows be removed?

The first clean reconstruction above contains 16 rows with Left+Right.
Try deleting directions from **all** those pairs in the same search.
The audit does not see the source FM2.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/full.mkv" --fps native \
    --candidate "$TMPDIR/clean.rnm" --send-candidate --frames 2693 \
    --audit-opposites --max-trials 220000 --progress 500 \
    --review "$TMPDIR/checked.html" -o "$TMPDIR/checked.rnm"
python3 -B - <<'PY'
import json, os
from pathlib import Path
from tools.video.movie_util import inspect_movie
d = Path(os.environ["TMPDIR"])
audit = json.loads((d / "checked.json").read_bytes())["direction_audit"]
assert audit["status"] == "complete"
assert audit["all_raw_equal"] and audit["same_final_state"]
def pairs(path):
    return [i for i, (pad, _) in enumerate(inspect_movie(str(path)).pads[:2693]) if pad & 192 == 192]
assert pairs(d / "checked.reduced.rnm") == pairs("runs/mario-3416.fm2") == audit["required_rows"]
print(audit["histories"], "deletion histories,", audit["minimum_rows"], "opposing rows at minimum")
PY
```

There were **32 surviving deletion histories**. The search tested 388
alternate frame steps and kept up to 24 distinct states. The second
movie removed the five extra opposing pairs. It produced identical
raw pictures and the same final savestate as the first replay.
The remaining 11 opposing row numbers agreed with the source. Only
1,900 complete pad bytes agreed, up from 1,898. For example, both held
Left+Right at row 195 but only the source held B there.

The minimum is conditional. The search did not change a jump, move a
press to another row or change the input immediately before a pair.
It is possible for a conflict to survive this audit and disappear under
a different input hypothesis.

For a control, now give sentar the original FM2 and test all 6,056 rows
at one sample per row. This includes the inputs after the first closing
text. There are **33 opposing pairs on 28 rows**. After 30,646 alternate
steps, reaching a peak of 1,620 distinct states, only the unmodified
movie survived. No companion was written. This compares variants with
the original **replay**. It says nothing about whether those differences
can be seen in the compressed MP4.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/long.mp4" --crop auto --fps native \
    --candidate "$movie" --audit-opposites --max-trials 120000 --progress 1000 \
    --review "$TMPDIR/control.html" -o "$TMPDIR/control.rnm"
```

## From power-on

On the first 270 frames of [the repository's Mario movie](../../runs/mario-3416.fm2),
a padded, noisy, H.264-encoded recording was enough to recover a movie producing
all 270 original raw PPU pictures in order. The search was given the ROM, recording
and 12 candidate pad values. No movie prefix was given.

| Measurement | Result |
| --- | ---: |
| Source pictures reproduced before capture degradation | 270/270 |
| Chosen bytes equal to original bytes | 245/270 |
| Chosen bytes equal to original bytes, rows 195–269 only | 51/75 |
| Rows with at least one individually invisible substitution | 258/270 |
| Rows with original byte among reported choices | 270/270 |
| Mean absolute RGB channel error against decoded H.264 | 1.67543 |
| Largest 8×8 tile mean error against decoded H.264 | 22.11979 |

The high overall button match includes the wait before play starts. Each one of
2,386 individual substitutions left every emulated picture through row 269
unchanged. They might change a later picture, change sound, or interact if combined.
The candidate first presses Start at row 40. The first beam pass lost a change
on row 216. Correcting Right+B to B first affected picture 225. Testing the complete
suffix found the correction. This took about 96 seconds including the audit on the
shared development builder. The numbers depend on the build, machine and encoder.

The commands below use the project's builder and a ROM already available to it.
Use an empty scratch directory outside the repository, with room for media. The
development build is only for trusted inputs.

```sh
tools/builder.sh dev
export TMPDIR="$(mktemp -d "$HOME/nas/mini/scratch/sentar.XXXXXXXX")"
rom='/games/Super Mario Bros. (World).nes'
movie=runs/mario-3416.fm2
pipe='tools/builder.sh run /work/build/ratnes-dev'
python3 -B tools/video export "$rom" -m "$movie" -o "$TMPDIR/intro.mkv" \
    -p lossless --scale 1 --aspect square --no-audio --start 0 --duration 270f --ratnes-cmd "$pipe"
ffmpeg -loglevel error -i "$TMPDIR/intro.mkv" \
    -vf 'scale=640:480:flags=neighbor,pad=800:520:80:20,noise=alls=8:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 24 "$TMPDIR/intro.mp4"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/intro.mp4" --crop auto --refine 1 \
    --pads .,T,A,B,BA,R,RB,RBA,L,LB,LBA,RLB --beam 6 --lookahead 2 --progress 50 \
    -o "$TMPDIR/power.rnm"
```

Compare the independent digest below with `replay_chain_sha256` in `power.json`.
It covers every inferred frame's little-endian 9-bit pixels. The observed value
was `c9a63353e953f271c8589a33fa520f09e38ca5447d819c188370798fc4c13340`.
The ROM's whole-file SHA-256 was
`0b3d9e1f01ed1668205bab34d6c82b0e281456e137352e4f36a9b2cfa3b66dea`.

```sh
tools/builder.sh run python3 -B -c '
import hashlib
from tools.video.pipe_client import PipeSession
with PipeSession(["/work/build/ratnes-dev"],"/games/Super Mario Bros. (World).nes",movie="runs/mario-3416.fm2") as p:
    chain=b""
    for i in range(270):
        picture=p.step_movie()[0]
        chain=hashlib.sha256(chain+hashlib.sha256(picture).digest()).digest()
    print("Ground truth hash chain:",chain.hex())
'
python3 -B - "$TMPDIR/power.json" <<'PY'
import json, sys
from tools.video.movie_util import inspect_movie, format_pad_str
with open(sys.argv[1]) as f:
    result = json.load(f)
print(result["replay_chain_sha256"])
source = inspect_movie("runs/mario-3416.fm2").pads
for rows in (result["inputs"], result["inputs"][195:]):
    expected = [format_pad_str(source[r["frame"]][0]) for r in rows]
    print(len(rows), "rows,", sum(k == r["pad"] for k, r in zip(expected, rows)), "equal,",
          sum(k in r["possible"] for k, r in zip(expected, rows)), "among alternatives")
PY
```

### Where backtracking stalls

The same clip defeated a depth-first search. These two runs intentionally
exit 3. At a tile MAE bound of 30 the search ran out of its 20,000 controller
trials after matching 201 steps. At 23, just above the largest tile error of
the successful beam replay, it reached 222. A loose bound admits early mistakes
that may only become visible several steps later. Searching all intervening
button changes first can use up the entire budget.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/intro.mp4" --crop auto --backtrack 30 --audit \
    --pads .,T,A,B,BA,R,RB,RBA,L,LB,LBA,RLB --progress 1000 -o "$TMPDIR/intro-dfs.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/intro.mp4" --crop auto --backtrack 23 --audit \
    --pads .,T,A,B,BA,R,RB,RBA,L,LB,LBA,RLB --progress 1000 -o "$TMPDIR/intro-23.rnm"
```

## Later gameplay with the default inputs

We then recorded a different stretch of the Mario movie, beginning just
after the 270-frame test. For this test we chose the existing defaults and
one retrospective edit before checking the controller bytes. We supplied
the first 270 rows for the initial state. The search used all 46 default
choices for each of the following 75 rows.

```sh
python3 -B tools/video export "$rom" -m "$movie" -o "$TMPDIR/later.mkv" \
    -p lossless --scale 1 --aspect square --no-audio --start 270 --duration 120f --ratnes-cmd "$pipe"
ffmpeg -nostdin -v error -i "$TMPDIR/later.mkv" \
    -vf 'scale=640:480:flags=neighbor,pad=800:520:80:20,noise=alls=8:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 24 "$TMPDIR/later.mp4"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/later.mp4" --crop auto --prefix "$movie" \
    --start 270 --frames 75 --refine 1 --progress 15 -o "$TMPDIR/new-play.rnm" --review "$TMPDIR/new-play.html"
```

The search took about 254 seconds with 27,278 branch trials and 97,354
additional frame steps for refinement and audit. The edit released A at
row 322, first changing picture 325. The resulting movie reproduced **74/75**
original raw pictures, with a single discrepancy at row 344, the last
picture and the one highlighted in the review. The mean channel error was
4.38364 and the peak tile error was 39.9375. Just 22 of the 75 original
bytes were chosen. The source byte appeared among the individual alternatives
on 70 rows. Audio differed on 12 frames.

Applying the previous tile bound of 23 also failed to settle the question.
The search stopped at row 300 with exit 3. Even the successful beam replay
up to this point has a tile error above 23 on that picture.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/later.mp4" --crop auto --prefix "$movie" \
    --start 270 --frames 75 --backtrack 23 --progress 2000 -o "$TMPDIR/later-dfs.rnm" --review "$TMPDIR/later-dfs.html"
```

### Repair and check the ending

We repeated just the last 30 rows with a four-step forecast. This time the
opening came from the previous **recovered** movie through row 314. The new
search saw no further input from the original. This took about 85 seconds.
The forecast alone was enough. The two allowed refinement passes made no edits.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/later.mp4" --crop auto \
    --prefix "$TMPDIR/new-play.rnm" --send-prefix --skip 45 --start 315 --frames 30 \
    --lookahead 4 --refine 2 --progress 10 --review "$TMPDIR/tail.html" -o "$TMPDIR/tail.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/later.mp4" --crop auto \
    --candidate "$TMPDIR/tail.rnm" --send-candidate --start 270 --frames 75 \
    --review "$TMPDIR/checked.html" -o "$TMPDIR/checked.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/later.mp4" --crop auto \
    --candidate "$movie" --start 270 --frames 75 \
    --review "$TMPDIR/ground.html" -o "$TMPDIR/ground.rnm"
cmp "$TMPDIR/checked.rnm" "$TMPDIR/tail.rnm"
python3 -B - "$TMPDIR" <<'PY'
import json, sys
from pathlib import Path
a, b = [json.loads((Path(sys.argv[1]) / (name + ".json")).read_bytes())
        for name in ("checked", "ground")]
assert a["replay_chain_sha256"] == b["replay_chain_sha256"]
assert a["pictures"] == b["pictures"]
assert len(a["inputs"]) == len(b["inputs"]) == 75
print(a["replay_chain_sha256"])
print(sum(x["pad"] == y["pad"] for x, y in zip(a["inputs"], b["inputs"])), "of 75 equal input rows")
PY
```

Checking each movie against the whole clip took about four seconds. Both
checks gave the same picture chain and the same measurements on every row.
The mean error changed only from 4.38364 to 4.38247, but the peak tile error
fell from 39.9375 to 25.46354. All 75 raw pictures now agreed.

```text
454236c1106d86fec61e3ee33daa128a54252b94f7143f55056a3b8ff6df1177
25 of 75 equal input rows
```

The bytewise replay check below, with `tail.rnm` as input, found eight
audio differences at 271, 273, 293, 300, 304, 329, 331 and 337. As a separate
continuation test we appended rows 345–389 from the source to the recovered
movie and replayed both. Those 45 subsequent pictures and audio frames all
agreed. These last 45 inputs were supplied for the check, never inferred.

```sh
tools/builder.sh run python3 -B -c '
import sys, tempfile
from pathlib import Path
from tools.video.movie_util import inspect_movie
from tools.video.pipe_client import PipeSession
from tools.sentar.emulator import append_inputs
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder, "continuation.rnm")
    path.write_bytes(sys.stdin.buffer.read())
    source = "runs/mario-3416.fm2"
    original = inspect_movie(source).pads
    assert len(inspect_movie(str(path)).pads) == 345
    append_inputs(path, 0, [a | (b << 8) for a,b in original[345:390]])
    cmd = ["/work/build/ratnes-dev"]
    rom = "/games/Super Mario Bros. (World).nes"
    with PipeSession(cmd, rom, movie=source) as a, PipeSession(cmd, rom, movie=str(path)) as b:
        assert a.skip_movie(345) == b.skip_movie(345) == 345
        bad_video, bad_audio = [], []
        for i in range(345,390):
            va, aa = a.step_movie()
            vb, ab = b.step_movie()
            if va != vb: bad_video.append(i)
            if aa != ab: bad_audio.append(i)
        print("Future picture differences",len(bad_video),bad_video[:10])
        print("Future audio differences",len(bad_audio),bad_audio[:10])
' < "$TMPDIR/tail.rnm"
```

## Independent Mesen recording

For a cross-check, Mesen 2.1.1 played the same opening with NTSC settings and
zero-filled RAM, without forcing a clock phase. We used the input polling callback
from [trace.lua](../compare/mesen/trace.lua) and replaced its RAM dump with
[write_picture](../compare/mesen/pictures.lua), writing `>I3` for RGB. We saved
the 270 frames as RGB24 at 60 Hz in a lossless FFV1 file. This step requires
the reference emulator and the same cartridge. The following commands start
with that capture, using the same `rom` and `TMPDIR` as above.

```sh
ffmpeg -nostdin -v error -i "$TMPDIR/mesen-local.mkv" \
    -vf 'scale=640:480:flags=neighbor,pad=854:480:106:0,noise=alls=6:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 24 "$TMPDIR/mesen-encode.mp4"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --refine 1 \
    --pads .,T,A,B,BA,R,RB,RBA,L,LB,LBA,RLB --beam 6 --lookahead 2 --progress 50 \
    -o "$TMPDIR/other.rnm" --review "$TMPDIR/other.html"
```

The detected rectangle was `106,0,640,480`. The palette and startup color
differed from ratnes, with 0/270 exact decoded pictures and a mean channel
error of 4.79552. The largest tile error was 73 at frame 0. The same edit on row
216 brought the candidate to the same raw picture chain as above.

We also compared both recovered movies against the original by replaying each
pair through two independent ratnes processes, byte for byte. In each case all
270 raw pictures matched. The emitted PCM audio differed on four frames, 240,
244, 246 and 268. Video equivalence on a finite clip guarantees neither sound
equivalence nor identical hidden machine state. Audio was not used in the search.

```sh
tools/builder.sh run python3 -B -c '
import tempfile, sys
from pathlib import Path
from tools.video.movie_util import inspect_movie
from tools.video.pipe_client import PipeSession
rom = "/games/Super Mario Bros. (World).nes"
movie = "runs/mario-3416.fm2"
command = ["/work/build/ratnes-dev"]
with tempfile.TemporaryDirectory() as d:
    result = Path(d, "new.rnm")
    result.write_bytes(sys.stdin.buffer.read())
    pads = inspect_movie(str(result)).pads
    actual = inspect_movie(movie).pads[:len(pads)]
    print("Pad match:", sum(x == y for x, y in zip(pads, actual)), len(pads))
    print("Final 75 pad match:", sum(x == y for x, y in zip(pads[-75:], actual[-75:])))
    with PipeSession(command, rom, movie=movie) as source, PipeSession(command, rom, movie=str(result)) as guess:
        bad_video, bad_audio = [], []
        for t in range(len(pads)):
            a, ax = source.step_movie()
            b, bx = guess.step_movie()
            if a != b:
                bad_video.append(t)
            if ax != bx:
                bad_audio.append(t)
        print("Differing raw pictures:", len(bad_video), bad_video[:40])
        print("Differing audio frames:", len(bad_audio), bad_audio[:40])
' < "$TMPDIR/other.rnm"
```

```text
Pad match: 245 270
Final 75 pad match: 51
Differing raw pictures: 0 []
Differing audio frames: 4 [240, 244, 246, 268]
```

### Does increasing the number of allowed inputs help?

We tried the same Mesen recording from power-on with a beam of eight and one
retrospective edit. A first list of 20 choices excluded opposing directions and
missed 74 pictures from row 196 onward. The current 46 choices with one step
of lookahead still missed 47 pictures starting at row 223. More pad choices
compete for the same few surviving branches. A poor candidate is weak evidence
against the recording.

With two steps of lookahead and the 46 choices, sentar reproduced **all 270**
raw pictures in about five minutes including the audit. It chose 223/270 original
bytes, including 29/75 during rows 195–269. The original value was among the
choices for all 270 rows. The audit found 10,128 individual substitutions across
269 rows. The same four audio frames differed as in the 12-choice experiment.
This recording influenced the defaults. A blind accuracy test would need
new recordings.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --refine 1 \
    --lookahead 1 --pads .,A,B,BA,T,S,U,D,L,R,LA,RA,LB,RB,LBA,RBA,UL,UR,DL,DR \
    --progress 50 -o "$TMPDIR/default.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --refine 1 \
    --lookahead 1 --progress 50 --review "$TMPDIR/wide-default.html" -o "$TMPDIR/wide-default.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --refine 1 \
    --lookahead 2 --progress 50 --review "$TMPDIR/two-step.html" -o "$TMPDIR/two-step.rnm"
```

### Dropping every second picture

We took just the even-numbered Mesen pictures before encoding. This left
135 samples covering 269 console frames. The last sample is at movie row 268,
so there is no constraint on row 269 and the movie stops before it.

```sh
ffmpeg -nostdin -loglevel error -i "$TMPDIR/mesen-local.mkv" \
    -vf "select='not(mod(n,2))',scale=640:480:flags=neighbor,pad=854:480:106:0,noise=alls=6:allf=t+u" \
    -fps_mode passthrough -pix_fmt yuv420p -c:v libx264 -crf 24 "$TMPDIR/mesen-30.mp4"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-30.mp4" --crop auto --refine 1 \
    --pads .,T,A,B,BA,R,RB,RBA,L,LB,LBA,RLB --beam 6 --lookahead 2 --progress 50 \
    -o "$TMPDIR/sampled.rnm" --review "$TMPDIR/sampled.html"
```

The raw pictures in ratnes matched on **135/135 sampled frames**. They differed
on 22 of the 134 unsampled frames, every odd frame from 225 through 267. The
candidate matched 244/269 original bytes. In particular the candidate held Right
on row 216, where the source released it. The difference was invisible at this
sampling phase. The original byte appeared in `possible` on every row but
was absent from `raw_possible` on row 216. It took a one-row change from
Right+B to B to recover the source pictures at the missing times.
In the audit, `inputs[216].flips.R` records `first_change` of 225 and
`first_sampled_change` of null. The review shows these two results separately.

```text
0/135 exact pictures, mean RGB error 5.07603, worst 8x8 error 73.0 at video frame 0
2412 replays preserving the sampled pictures, 257/269 inputs with alternatives. No cheating verdict.
2380 of these also preserve all 134 unsampled pictures.
```

## Simulated off-axis capture

Here the first 190 movie rows were supplied to reconstruct the starting state.
The next 75 were held out. The clip lost eight rows at each edge, was skewed,
blurred, color-adjusted, given noise and encoded with H.264. The four screen
corners were supplied. The recovered movie gave 75/75 original raw pictures,
56/75 of the original pad bytes and a mean absolute RGB error of 10.66422 against
the decoded recording. The raw picture chain, starting with an empty digest after
the prefix, was `6fe7b311c69a7581988a626f6d98750885726b85eff7cabff886da683488f2ed`.
This was a synthetic distortion of rendered frames. No physical TV was tested.

```sh
python3 -B tools/video export "$rom" -m "$movie" -o "$TMPDIR/play.mkv" \
    -p lossless --scale 1 --aspect square --no-audio --start 190 --duration 120f --ratnes-cmd "$pipe"
ffmpeg -nostdin -v error -i "$TMPDIR/play.mkv" \
    -vf 'crop=256:224:0:8,scale=768:540:flags=neighbor,perspective=58:24:724:40:42:510:731:497:sense=destination:interpolation=cubic,gblur=sigma=0.8,eq=brightness=0.025:contrast=0.94:saturation=0.85,noise=alls=10:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 23 "$TMPDIR/oblique.mp4"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/oblique.mp4" \
    --corners 58,24,724,40,42,510,731,497 --overscan 8 --prefix "$movie" --start 190 \
    --frames 75 --pads .,A,B,BA,R,RB,RBA,L,LB,LBA,RLB --beam 8 --lookahead 2 \
    --progress 20 --refine 2 -o "$TMPDIR/tv.rnm"
```

## Testing a specific input restriction

Fix the exact state after playing the first 195 rows of the source. Take **only**
pictures 195 and 196 of the lossless clip. Try every pair of player-one bytes,
with player two idle and inputs held for whole frames.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/play.mkv" --prefix "$movie" \
    --start 195 --skip 5 --frames 2 --exhaustive 0 --progress 1 \
    --pads no-opposites -o "$TMPDIR/noopp.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/play.mkv" --prefix "$movie" \
    --start 195 --skip 5 --frames 2 --exhaustive 0 --progress 1 \
    --pads all --max-states 16384 -o "$TMPDIR/alltwo.rnm"
```

The first command intentionally exits 1. None of the 144 × 144 pairs without
opposing directions matched both pictures. With all 256 × 256 pairs, **2,048**
matched. The possible values in row 195 were `c0 c2 c4 c6 d0 d2 d4 d6` in hex.
Every one has both Left and Right set. Row 196 still allowed every byte.
The 65,792 trials include the 256 first steps and 65,536 second steps.
This tested a consequence of the supplied opening, player and timing model for
a published tool-assisted movie. Changing any of those assumptions requires a
new search. This does not establish the provenance or category of a recording.

### Does it survive the encoder?

Repeat on the noisy H.264 intro. This time the image comparison budget permits
an absolute difference of 72 in each 8-bit channel, with up to 200 pixels outside
that bound in each picture. These values were chosen **after measuring** this
clip against its source, including the two test pictures. The original had 179 and
183 such pixels. This demonstrates separability at this tolerance. It does not
calibrate a general detector. A new investigation should set the tolerance on
independent footage from the same capture setup before testing the disputed clip.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/intro.mp4" --crop auto --prefix "$movie" \
    --start 195 --skip 195 --frames 2 --exhaustive 72 --outliers 200 --progress 1 \
    --pads no-opposites -o "$TMPDIR/noisy-noopp.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/intro.mp4" --crop auto --prefix "$movie" \
    --start 195 --skip 195 --frames 2 --exhaustive 72 --outliers 200 --progress 1 \
    --pads all --max-states 16384 -o "$TMPDIR/noisy-all.rnm"
```

With this budget the restriction again had no match at row 196. Without it the
search returned the same 2,048 pairs and the same eight possibilities on row 195.
The two decoded pictures each differed at 61,018 of 61,440 pixels from the
replay, so requiring exact RGB equality would have missed the source too.

### How much does the tolerance matter?

To measure sensitivity without selecting one narrow budget, repeat with enough
headroom for **every** pair and minimize the necessary outlier budget over
complete histories. This larger search held 31,232 distinct final states.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/intro.mp4" --crop auto --prefix "$movie" \
    --start 195 --skip 195 --frames 2 --exhaustive 72 --outliers 512 --progress 1 \
    --pads all --max-states 32768 --review "$TMPDIR/margin.html" -o "$TMPDIR/margin.rnm"
```

```text
65536 matching histories, 2/2 inputs with alternatives. No cheating verdict.
Smallest per-picture outlier budget is 183. Without opposing directions, 222.
Matching histories include 0 to 2 inferred rows with opposing directions.
```

Of the 65,536 pairs, 20,736 have no opposing directions. At a fixed tolerance
of 72, increasing the outlier budget can only add matches.

| Allowed outlier pixels per picture | Conclusion for these two pictures |
| --- | --- |
| 0–182 | No pair fits. |
| 183–221 | Every matching pair contains at least one opposing input. |
| 222 or more | At least one pair without opposing inputs fits. |

The gap is only **39 pixels** on a 61,440-pixel screen. The setup, initial state,
timing and image model matter. These counts are properties of the fixed experiment.

### A calibration failure

We kept the channel tolerance at 72 and tried learning the pixel budget from
the 35 previous pictures in the Mesen recording. We replayed the known idle
inputs on rows 160–194 and took the largest observed outlier count, **166**.
The detected crop was the same throughout. Only the last two calibration
pictures had any outliers, with counts of 163 and 166.

```sh
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --prefix "$movie" \
    --start 160 --skip 160 --frames 35 --exhaustive 72 --outliers 61439 --pads . \
    -o "$TMPDIR/calibration.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --prefix "$movie" \
    --start 195 --skip 195 --frames 2 --exhaustive 72 --outliers 166 --progress 1 \
    --pads all --max-states 32768 -o "$TMPDIR/heldout.rnm"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/mesen-encode.mp4" --crop auto --prefix "$movie" \
    --start 195 --skip 195 --frames 2 --exhaustive 72 --outliers 512 --progress 1 \
    --pads all --max-states 32768 --review "$TMPDIR/mesen-margin.html" -o "$TMPDIR/mesen-margin.rnm"
```

The second command exits 1 with `No match under the specified constraints at
movie frame 196`. **Every pair, including the source pair, was rejected.**
Sixteen calibration frames (177–192) were solid colors before encoding. Earlier
footage can be unrepresentative even in the same recording a few frames away.

The last command measures the gap after this failure. The smallest budget was
**179** with unrestricted inputs and **217** without opposing directions.
The calibration missed by 13 pixels. Adjusting the bound after seeing these
numbers would fit the example, but would give no estimate of the false positive
rate. Use representative known controls, including ordinary legal runs, to
measure that rate before making any decisions about a run.

### A control with no opposing directions

Repeat the Mesen capture with exactly one change to the source. After decoding
the FM2, set `pad_rows[195] = (0x82, 0)` instead of `(0xc2, 0)`, releasing
Left while holding Right+B. None of the 270 input rows now have opposing
directions. The two uncompressed Mesen recordings first differ at picture 196.
Use the same noise and encoder settings as before.

```sh
ffmpeg -nostdin -v error -i "$TMPDIR/control-local.mkv" \
    -vf 'scale=640:480:flags=neighbor,pad=854:480:106:0,noise=alls=6:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 24 "$TMPDIR/control-encode.mp4"
python3 -B tools/sentar --builder "$rom" "$TMPDIR/control-encode.mp4" --crop auto --prefix "$movie" \
    --start 195 --skip 195 --frames 2 --exhaustive 72 --outliers 512 --progress 1 \
    --pads all --max-states 32768 --review "$TMPDIR/control-margin.html" -o "$TMPDIR/control-margin.rnm"
```

| Recording | Minimum budget, all pairs | Minimum budget, no opposites |
| --- | ---: | ---: |
| Noisy ratnes, original | 183 | 222 |
| Noisy Mesen, original | 179 | 217 |
| Noisy Mesen, control | 174 | 174 |

At the 200-pixel budget selected on ratnes, both versions of the Mesen
recording admit a replay. Only the control admits a replay with no opposing
directions. This is one controlled pair of examples, with a known opening and
a single changed button. It cannot establish how a recording was produced.

## A second game and two controllers

We used [the Battletoads movie](../../runs/battletoads-3349.rnm) and its
nondefault power-on dot offset. The ZIP on the builder contains one image with
SHA-256 `2cc2a9afae9b9e875f0fd2f36affb615d81ce4301dbf530336fc23add999e63d`.
We sampled a 380-frame segment starting at movie row 2470. As in the earlier
experiments, `--prefix` was cut before each test segment.

<details>
<summary>Make the source video with a ZIP already on the builder</summary>

```sh
tools/builder.sh run python3 -B -c '
import sys, tempfile, zipfile, zlib
from pathlib import Path
from tools.video.pipe_client import pixels_to_rgb24, PipeSession
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp, "toads.nes")
    with zipfile.ZipFile("/games/nes-zips/Battletoads (USA).zip") as archive:
        path.write_bytes(archive.read("Battletoads (USA).nes"))
    with PipeSession(["/work/build/ratnes-dev"], str(path), movie="runs/battletoads-3349.rnm") as pipe:
        assert pipe.skip_movie(2470) == 2470
        compressor = zlib.compressobj(1)
        for i in range(380):
            video, _ = pipe.step_movie()
            sys.stdout.buffer.write(compressor.compress(pixels_to_rgb24(video, pipe.lut)))
        sys.stdout.buffer.write(compressor.flush())
' | python3 -B -c 'import sys, zlib
stream = zlib.decompress(sys.stdin.buffer.read())
assert len(stream) == 380 * 256 * 240 * 3
sys.stdout.buffer.write(stream)' | ffmpeg -nostdin -loglevel error -f rawvideo -pix_fmt rgb24 -s 256x240 -r 60 -i pipe:0 -c:v ffv1 -pix_fmt bgr0 "$TMPDIR/toads.mkv"
ffmpeg -nostdin -v error -i "$TMPDIR/toads.mkv" \
    -vf 'scale=640:480:flags=neighbor,pad=854:480:106:0,noise=alls=6:allf=t+u' \
    -pix_fmt yuv420p -c:v libx264 -crf 24 "$TMPDIR/toads-encode.mp4"
```
</details>

### A dark border inside the game

Player two is idle during rows 2511–2554. FFmpeg's original active rectangle
was `126,32,620,448`, treating 20 dark columns and 32 dark rows inside the game
as extra padding. Sentar now checks the opposite edges for a centered screen.
It recovered `106,0,640,480`. The mean RGB error fell from 53.09376 to
15.66614 using the same default beam and one refinement pass. The candidate
still deviated from the original on 26 of 44 raw pictures starting at row 2529.
This illustrates why a lower full-screen error alone is insufficient.

```sh
cart='/games/nes-zips/Battletoads (USA).zip'
run=runs/battletoads-3349.rnm
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 41 --frames 44 --start 2511 --refine 1 --progress 10 \
    --review "$TMPDIR/fixed.html" -o "$TMPDIR/fixed.rnm"
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 41 --frames 44 --start 2511 --pads .,R,RU,U,B --lookahead 12 \
    --refine 3 --progress 10 --review "$TMPDIR/solo12.html" -o "$TMPDIR/solo12.rnm"
```

### Joint input recovery

Both players act during rows 2551–2580. We supplied three pad values per
controller, for nine possible pairs per step. With the two-step forecast and
two refinement passes, only 4/30 raw pictures and 12/30 input pairs matched
the source. Changing the input on row 2551 first affected picture 2555.

```sh
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 81 --frames 30 --start 2551 --pads .,R,RA --pads2 .,R,RA \
    --refine 2 --progress 10 --review "$TMPDIR/duo.html" -o "$TMPDIR/duo.rnm"
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 81 --frames 30 --start 2551 --pads .,R,RA --pads2 .,R,RA \
    --lookahead 5 --refine 3 --progress 10 --review "$TMPDIR/duo5.html" -o "$TMPDIR/duo5.rnm"
```

### A wider beam and a local error bound

We chose short lists containing the known inputs and compared a wider beam
with backtracking. The tile bound of **35 was selected after seeing** worst
tile errors of 31.83333 and 32.10938 in the successful wider-beam replays.
These experiments use the same two segments throughout.

```sh
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 41 --frames 44 --start 2511 --pads .,R,RU,U,B \
    --lookahead 1 --beam 32 --audit --progress 10 --review "$TMPDIR/solowide.html" -o "$TMPDIR/solowide.rnm"
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 41 --frames 44 --start 2511 --pads .,R,RU,U,B \
    --backtrack 35 --audit --progress 500 --review "$TMPDIR/solodfs.html" -o "$TMPDIR/solodfs.rnm"
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 81 --frames 30 --start 2551 --pads .,R,RA --pads2 .,R,RA \
    --lookahead 1 --beam 32 --audit --progress 10 --review "$TMPDIR/duowide.html" -o "$TMPDIR/duowide.rnm"
python3 -B tools/sentar --builder "$cart" "$TMPDIR/toads-encode.mp4" --crop auto \
    --prefix "$run" --skip 81 --frames 30 --start 2551 --pads .,R,RA --pads2 .,R,RA \
    --backtrack 35 --audit --progress 500 --review "$TMPDIR/duodfs.html" -o "$TMPDIR/duodfs.rnm"
```

We replayed the original and recovered movies through separate ratnes
processes, skipped the known prefix in both and compared each raw output
byte for byte. Input equality means both controller bytes match on that row.

| Clip | Search | Identical raw pictures | Original input rows |
| --- | --- | ---: | ---: |
| One player | Default beam, one edit | 18/44 | 13/44 |
| One player | Five choices, forecast 12, three edits | 18/44 | 10/44 |
| One player | Five choices, beam 32 | **44/44** | 33/44 |
| One player | Five choices, backtracking | **44/44** | 25/44 |
| Two players | Nine pairs, forecast 2, two edits | 4/30 | 12/30 |
| Two players | Nine pairs, forecast 5, three edits | 3/30 | 10/30 |
| Two players | Nine pairs, beam 32 | **30/30** | 29/30 |
| Two players | Nine pairs, backtracking | **30/30** | 29/30 |

On the first clip, both successful replays had a mean RGB error of 8.81452.
The original byte appeared among the individually tested alternatives on
only 38/44 rows for the wide beam and 37/44 for backtracking. Several changes
can preserve the entire picture sequence together even when each would
change the pictures on its own. The two-player searches returned the same
movie, with a mean error of 8.94479. Both recovered all 30 player-two bytes
and 29 player-one bytes. The remaining row, 2558, admitted the original input
in the individual audit.

With audit and review, the wide beam took about 56 and 49 seconds on the
shared builder. Backtracking took about 21 and 20 seconds. It tested just 98
and 1,658 branches before finding its first witnesses. The times include
replaying the prefix and rechecking a movie from power-on. Neither search
enumerated all possible histories.
