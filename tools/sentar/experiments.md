# What can sentar recover?

These are small, reproducible experiments on a **known** source movie.
They measure recovery on this run with a tuned pad alphabet. We used recordings
from ratnes and Mesen and checked the results with the development build of
ratnes. Generalization to other games, speedruns and real cameras is untested.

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
