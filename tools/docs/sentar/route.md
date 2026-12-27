# Search an SMB route from power-on

`sentar route` has two entry points. For a short 1-1 clip, it can measure the
recording directly. For a long run, supply measurements and a search plan.
In both modes Sentar starts at reset, searches for controller inputs, records
an RNM and plays that RNM in a second instance of Ratnes. Neither mode takes
a reference movie, a savestate or RAM edits.

Use the standalone cartridge identified by the SHA-256 in
[`lifts/smb.json`](../../sentar/lifts/smb.json). The Linux machine that runs
Ratnes also needs Python 3 and a C compiler for the existing
[SMB lift](../../lift/exact/lift.h). FFmpeg and FFprobe are used on the video
side. Use a new output directory for each experiment.

## Try the automatic opening

Start with the first picture showing 400 in 1-1. For a 30 fps recording whose
first such frame is 920, this selects about five seconds.

```sh
python3 tools/sentar route game.nes --video run.mp4 --skip 920 --frames 156 \
  --crop 0,0,768,720 --pictures --states --probe 2 -o opening
```

The crop is an example. Replace it with the gameplay rectangle in your file.
Use `--corners` for a perspective view, or `--raw --fps 30` with already
rectified 256×240 RGB24 pictures. With compressed video the default uses
presentation timestamps. Raw input defaults to one picture per emulated
frame. An emulator capture with exact frame cadence can use `--fps native`.
Check the resulting pictures even if all RAM checks pass.

The opening detector looks for small Mario and ground scroll in 1-1. A
contrast detector helps with dark TV pictures. A short sprint on the same
cartridge estimates the movement of the camera, with at most four ticks of
correction to the recording clock. A repeated picture can map to the same
tick. The search assumes forward running, broadens the possible controls
near the first pipe, and renders an extra row so the final measured sprite
can be displayed. The automatic path is limited to the first 501 nominal
NTSC pictures. Waiting, a different route, a different character size or a
curved CRT can require different measurements.

For the repository builder, put `--builder` on the command and use a ROM path
already inside its sandbox. The host transfers the measurement plan. To
select a particular build use `--ratnes /work/build/ratnes-fast` if available.

## Search longer sections

The first command writes `measurements.json`. Use the same file to repeat
the search, examine the timing choices or add more stages.

```sh
python3 tools/sentar route game.nes --plan opening/measurements.json \
  --states --pictures --lift-probe 6 --probe 2 -o audited
```

The plan is JSON. It consists of `version` (1), `boot` (neutral ticks before
Start), `observations` (named arrays of measurements), and `stages` (an
ordered list). This minimal example illustrates the units and field order.

```json
{
  "version": 1,
  "boot": 26,
  "observations": {
    "start": [
      [920, 1, 40, 193, 0, 0, 0, 400, 1000, 0],
      [921, 3, 40, 193, 0, 0, 0, 400, 1000, 0]
    ]
  },
  "stages": [
    {"name": "first room", "method": "beam", "mode": "opening",
     "observations": "start", "width": 64, "end": 4}
  ]
}
```

Each observation holds the following numbers in order.

| Field | Meaning |
| --- | --- |
| Source picture | Zero-based index in the nominated video |
| Tick | Estimated completed game update, with tick 0 at entry to the first room |
| X, Y | Top left of the prepared player sprite in NES pixels |
| Scroll | Horizontal camera position, negative if missing |
| Coins, score, timer | Readings from the HUD, each negative if missing |
| Strength | Pose confidence in detector units, negative to mask the pose |
| Facing | Right minus left template score, zero for no preference |

These observations can come from a detector or an analyst. Record the
crop, clock anchors, any corrections, unreadable intervals and the source
digest with the plan. A guided run depends on those choices. Keeping a
separate set of observations out of the search helps test the result.

Every stage has a descriptive `name` and a `method`. By default it follows
the previous stage. An optional `through` keeps a prefix of the path already
found, counted in ticks after room entry. This permits a local retry before
a collision or a doorway. The path up to the retry always comes from this
search. A score in the table below is the displayed points value.

