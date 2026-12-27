# sentar

**sentar** runs ratnes backwards in one limited sense. Give it a ROM and a recording.
It tries different controller inputs in the real emulator, writes a playable
[`.rnm`](../../docs/movie-format.md) and checks that movie again from power-on.
It writes a JSON report beside the movie, including where the pictures disagree
and which other inputs the search found.

A match establishes that a replay fits the measured pictures under the stated
assumptions. A human, a script and an edited recording can produce the same pictures.
A mismatch can come from timing, an unmodelled button combination, a different ROM,
power-on state, palette, camera or a search that discarded the right branch.
**Never use a match or a mismatch alone to accuse a player.**

## Choose the evidence

| What you have | What to try | Output |
|---|---|---|
| A recording and matching ROM | `python3 tools/sentar game.nes capture.mp4 --frames 120 -o guess.rnm` | A beam-search hypothesis checked by fresh replay |
| A clean, long emulator capture | Add `--track 0 --keep-prefix --fps native` | A movie matching the measured pixels up to the first unresolved mismatch |
| A known opening somewhere in a stream | `python3 tools/sentar sync game.nes video.mp4 --prefix opening.rnm -o times.json` | Candidate video and movie rows and presentation times |
| A readable controller display | Add `--display profile.json` | A movie based on the display with gaps identified |
| A possible source TAS | `python3 tools/sentar scan game.nes clip.mp4 --tas reference.fm2 -o scan.json --review scan.html` | Intervals to review against a supplied movie |

### A complete public recording

With [Kryisu’s recorded 4:57.976](https://archive.org/details/4-57_20261130),
the visible controller and frame counter let sentar reconstruct a full game.
The first 11 movie rows were assumed idle. The profile read 19,180 distinct
controller rows, with 264 repeated pictures and 296 gaps. A fresh replay
reached the ending with 107,850 points. The [display profile](examples/kryisu.json)
describes this particular video layout and counter font.

```sh
python3 tools/sentar 'Super Mario Bros. + Duck Hunt (USA).nes' '4 57.mp4' \
  --skip 74 --start 11 --display tools/sentar/examples/kryisu.json \
  --beam 2 --lookahead 8 -o recovered.rnm --review recovered.html
```

The standalone Super Mario Bros. ROM with a different title wait reached 8-2
before diverging. The cartridge, menu inputs and start time matter even when the
opening level looks identical.

[Experiments and reproduction commands](experiments.md) include 270-frame
recoveries from ratnes and Mesen, a simulated off-axis recording, a two-player
clip and an exhaustive test of whether two pictures require opposing directions.

## Start with a short clip

Run from the repository root with Python 3.9+, FFmpeg and ffprobe. No Python packages
are needed. Use a local Linux ratnes executable via `--ratnes PATH`, `$RATNES` or
the normal build directory. The ROM can also be a ZIP containing a single
`.nes` file. sentar records both hashes and binds the movie to the cartridge.
Use a checked executable for untrusted inputs.

For a complete example without a commercial game, try the
[12-frame test cartridge](experiments.md#when-the-buttons-are-visible).

```sh
python3 tools/sentar game.nes capture.mp4 --frames 120 --refine 1 -o guess.rnm --review guess.html
python3 tools/video export game.nes -m guess.rnm -o replay.mp4
```

On a Mac with the project's [builder](../builder.sh), build once and then run
sentar with `--builder`. It decodes locally and sends just the selected screen
pictures, timestamps, video hash and search parameters to one builder session.
Keep recordings and outputs outside the checkout if you want the original
files to stay local. Use trusted inputs with the development
build and set `TMPDIR` on a volume with room for the compressed frame cache.

```sh
tools/builder.sh dev
python3 tools/sentar --builder /games/game.nes capture.mp4 --frames 120 --refine 1 -o guess.rnm
```

By default the ROM and optional movie paths refer to files already on the
builder. Use `--send-rom`, `--send-prefix` or `--send-candidate` to transfer the
corresponding local file to that builder. Each flag sends the **entire** file,
including every member of a ZIP or any unused rows of a movie. The worker checks its SHA-256 and
stores it in the sandbox's temporary directory. Keep ROMs outside the checkout.
As usual, the builder also copies the working tree with its normal exclusions.

```sh
export TMPDIR="$(mktemp -d "$HOME/nas/mini/scratch/sentar.XXXXXXXX")"
python3 tools/sentar --builder --send-rom ~/games/game.nes ~/Movies/capture.mp4 \
    --frames 120 --crop auto --refine 1 -o "$TMPDIR/opening.rnm" --review "$TMPDIR/opening.html"
python3 tools/sentar --builder --send-rom ~/games/game.nes ~/Movies/capture.mp4 \
    --prefix "$TMPDIR/opening.rnm" --send-prefix --skip 120 --frames 120 --crop auto \
    --refine 1 -o "$TMPDIR/extended.rnm" --review "$TMPDIR/extended.html"
```

This continuation assumes adjacent clips at one picture per console frame.
Check the timestamp map and crop for each clip. A different opening that looks
equally good can change later play. Rerun a longer overlapping interval if the
second clip diverges. The shared builder normally times out after 900 seconds.
Start with short clips, especially with a large alphabet or `--refine`.

All output files must be new. `--report PATH` moves the JSON. All indices are zero-based.
The movie includes the known opening. Inferred rows start at `start_frame` in the report.
Run `python3 tools/sentar --help` for all arguments.

### Align the start

The first selected picture is the **output of the first unknown input**. By default
that is movie row 0. For a clip taken in the middle of gameplay, supply the known
opening. No input after the requested prefix is used.

```sh
python3 tools/sentar game.nes clip.mkv --prefix opening.fm2 --start 190 \
    --frames 75 --pads .,A,B,BA,R,RB,RBA,L,LB,LBA --beam 8 --lookahead 2 -o segment.rnm
```

- `--skip N` discards N **video pictures** first. `--frames N` takes exactly N more.
- `--start N` supplies N **console frames** of idle input. With `--prefix`, it instead
  uses the first N frames of an RNM or FM2 movie. Omitting N uses the entire prefix.
  ratnes checks the ROM binding and writes the power-on settings. Use frame movies
  that [pipe can record](../../docs/pipe-protocol.md), without cycle events.
- `--find-start N` tries 0 through N additional idle frames against up to eight
  initial steps, assuming no input in the sample. It takes the earliest tied offset.
  A frozen title screen can leave many offsets tied. An arbitrary mid-game state
  cannot in general be recovered this way.
- `--pads` is the alphabet of allowed controller bytes. Use `.` for idle and
  combinations of `RLDUTSBA` for Right, Left, Down, Up, Start, Select, B, A.
  The default `--pads common` tries 46 choices. These include any zero, one or two directions
  with any combination of A and B, plus Start alone and Select alone.
  `--pads all` includes all 256 bytes. `--pads no-opposites` tries all 144 bytes without
  Left+Right or Up+Down. This is a search restriction, not a judgment about a
  controller or a category. No resets, subframe inputs or game-specific RAM rules
  are inferred.
- Player two stays released by default. `--pads2` takes the same choices as
  `--pads` and tries their Cartesian product. For example, `--pads .,R,RA
  --pads2 .,R,RA` tries nine pairs per state and frame. Using `all` on both
  tries 65,536 pairs **per state and frame**. Start with small sets.
  With two players, the report writes each joint input as `P1/P2`, such as
  `R......./.......A`. Keep these pairs together. An opposing row is one on
  which at least one player holds an opposing pair on their own controller.

### Handle a recording

```sh
python3 tools/sentar game.nes phone.mp4 --skip 15 --frames 90 \
    --corners 145,67,1150,85,130,660,1152,670 --overscan 8 --shift 1 \
    --ignore 0,0,256,24 --jitter 1 -o attempt.rnm
```

- `--crop auto` asks FFmpeg to detect black bars over up to 300 pictures.
  If the opposite edges imply a centered 4:3 or square-pixel viewport within
  four pixels, sentar can put back small asymmetric black margins belonging
  to the game. This assumes ordinary centered padding.
  Inspect the resulting `settings.crop`. A dark game can fool the detector.
  Use `--crop X,Y,W,H` for known borders, or `--corners` for the four fixed corners of
  a TV, in source pixels ordered top left, top right, bottom left, bottom right.
  FFmpeg rectifies and area-resamples the screen to 256×240.
- `--overscan 8` maps a 224-line picture to rows 8–231. Repeat `--ignore X,Y,W,H`
  for internal overlays in NES coordinates. `--shift N` allows up to N pixels of
  per-picture translation and excludes that margin on each side. It can hide real
  motion, so leave it off for stable recordings.
- By default, presentation timestamps relative to the first selected picture are
  rounded to the nearest console frame at the [region rate](../video/presets.py).
  A 30 Hz video can leave every second input unseen. The search branches on those
  steps too. Multiple observations of one step must all fit. Use `--fps native` for
  one picture per step or `--fps 60000/1001` to replace incorrect timestamps.
  `--raw` takes a headerless 256×240 RGB24 file at native rate unless overridden.
- `--jitter N` lets the count of emulated frames deviate from the timestamp map
  by at most N. At each observed step after the first, it can repeat the previous
  picture or advance two frames holding the same input. Both cost a penalty.
  This handles occasional duplicates or drops with misleading timestamps. It
  does not model edits, rolling shutter, interlacing or blended frames.

### Check or improve an existing movie

Use `--candidate` to measure an existing RNM or FM2 against a recording.
This is useful for checking a recovery made in chunks, measuring errors on a
known control recording, or doing a later audit without repeating the beam search.

```sh
python3 tools/sentar game.nes capture.mp4 --candidate guess.rnm --frames 120 \
    --review checked.html -o checked.rnm
python3 tools/sentar game.nes clip.mkv --candidate guess.rnm --start 190 --frames 75 \
    --refine 1 -o revised.rnm
```

The supplied movie determines the initial state and the inputs to compare.
The first selected picture corresponds to row `--start` (default 0). The output
includes the opening through the final comparison. Later rows are omitted.
Use ordinary gamepad inputs without resets or other commands in the selected
rows. The timing must be fixed. A previous run with `--jitter` may have a
different mapping. This mode takes the place of `--prefix`, the initial search
and automatic start detection.

By itself, this checks just one movie and records its actual controller bytes.
Even a poor fit can exit 0. Compare `pictures` and the visual review.
`--audit` checks alternatives and `--refine N` can also change the supplied
inputs in the output copy. In those cases the chosen pad lists must include
every candidate input in the segment. On the builder, use `--send-candidate`
for a local file. The report records the source movie's `candidate_sha256`.

## What the search establishes

**Beam search** is the default. Every branch uses [ratnes pipe](../../docs/pipe-protocol.md)
to restore a complete state, apply a candidate pad and render the picture. The score is
the sum over compared RGB channels of the absolute difference after discarding the low
bit, capped at 56 per channel to limit outliers. A nonidentical picture costs at least
one. A timing edit costs 1,680. For registration, a sparse sample picks the shift.
When states coincide, equally good incoming histories share the same future.

`--beam 8` keeps eight states per step. A held-input forecast of `--lookahead 2`
steps helps with delayed reactions. Forecast costs halve at each step and affect only
pruning. Ties favour fewer timing edits, then fewer rows with opposing directions,
then fewer button changes and held buttons.
Expect roughly pictures × beam × pad choices × (1 + lookahead) frame evaluations
at native rate. A wider beam and a more focused pad list can help. The best result
may still be a poor fit. Even one surviving history does not imply uniqueness.
For very large expansions, beam mode ranks candidates in batches of
`--max-states` distinct states (at least twice the beam width), carrying the
current best into the next batch to limit memory. This extra pruning can affect
the result. The report counts these events in `search.batch_prunes`.

**Backtracking** looks for a single movie within an explicit local error bound.
It can recover a sequence the beam prunes too early. It can also spend its
entire budget trying to explain a difference caused many frames earlier.

```sh
python3 tools/sentar game.nes clip.mp4 --start 12 --frames 60 \
    --pads .,R,RA --backtrack 25 --max-trials 20000 --audit -o first.rnm
```

With `--backtrack T` every 8×8 tile on every observed picture must have a
mean absolute RGB channel error of at most T, using the original 8-bit values.
Only unmasked pixels count, even in partially visible tiles. Zero means exact
normalized RGB. The first shift that fits is used, trying zero first. Pick T
from representative footage with known inputs and check `worst_tile_mae` in the
report. Too loose a bound can hide motion and allow many misleading replays.

The search tries holding the previous input first, then small button changes.
It goes back one row when all continuations fail. It remembers failed
states by exact saved bytes and step. `--max-states` limits the combined stack
and failed state cache. Older failures can be evicted, but the stack needs one
entry per console step. `--max-trials` limits tested branches, excluding the
optional audit. `--progress` counts trials during backtracking. Start and timing
must be fixed. This mode accepts `--audit` and excludes `--refine`, `--outliers`,
`--jitter` and `--find-start`. A successful run stops at the first witness.

**Looking back.** `--refine N` can fix a choice whose effect first appeared long
after the beam discarded it. Holding the timing map and all other inputs fixed, try
every allowed substitution in every inferred movie row. Replay its suffix until it
rejoins the original savestate, reaches the end or cannot beat the best loss even
with a perfect remaining suffix. If two trials reach identical saved bytes at
the same row, their remaining costs and first later picture differences can be
reused. The cache is cleared after each edit. Apply the best strict improvement and repeat up to
N changes. This is a local search. It can miss fixes requiring several changes at
once. Each pass takes up to a quadratic number of frame steps in the clip length,
times the number of pad choices. Use short clips.

`--audit` checks each single-row substitution against **raw emulated pictures**
through the end of the clip, including unobserved frames. It stops on a different
sampled picture or exact state reconvergence. This runs automatically after refinement.
Each alternative in this mode is a witness for one change to the chosen movie.
The test is stricter than looking alike after capture. The last input of a game
with delayed reactions can remain completely unknown.

For a closer look, `inputs[i].flips` records single-button toggles allowed by
the pad lists. `first_change` gives the first movie row whose raw pixels would
change if you flipped just that button on `inputs[i].frame` and left all later inputs
unchanged. `first_sampled_change` counts only rows with a recorded picture.
A null value means no effect on those pictures through the end of the clip.
Missing buttons were outside the search choices. This measures sensitivity
of the selected replay, including any changes masked by overscan or noise.
It cannot establish that a particular button was necessary in every replay.

When there are gaps, `history_scope` is `sampled_edits`. An edit in `possible`
preserves all emulated pictures at recorded times. The subset in `raw_possible`
also preserves the missing pictures. The review marks choices in the difference
with an asterisk. For example, in a 30 Hz recording an edit may affect only
the pictures between samples. No amount of denoising can recover that evidence.

**Exhaustive mode** is for short, well-aligned clips.

```sh
python3 tools/sentar game.nes lossless.mkv --start 7 --frames 5 \
    --pads .,A,B --fps native --exhaustive 0 -o exact.rnm
```

`--exhaustive T` retains every history satisfying a hard bound of T on **each**
unmasked 8-bit RGB channel on every picture. Zero means exact normalized RGB.
`--outliers N` allows up to N pixels per picture to exceed T. A pixel counts once
even if all three channels differ. The best shift minimizes the number of outliers.
Each pad history counts once regardless of how many shifts fit. Timing and start
must be fixed. Equal complete
savestates share all future trials, with a graph of incoming edges for counting and
finding alternatives. A picture alone never identifies a state. This can grow
exponentially. Exceeding `--max-states` stops the run as inconclusive. This is a
finite search in Python, outside the formal proofs of the emulator.

### Check a proposed restriction

For a short clip, try `--pads all --exhaustive T --outliers N`. Set T and N from
other footage of the same setup before testing the disputed clip. The
`constraints` object in a successful exhaustive report gives the following.

- `minimum_outliers` is the smallest **per-picture** pixel budget at tolerance
  T that allows any history. This is the maximum over pictures for the chosen
  replay, minimized over matching histories. The replay attains it.
- `minimum_outliers_without_opposites` repeats the calculation excluding every
  row with Left+Right or Up+Down. A null value means none fit within N.
  `histories_without_opposites` counts such histories at the original budget N.
- `min_opposing_frames` and `max_opposing_frames` bound the number of rows
  containing either opposing pair across whole histories. `forced_opposing_rows`
  gives the specific rows on which all histories agree that a pair occurred.
  A pair might be required somewhere even if its exact position is uncertain.

These conclusions apply only to the inferred segment, allowed pads and initial
state, and only within the timing and image bounds. If no history fits at all,
the model itself failed to explain the pictures. No conclusion about a particular
restriction follows. See the [measured example](experiments.md#testing-a-specific-input-restriction).

## Read the report

Add `--review guess.html` for a self-contained, offline visual comparison.
Use the arrow keys or click the error bars. Each bar represents the highest
8×8 tile error in one interval, up to 16 intervals over the clip. The display
opens at the largest error and shows the registered recording, verified replay
and amplified channel differences. Excluded pixels are gray. The illustrated
pad starts on that movie row, which may affect a later picture.

The controller history below the pictures includes **every** inferred row.
Click a column, use the slider or type a movie row to inspect it. Stripes mean
the reported alternatives disagree on a button. Orange marks a missing picture.
Browsing inputs keeps the picture panels fixed. Choose “Back to shown picture”
to return to the associated input. For two controllers, switch players to
inspect each button history. Alternatives still show both players together.
In exhaustive mode, if every matching history requires opposing directions
on specific rows, a button below the history cycles through those rows.
It selects the corresponding picture too when it is in the gallery.
The HTML embeds screen images and inputs.
The JSON contains measurements for **every** picture and no images.

- Exit 0 and `status: replayed` mean a new ratnes process replayed the movie and
  matched the search's chain of raw frame hashes, final saved bytes and picture
  score. This check is against the search. Inspect the actual recording errors.
- Exit 1 and `no_match` mean exhaustion of the chosen model. For backtracking,
  `search.stopped_at_step` is the first step no branch could reach successfully.
  Exit 3 with `state_limit` or `trial_limit` means an incomplete search.
  Both exits produce a report without a movie. Exit 2 indicates a usage, decoding
  or replay error.
- `pictures` maps each video frame to a movie row, with the applied shift,
  differing pixel count, mean absolute channel error (MAE), maximum channel error
  and worst 8×8 tile MAE and origin. These use full precision. A small screen-wide
  error can still hide a visibly misplaced sprite. Inspect the worst frames.
- `inputs` lists the chosen pad and the possible pads at each inferred row.
  `common` indicates the value of each bit across these choices in `RLDUTSBA`
  order. A dot means released, a letter pressed and `?` unknown.
  These are marginal sets. Mixing choices from separate histories may fail.
  `histories` counts matching input strings in exhaustive mode. In beam mode it
  counts retained histories tied in loss, slip count and length, including distinct
  alignments. In unaudited backtracking, `first_match` reports just the chosen
  witness. In a simple movie check, `candidate` reports just the supplied rows.
  The value one says nothing about uniqueness. With `--audit` or
  `--refine` it instead counts the chosen movie plus
  individual substitutions preserving its sampled raw pictures. In that case
  `refinement.raw_histories` counts replays preserving every picture. Check `history_scope`
  for the distinction. Counts are decimal strings or hexadecimal for very large counts.
- The report also records the search limits, input alphabet, screen geometry and
  SHA-256 hashes of the video, ROM, prefix if any, executable and resulting movie.
  `capture_sha256` identifies the normalized input to the solver. Hash each
  relative timestamp (little-endian binary64 seconds, −1 for native rate)
  followed by that picture's 256×240 RGB24 bytes, in sequence, with a single
  SHA-256 digest. The builder and client must agree on this hash.

## Tests

```sh
tools/builder.sh run env RATNES=/work/build/ratnes-dev python3 -B -m unittest discover -v -s tests -p 'test_sentar.py'
python3 -B -m unittest discover -v -s tests -p 'test_sentar.py' -k SentarVideo
```

The first command drives real ratnes with synthetic cartridges made by the test harness.
The second includes FFmpeg coverage on machines where the builder lacks it.