| Method | Search and required fields |
| --- | --- |
| `beam` | Branch one tick at a time with `observations`, `width` and inclusive `end`. |
| `pole` | Revisit a staircase jump and branch at the flag base. Use `observations`, `score`, and optionally `timer`, `contact` or `reach`. |
| `warp` | Search the lower warp room from a prefix before takeoff. Set `observations`, `take`, `reverse`, expected landing tick `land`, latest entry tick `end` and source picture range `crop`. |
| `upper` | Search upper warp platforms with `observations`, `reverse`, hidden tick range `hidden` and one-based target `world`. |
| `clip` | Search a low ceiling using `take`, `reverse`, `end`, target `scroll`, maximum `coins` and minimum world coordinate `min_x`. Optional `screen_x` searches releases after braking to line up the player as well as the camera. With `screen_x`, set `backwards` to `true` for a jump facing left. |
| `pipe` | Revisit the last jump to preserve `destination` through a pipe. Supply `end` (target entry tick) and `scroll` just before entry. |
| `short` | Search a short jump in `take` and a descending pipe entry. |
| `phase` | Test title delays in `delays` using projectile `marks` of the form [tick, signed velocity, screen Y, world X]. Replay the generated prefix at the selected delay. |
| `landing` | Begin just before a jump from rest. Search a second launch near tick `second` and require mode 5 at `contact` and `score` at `end`. Use `observations` to rank the surviving paths. |

Timing ranges are inclusive pairs. The stages implement particular route
hypotheses for this cartridge. A failed search can mean the window or
hypothesis is wrong. It does not establish impossibility.

Beam modes are `opening`, `run` (default), `score`, `castle` and `swim`.
The latter two handle wrapping castle scroll. The swim search keeps
fractional movement and stroke timing when choosing which states to retain.
`offset` shifts the observation ticks and end. Within the stage, `windows`
contains [first, last, pool] entries in the unshifted clock. The pools are
`BASE` (run and jump), `ACCEL` (also brake and release), `WALK`,
`ENTER` (also try Down) and `IDLE`. All exclude simultaneous opposites.
Optional `facing` specifies a penalty for a clear sprite flip mismatch.

Additional soft constraints are available for guided retries.

* `goals` rewards engine modes with [first, last, mode, reward].
* `expect` uses [first, last, field, value, penalty]. The read-only fields
  are `state`, `face`, `speed`, `y`, `screen_x` and `destination`.
* `coin_after` with `coins`, or `points_after` with `points` and optional
  `points_stop`, biases the search toward a HUD reading. HUD observations
  are retained for review. The beam does not enforce every digit by default.
* `destination` favors a pipe destination. `turn` gives earliest brake,
  latest brake and release tick with `dest` as the room target.
* `register` requests the automatic opening clock fit on the first stage.

## What was verified

An SMB lift step is a completed interrupt handler. A Ratnes display row
can land in the middle of one. Sentar holds the same input across such
rows, compares **all 2,048 RAM bytes** at completion, then checks the
completed states again while playing the saved RNM from power-on.
Those comparisons establish internal consistency of this candidate.
The camera never measured all those bytes.

| Output | How to read it |
| --- | --- |
| `replay.rnm` | Recovered movie including synthetic startup, P1 only. |
| `report.json` | Search stages, clock and digests. In direct-video mode it includes per-picture RGB errors after cropping and registration. |
| `rows.csv` | One row per displayed frame, zero-based. Blank tick cells mark reset lead-in or partial updates. Button order is `RLDUTSBA`. |
| `ram.bin` | 2,048 bytes after each row at byte offset 2048 × row. Treat the RAM on partial updates as transient. |
| `replay.wav` | Ratnes output, mono signed 16-bit 48 kHz. CSV sample limits are half-open. |
| `states.bin` | With `--states`, complete serialized Ratnes states. Extract one using the offset and length from the CSV and use the same build. A restored pipe starts a fresh output resampler. |
| `screens.idx.gz` and `palette.rgb` | With `--pictures`, sequential 256×240 indexed pictures and the RGB lookup table. |
| `lift.json.gz` | With `--lift-probe N`, lists of [alternate P1 mask, ticks to rejoin], starting at tick 1. |
| `alternate-*.rnm` | Only combined variants that passed a separate power-on picture and audio comparison on every row. |

The lift probe tests 144 masks per step including the original. Each
substitution keeps subsequent inputs fixed. It must reproduce the sprite
table, camera, HUD memory and engine mode at intermediate ticks and rejoin
the entire lifted state within N ticks. The lift omits the PPU and APU.

The full-console `--probe N` tests individual button flips from the same
saved machine. It requires equal pictures, audio and final serialized
state over up to N rows, truncated at the movie end. `interchangeable_bits`
shows those local flips. A blank means untested. Dots mean no passing flip
under this test. Combining arbitrary flips can fail. Sentar also tries
disjoint edits and a sequence with fewer short pulses, then checks each
complete alternate against the original replay from reset, including audio.

**No missing alternative proves a unique press.** A valid movie can
contain one-frame taps that were unnecessary. A movie reaching the same
finish can also diverge from the recording in the middle. Inspect the
video, score, timer, movement and sound separately before drawing any
conclusion about a run.
