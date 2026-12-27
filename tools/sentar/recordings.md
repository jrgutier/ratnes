# Recovering inputs from public recordings

These are experiments with [sentar](README.md). They use the same emulator
as any other game. There is no Mario movement model or game RAM in the
extractor. The source links credit the recordings. The movies in
[examples/](examples/) are new reconstructions, with no game code, video
or audio. They are **not the runners' original input files**.

| Question | Observation |
| --- | --- |
| [Can a whole recording replay?](#a-complete-game-with-a-visible-controller) | 19,487 movie rows reached the ending with help from the controller display |
| [What survives when we hide that display?](#blind-test-on-the-same-recording) | Another complete movie. 195 of 197 A presses lined up, as did 146 releases and 9,995 of 18,854 full pad readings |
| [Can a recent run yield an opening?](#two-recent-mario-openings) | Two untrimmed archived streams yielded different first jumps |
| [Can we get all the way to the axe?](#from-the-stream-to-the-axe) | A movie made from Niftski’s recording measured 17,687 NTSC frames between the two events |
| [Can we transfer the start and finish cues?](#transfer-the-start-and-finish) | Both starts agreed with the independent boot search. The video intervals were within 18 ms of the posted times |
| [What about a CRT camera?](#two-views-of-a-crt-run) | Three A presses agreed to one frame with the direct view under a restricted input model |
| [What about edited footage?](#a-disputed-speedrun) | One reference matched much longer spans than another. The opposing-direction claim stayed inconclusive |
| [Can the counters disagree with the action?](#count-the-coins) | The disputed clip had one more joint update than disappearing coins. Five controls stayed within the bound |
| [Can it spot a slow replay?](#a-slow-motion-repeat) | The estimated rate was 0.5× across 245 pictures. A different passage gave no match |

The results depend on the exact encodes, viewport, initial states and search
limits. We chose layouts and some thresholds while looking at these clips.
This is exploratory evidence on selected videos. There is no population
estimate of cheating, sensitivity or false-positive rate here.

## Reproduce the tests

Use the repository root, Python 3.9+, FFmpeg and ffprobe. Set these shell
variables to local files you can use. The standalone game and the two-game
cartridge have different boots. A ZIP containing one NES file works too.

```sh
smb='/path/to/Super Mario Bros. (World).nes'
combo='/path/to/Super Mario Bros. + Duck Hunt (USA).nes'
src='/path/to/recordings'
out=$(mktemp -d)
export TMPDIR="$out"
profile=tools/sentar/examples/kryisu.json
```

Choose a scratch volume with space for both streams and trial frames.
Our tests ran the development executable through the [builder](../builder.sh).
The commands below assume a local Linux executable. For the builder, add
`--builder` after `tools/sentar` or the subcommand, use the builder's ROM
path and add `--send-tas` for a local reference or `--send-candidate` for a
local input hypothesis. For `verify`, add `--send-movie` to send a local
RNM. Long searches can exceed the default builder timeout. We set
`RATNES_TIMEOUT=2300`. The `compare` command needs only the two videos.
Use new output names on every run.

### Replay the examples without repeating the search

Each example movie has a compact [verification record](README.md#independently-check-a-reconstruction)
beside it. Given the source encode, these commands check the ROM, RNM,
replayed frame chain, picture schedule and image measurements. They can
also regenerate a local visual comparison.

```sh
ex=tools/sentar/examples
python3 tools/sentar verify "$combo" "$src/4 57.mp4" "$ex/kryisu-reconstruction.rnm" \
    --review "$out/whole.html"
python3 tools/sentar verify "$combo" "$src/4 57.mp4" "$ex/kryisu-hidden.rnm" \
    --review "$out/hidden-check.html"
python3 tools/sentar verify "$smb" "$src/gWerwfLe-MU.webm" "$ex/niftski-opening.rnm"
python3 tools/sentar verify "$combo" "$src/gWerwfLe-MU.webm" "$ex/niftski-run.rnm"
python3 tools/sentar verify "$smb" "$src/c8mZMi1FyU0.webm" "$ex/lekukie-opening.rnm"
python3 tools/sentar verify "$smb" "$src/hDitYMLZ1QU.mkv" "$ex/kosmic-crt.rnm"
python3 tools/sentar verify "$smb" "$src/hDitYMLZ1QU.mkv" "$ex/kosmic-direct.rnm"
```

All seven checks reproduced the recorded measurements. Source encodes are
identified by [file hashes](#source-fingerprints) below. A different
transcode of the same run needs a fresh comparison.

## A complete game with a visible controller

Watch [Kryisu’s 4:57.976, November 2026](https://archive.org/details/4-57_20261130).
Use the original `4 57.mp4`. Download the [reconstructed RNM](examples/kryisu-reconstruction.rnm)
and the [296 inferred gaps](examples/kryisu-gaps.csv).

```sh
python3 tools/sentar "$combo" "$src/4 57.mp4" --skip 74 --start 11 \
    --display "$profile" --beam 2 --lookahead 8 --time 664 18542 \
    -o "$out/kryisu.rnm" --review "$out/kryisu.html"
```

The overlay shows both controller state and a frame count. The count starts
at 11 in the selected range. We supplied 11 idle rows before it.
The [profile](examples/kryisu.json) reads eight button locations and five
decimal digits. The beam can try multiple inputs when the display is missing.

| Stage | Result |
| --- | --- |
| MP4 pictures | 19,444, from 74 to 19,517 inclusive |
| Distinct displayed rows | 19,180, plus 264 repeated observations |
| Gaps | 283 with equal neighboring pads, 13 with two candidate pads |
| Unreadable or conflicting measurements | 0 in the selected range |
| New movie | 11 assumed + 19,180 read + 296 filled = **19,487 rows** |
| Replay vs decoded video | 223 exact pictures, mean RGB error 10.46, worst tile 49.80 |
| Last picture | Ending screen, 107,850 points, 50 coins and 313 on the timer |

Equal neighbors do not exclude a hidden tap. A display also cannot prove
where its values came from. On the standalone game, a differently timed
opening followed by the displayed play reached World 8-2 before diverging.
Matching a few levels alone is a poor test of the starting state.

### Find the reset without specifying the initial frame

The file includes a few seconds of another attempt. Replace the manual
start with a search for a counter reset.

```sh
python3 tools/sentar "$combo" "$src/4 57.mp4" --counter-start 900 \
    --display "$profile" --beam 2 --lookahead 8 --time 664 18542 \
    -o "$out/reset.rnm" --review "$out/reset.html"
cmp "$out/reset.rnm" "$out/kryisu.rnm"
```

The counter went from 9,009 to 1 at picture 64 (1.07168 seconds).
Starting there gave 19,190 observed rows, 296 gaps and **one assumed
idle row**. The RNM was identical. The extra pictures also exposed a
disagreement at startup. Pictures 64–71 fit poorly, with a worst tile
error of 169.67. Pictures 72–75 matched exactly. The cause of the early
difference is unresolved.

### Degrade the complete recording

We halved both dimensions, added noise and compressed the entire video
again. This uses the same source and profile. We developed the counter
fitting method on the first 2,400 pictures.

```sh
ffmpeg -nostdin -v error -threads 2 -i "$src/4 57.mp4" \
    -vf 'scale=640:600:flags=area,noise=alls=12:allf=t+u:all_seed=23' \
    -fps_mode passthrough -pix_fmt yuv420p -c:v libx264 -crf 30 -threads 3 "$out/smaller.mp4"
python3 tools/sentar "$combo" "$out/smaller.mp4" --counter-start 900 --fit-counter \
    --display "$profile" --beam 2 --lookahead 8 --time 664 18542 \
    -o "$out/noisy.rnm" --review "$out/noisy.html"
cmp "$out/reset.rnm" "$out/noisy.rnm"
```

| Measurement | Original | Smaller encode |
| --- | ---: | ---: |
| Counter readings matching the original, strict | 19,454 | 18,067 |
| Counter readings after adaptive fit matching the original | — | 19,448 |
| Readable controller observations | 19,454 | 19,452 |
| Gaps in the reconstructed movie | 296 | 300 |
| Exact RGB pictures vs replay | 225 | 0 |
| Timed interval | 4:57.976 | 4:57.976 |

Strict matching missed 1,131 readings and misread 256. With adaptive
fitting, the remaining six disagreements were one row each, at source
pictures 1,404, 11,809, 11,839, 15,114, 16,631 and 16,750. The two unreadable
button observations were at 498 and 499. Despite the different evidence,
the **entire 19,487-row RNM was byte-identical**. This tests repeatability
across encodes with a controller display. The underlying inputs are still
unknown. Encoder versions can affect the experiment.

Can we recover the **timing** too? Transfer the two visible events from
the clean video without supplying the target picture numbers. The
`--map` option looks up the selected pictures in the new replay report.

```sh
python3 tools/sentar splits "$src/4 57.mp4" "$out/smaller.mp4" \
    --mark 664,204,22,30,12 --mark 18542,205,96,47,64 --shift 2 \
    --map "$out/noisy.json" -o "$out/marks.json" --review "$out/marks.html"
```

The search picked 664 and 18,542 again, from seven start candidates and
two finish candidates. The recording interval was 297.966666 seconds.
Looking up the two marks on the replay clock gave **4:57.976**.

### Check the time independently

The video has a slightly different clock from the emulator. Use the
[picture map](README.md#read-the-report) to locate visual events in each.
Following the [community timing discussion](https://www.speedrun.com/smb1/forums/kk6d0),
we inspected the first picture with the timer at 400 and the first picture
after the axe trigger when the sprites disappear.

| Event | MP4 picture | Movie row |
| --- | ---: | ---: |
| First 400 | 664 | 602 |
| End transition | 18,542 | 18,510 |

The review includes both marked pictures and their predecessors. You can
also time different marks using the existing report without running the
emulator again.

```sh
python3 tools/sentar time "$out/kryisu.json" 664 18542
python3 tools/sentar time tools/sentar/examples/kryisu-reconstruction.json 664 18542 \
    --video "$src/4 57.mp4"
```

The difference is **17,908 console frames**, or 297.97593 seconds at
60.0988139 Hz. That rounds to the posted 4:57.976. The MP4 advanced 17,878
pictures from 11.071680 to 309.038346 seconds. The two presentation times
are 297.966666 seconds apart. Accounting for when the pictures were
sampled gives 297.950000–297.983333 seconds. Both events had a preceding observation
one movie row earlier. This agreement checks the time between
two events. It does not resolve the exact input history.

## Blind test on the same recording

Can we reach the ending without reading the counter or buttons?
Use the same two-game cartridge, an opening script and a recording that
includes the end of an earlier attempt. The [preset](README.md#mario-recording-presets)
selects a 48×24 mask over both the controller and the counter.
`--check-display` reads them **after** the fresh replay. The two
picture numbers given to `--time` are for measurement only. The solver
finds the start independently.

```sh
python3 tools/sentar "$combo" "$src/4 57.mp4" --preset smb-combo \
    --frames 18854 --check-display "$profile" --time 664 18542 \
    -o "$out/hidden.rnm" --review "$out/hidden.html"
python3 tools/sentar inputs "$out/kryisu.rnm" "$out/hidden.rnm" \
    --chart "$out/run.svg" -o "$out/buttons.json"
```

The result was [19,487 RNM rows](examples/kryisu-hidden.rnm) in one
search, including 602 menu and wait rows. The last screen matches
the ending within the chosen tolerances. You can [regenerate this
chart](README.md#compare-two-recovered-movies) from the two included
movies and their records without access to the game or video.

![First is the controller-assisted movie, second is the blind search](examples/kryisu-run.svg)

| Measurement | Result |
| --- | --- |
| Start found in first 900 pictures | Picture 659 matched row 597. Gameplay comparison starts at 664 ↔ 602 |
| Opening fit | Right+B won among 17 constant holds over 48 rows. Seven Start timings tied. We retained row 436 |
| Through the ending | 18,854 recorded pictures covering 18,885 inferred inputs. Last picture 19,517 ↔ row 19,486 |
| Clock corrections | 240 unsampled rows, 209 repeated observations. 18,695 counter readings agreed exactly, 140 inferred rows were one early and 19 one late |
| Jump button | 195 shared presses, two display-only at 1,218 and 7,610, one inferred-only at 4,006. 146 of 197 displayed releases agreed |
| All eight buttons | 9,995 of 18,854 pictures agreed (53.0%) |
| Error after masking | 188 exact RGB pictures. Worst luma tile 37.28. On 25 pictures a single line exceeded the 48 limit |
| Independent check | All 19,487 rows replayed. The raw picture chain from row 602 and all 18,854 measurements matched the [record](examples/kryisu-hidden.json) |

Between pictures 664 and 18,542 the tracker made 448 clock corrections,
adding a net 30 rows. The result is **17,908 frames or 4:57.976** between
the same events as the counter-assisted test. The first event is also the
first observation in the blind report, so this report alone cannot bound
its onset from the preceding movie row. The original MP4 timestamps
still bracket the interval as above.

We developed the search on this recording. We used the display-assisted
solution to diagnose failures, choose the menu script, choose allowed
chords and calibrate the luma and scanline limits. The display was hidden
from the search itself. These results measure what the procedure can
reconstruct on this particular encode. Test other videos independently.
The preset excludes opposing directions. It cannot settle whether the
player ever pressed them.

**Replaying the example and repeating the search are different tests.**
After adding more ways to repair long holds, we repeated the preset
without `--check-display`, then used `inputs` on the result. The search
used the same mask. Every video picture kept the same movie row.
The new solution held A for 219 extra rows, 3,951–4,169 inclusive.
Only pictures 4,022, 4,029 and 4,227 changed in the comparison report.
The rate of agreement with the display became 9,776 of 18,854 (51.9%).
The 195 shared presses, 146 shared releases and measured interval were
unchanged. Use the included movies and `verify` to reproduce the exact
measurements of the earlier solution.

### What happens if we remove the extra jump?

We tested the newer solution again with the same clip, crop and
alignment. The [press audit](README.md#remove-one-press-at-a-time)
knew nothing about the controller display. The last command checks
the alternative against the display after the search.

```sh
python3 tools/sentar "$combo" "$src/4 57.mp4" --preset smb-combo --frames 18854 \
    -o "$out/repeat.rnm"
python3 tools/sentar "$combo" "$src/4 57.mp4" --preset smb-combo --track 38 \
    --candidate "$out/repeat.rnm" --map "$out/repeat.json" --audit-presses A \
    --save-fewer --max-trials 250000 -o "$out/test.rnm" --review "$out/holds.html"
python3 tools/sentar inputs "$out/kryisu.rnm" "$out/test.fewer.rnm"
```

The audit ran 1,320 alternate frame steps. Of 197 holds, deleting 196
individually made the video fail within two movie rows. For example,
deleting the press at row 725 produced a conflict at row 726, picture
788. Its worst 8×8 patch had mean luma error 52.55 against a limit of 38.

Removing the **220 rows of A at 3,950–4,169** changed some raw pictures,
yet all 18,854 recorded pictures still passed. Sentar replayed that second
movie from power-on. **All 195 remaining A presses** occurred on the same
pictures as displayed presses. Two displayed presses were missing and
only 146 releases agreed. Whole-pad agreement increased from 9,776 to
9,996 pictures. A plausible jump can still be an artifact of the fit.

### Could Start have been 21 frames later?

**A wrong opening matched more than three minutes of gameplay.** Seven
Start positions tied over the 48-row opening sample. We kept the
reconstructed gameplay and its picture clock fixed, then tested each
of the 50 neighboring press positions up to 25 rows before or after
436. Each trial kept the four-row press and looked for the same level
transition before playing the inferred controls.

```sh
ex=tools/sentar/examples
python3 tools/sentar "$combo" "$src/4 57.mp4" --preset smb-combo \
    --map "$ex/kryisu-hidden.json" --candidate "$ex/kryisu-hidden.rnm" \
    --track 38 --audit-menu 25 --max-trials 390000 \
    -o "$out/alternatives.rnm" --review "$out/alternatives.html"
cmp "$ex/kryisu-hidden.rnm" "$out/alternatives.rnm"
```

| Start row | Gameplay rows before the first mismatch | First failing video picture |
| ---: | ---: | ---: |
| Other 44 positions | 23–29 | 687–693 |
| 423, 428, 444, 449 | 87 | 751 |
| 415 | 3,984 | 4,641 |
| 457 | 11,426 | 12,071 |
| **436** | **All 18,885** | None |

All 50 alternatives found a transition. It took 36,211 trial steps
to reject them. The audit left the movie byte-identical. The display
also puts the final menu press at 436–439. We used that information
when preparing the script. This measures whether a different opening
also fits *this* replay. A different set of gameplay inputs could
still fit from another starting position.

### Can another alignment change the time?

We checked the same blind movie again with 12 preceding pictures so
the first timed observation has a predecessor. Assume one picture per
row for the 12 added pictures. Then [test all ordered placements](README.md#test-alternative-alignments)
within two rows on **both** sides of the initial assignments. The image
limits are identical. The counter is still hidden during comparison.

```sh
ex=tools/sentar/examples
python3 tools/sentar "$combo" "$src/4 57.mp4" --preset smb-combo \
    --map "$ex/kryisu-hidden.json" --candidate "$ex/kryisu-hidden.rnm" \
    --preroll 12 --track 38 --audit-clock 2 --check-display "$profile" \
    --time 664 18542 -o "$out/clock.rnm" --review "$out/clock.html"
cmp "$ex/kryisu-hidden.rnm" "$out/clock.rnm"
```

Of **18,866** pictures, **4,139** could move on at least one complete
alignment. Pictures 664 and 18,542 each had exactly one possible row.
Their immediate predecessors also stayed fixed. Both elapsed-time bounds
were 17,908 frames, even allowing gaps. This is a timing result for the
chosen marks, movie, error limits and radius.

The counter agreed directly on 18,707 pictures. A further 158 readings
were individually possible on some alignment. At picture 1,256, while
entering a pipe, the display read 1,195 and only movie row 1,196 fit.
So **no single alignment** in this test simultaneously matches every
counter reading. The counter provides an independent check of a blind
search but can itself contain errors.

### How many inputs can change without changing a picture?

Take the completed blind reconstruction and [challenge its long
holds](README.md#test-long-button-holds). Keep the exact clock, including
every previously missing or repeated picture. Prefer neutral, then Right+B.

```sh
ex=tools/sentar/examples
python3 tools/sentar "$combo" "$src/4 57.mp4" --preset smb-combo \
    --map "$ex/kryisu-hidden.json" --candidate "$ex/kryisu-hidden.rnm" \
    --check-display "$profile" --trim-holds 96 --rest-pads .,RB \
    --max-trials 100000 --time 664 18542 -o "$out/rested.rnm" --review "$out/rested.html"
python3 tools/sentar inputs "$ex/kryisu-hidden.rnm" "$out/rested.rnm"
```

The second movie changed **6,970 of 18,885 gameplay rows**. Both movies
produced the same raw nine-bit pictures on **every console frame** of the
comparison, including the 240 unsampled rows. The test tried 567 blocks
in 11,950 emulator steps beyond its baseline. Of those, 24 replacements
were independently interchangeable, giving at least **16,777,216**
distinct input histories under these assumptions. For example, replacing
Down+B+A on rows 984–999 by neutral yielded the same full state before
row 1,008. The JSON includes the changes and these disjoint intervals.

The revised history agreed with 13,232 whole pad observations (70.2%).
It also introduced seven more inferred A presses, for 203 total, still
with 195 shared. Closer agreement on one measure can come at the expense
of another. Neither RNM can tell us what generated the display.

### A short experiment with a different cartridge

For a separate test, start on the standalone game with a scripted menu.
The counter and all buttons are masked. We also exclude the score and
timer. Only after replay does `--check-display` compare the inferred buttons
with the overlay. This is a held-out measurement on the same video used
during development.

```sh
python3 tools/sentar "$smb" "$src/4 57.mp4" --boot .:40,T,.:154 \
    --sync 900 --frames 536 --fps native --check-display "$profile" \
    --ignore 0,0,256,36 --pads .,R,B,RB,BA,RBA,DB,RDB,DBA,RDBA \
    --beam 8 --lookahead 4 --jitter 1 --audit-edges 60 \
    -o "$out/blind.rnm" --review "$out/blind.html"
```

Sentar placed video picture 659 at movie row 190 and started inference at
664 ↔ 195. Its 537 inferred rows included seven unsampled rows and six
repeated observations. The display counter equaled the recovered movie row
plus 407 for **all 536 pictures**. Timing agreement and input agreement
measure different things.

![Button A on the display and in the blind reconstruction](examples/kryisu-jumps.svg)

The A press times agreed at video pictures **787, 809, 831, 852, 889, 920,
974 and 1,161**. Five of eight releases agreed. The largest miss was a
release at 1,023, inferred at 1,141. The full pad matched 319 times. Even
the B button, correct on 535 of 536 pictures, had one extra inferred edge.
An input can appear important when first pressed and stop having a visible
effect while it stays down.

### Can the button timings move?

We shifted one press or release at a time by up to 60 movie rows without
crossing the next change to that button. Six of 23 tested edges had more
than one timing that reproduced every sampled console picture. **None of
the eight A presses could move** in this test. Each of the three A releases
that missed the display could move. The review lists the viable rows.

| Jump | Display release mapped to movie row | Inferred release | All equivalent rows tested |
| --- | ---: | ---: | --- |
| First | 329 | 338 | 326–339 |
| Second | 349 | 360 | 348–361 |
| Seventh | 555 | 673 | 613–692 |

These alternatives even preserved the raw pictures between samples. For
the first two jumps the display's timing is one of the alternatives. For
the seventh the displayed release falls outside the tested radius.
The test held the other inputs and the video alignment fixed. Changing
several buttons together or allowing small visual errors may admit more
solutions.

## Two recent Mario openings

Use these two original WebM files, keeping the intro. The profile reads
only gameplay. In particular, the timings below are hypotheses from
simulation. There is no independent pad log for either test.

| Recording | Archive | First play picture | Inferred A press | Movie |
| --- | --- | ---: | ---: | --- |
| [Niftski, 4:54.299](https://www.youtube.com/watch?v=gWerwfLe-MU&t=25s) · [run](https://www.speedrun.com/smb1/runs/ylw8epxz) | [November 2026](https://archive.org/details/youtube-gWerwfLe-MU) | 1,515 at 25.250 s | 1,616 | [RNM](examples/niftski-opening.rnm) |
| [LeKukie, 4:54.365](https://www.youtube.com/watch?v=c8mZMi1FyU0&t=22s) · [run](https://www.speedrun.com/smb1/runs/medd9o9y) | [June 2026](https://archive.org/details/youtube-c8mZMi1FyU0) | 1,349 at 22.483 s | 1,418 | [RNM](examples/lekukie-opening.rnm) |

```sh
recover_opening() {
    python3 tools/sentar "$smb" "$src/$1.webm" --boot .:40,T,.:154 \
        --sync 1800 --frames 130 --fps native --crop "$2" --overscan 8 \
        --ignore 0,0,256,64 --pads .,R,RB,RA,RBA,B,A,BA,L,LB,LBA \
        --beam 8 --lookahead 3 --audit -o "$out/$3.rnm" --review "$out/$3.html"
}
recover_opening gWerwfLe-MU 686,0,1234,1080 niftski
recover_opening c8mZMi1FyU0 186,20,1024,896 lekukie
```

Both files have 195 scripted rows and 130 inferred rows. We also ran the
same two commands with `--crop sync` in place of the coordinates, skipping
the final `--audit` pass. The detector found both rectangles exactly. Both
RNMs were byte-identical to the manually cropped results and to runs on
pre-cropped lossless intermediates. For Niftski, moving the first inferred A press
one row earlier or later while leaving all other inputs fixed changed the
worst 8×8 error from 62.55 to 112.56 or 118.00. The timing matters under
that test. The single-row audit still found a visually silent alternative
on **129 of 130 rows** in each clip. A silent alternative can change only
one bit of the pad.

### Four different starts for the same gameplay

Keep the 130 Niftski gameplay inputs fixed. Allow the Start press in the
menu and the following wait to move by up to 60 rows. The video still
includes the intro. We use the opening movie above as a first estimate.

```sh
python3 tools/sentar "$smb" "$src/gWerwfLe-MU.webm" \
    --candidate tools/sentar/examples/niftski-opening.rnm --start 195 \
    --sync 1800 --crop sync --overscan 8 --ignore 0,0,256,64 \
    --fps native --frames 130 --metric luma --scale-filter neighbor \
    --fit-menu 60 --max-trials 90000 --pixel-limit 48 \
    -o "$out/niftski-menu.rnm" --review "$out/niftski-menu.html"
```

The game appeared at video picture 1,510 and the comparison started at
1,515 (25.250 s). Of 101 possible press times, 69 had a matching
transition. After 46,815 trial frames, **four press timings tied**.
The raw picture sequences in all four 130-row comparisons were identical.

| Start button row | Level transition | First gameplay row |
| ---: | ---: | ---: |
| 34 | 190 | 195 |
| 55 | 211 | 216 |
| 76 | 232 | 237 |
| 97 | 253 | 258 |

The selected opening, `.:34,T,.:160`, is the closest to the original
press at 40. The worst 8×8 brightness error fell from 65.30 to 16.78
under the same nearest-neighbor sampling. To measure the original, run
the command again without `--fit-menu 60`, with new output paths. No
visible pixel in the retimed replay exceeded 48 levels of brightness
error. None of its RGB pictures matched the compressed video exactly.
The picture sequence places a precise mark in the recording while
leaving the amount of time spent on the menu unresolved.

### Can we pick the menu timing from earlier pictures?

The [untrimmed stream](https://www.youtube.com/watch?v=gWerwfLe-MU&t=17s)
shows a two-game selection screen. Try the Super Mario Bros. + Duck
Hunt cartridge and let Sentar find the screen and both menu cuts.

```sh
python3 tools/sentar "$combo" "$src/gWerwfLe-MU.webm" --preset smb-combo-stream \
    --frames 620 -o "$out/combo-start.rnm" --review "$out/combo-start.html"
```

The comparison began at the same video picture, 1,515. Sentar estimated
Right+B from 48 steps and tried 121 Start positions around the last
press in its script. **Twelve tied** for best gameplay score. It picked
row **483** from the two earlier cuts. The timed opening had 644 rows.

| Interval to the cut at picture 1,510 | Observed | Original script | Selected |
| --- | ---: | ---: | ---: |
| From the menu appearing at 1,075 | 435 | 394 | 436 |
| From the black screen at 1,358 | 152 | 157 | 152 |

The tracker replayed all 620 pictures with one gap in the video clock.
The final time spent waiting on the menu depends on the startup
script. The observed intervals are more portable than the absolute RNM
row. A menu edit or a different game revision can invalidate that script.

## From the stream to the axe

[Niftski’s 4:54.299](https://www.youtube.com/watch?v=gWerwfLe-MU&t=25s)
has no controller display. There are stream alerts over the playfield.
We gave sentar the [untrimmed WebM](https://archive.org/details/youtube-gWerwfLe-MU)
and the two-game cartridge. The preset supplies a menu script and
twelve possible controller states. We developed the tracker on this
video, including repeated attempts at difficult turns and jumps.
For this test we started over without a prefix, input file, crop,
picture schedule or selected Start row.

```sh
python3 tools/sentar "$combo" "$src/gWerwfLe-MU.webm" --preset smb-combo-stream \
    --through tools/sentar/examples/kryisu-hidden.json --cue-shift 1 \
    -o "$out/axe.rnm" --review "$out/axe.html"
```

The search found the [menu cuts](#can-we-pick-the-menu-timing-from-earlier-pictures)
and the same start at 25.250 s. It inferred 17,688 controller rows
through the axe, then played the new **18,332-row** movie from power-on.
The two cues from Kryisu's replay found exactly one start and one
finish in this replay. Both matched visible transitions in the stream.
The result is byte-identical to the earlier run with a manual limit
of `--frames 17660`. Neither an elapsed time nor the posted result
enters the fit.

| Through picture 19,174 inclusive | Result |
| --- | --- |
| First level timer appears | Video 1,515 ↔ movie 644 |
| First inferred A press | Video 1,616 ↔ movie 745 |
| Axe disappears | Video 19,174 ↔ movie 18,331 |
| Video presentation timestamps | 25.250 s → 319.567 s, elapsed 4:54.317 |
| Movie interval | 18,331 − 644 = 17,687 NTSC frames, **4:54.299** |
| Skips and repeats | 171 unsampled steps and 143 repeated pictures, net +28 |
| Search | 60,584 menu trials, 547,887 gameplay trials and 501 corrections |
| Replay comparison | All 17,660 pictures passed. The worst 8×8 mean luma error was 30.44 at picture 19,077. None matched exactly in RGB |

The file clock and the console clock answer different questions. The
first divides time into video samples, some repeated or dropped. The
second counts the steps of this particular replay. [The run listing](https://www.speedrun.com/smb1/runs/ylw8epxz)
gives 4:54.299. Download the [RNM](examples/niftski-run.rnm) and its
[verification record](examples/niftski-run.json). Matching that time does
not make the inferred inputs unique.

For example, a separate development run started with the same 644 menu
rows. We continued it in stages, revisiting the last part of each
segment before searching further. The result also reached row 18,331
on the same picture. **233 controller rows differed.** Five video
pictures mapped to different replay rows. On the common video clock,
17,428 of 17,660 complete pads agreed, including 251 shared A presses.
That compares two estimates. Neither is a log from the player's pad.

### Checking the clock with hidden pixels

Try to reproduce that time without giving the checker either picture
number. The reference is the [blind Kryisu reconstruction](examples/kryisu-hidden.json).
It supplies two rectangles and the hashes of the rendered pixels just
after each event. The checker ignores any saved marks in the target record.

```sh
ex=tools/sentar/examples
python3 tools/sentar verify "$combo" "$src/gWerwfLe-MU.webm" "$ex/niftski-run.rnm" \
    --cues-from "$ex/kryisu-hidden.json" --cue-shift 1 --audit-clock 2 \
    --holdout 204,22,30,12 --holdout 24,24,48,8 --holdout 152,24,24,8 \
    --review "$out/clock.html" -o "$out/clock.json"
python3 tools/sentar time "$out/clock.json" --chart "$out/clock.svg"
```

We first tried the two rectangles at fixed positions. The start matched.
The finish failed because the castle had scrolled one pixel further.
Allowing a one-pixel offset found exactly one start and one finish.
Both patches matched exactly between replays. Both changes also matched
the adjacent video pictures under the recorded tolerances.

![Where the clocks separate during the run](examples/niftski-clock.svg)

The tracker ignored the top 64 lines throughout gameplay. We checked
three areas there on **all 17,660 pictures**. The level number always
fit. The timer and score both disagreed on the same 263 pictures,
including the rapid countdown at the first flagpole. Moving those
263 pictures by at most two rows resolves every disagreement while
keeping the movie fixed and all playfield comparisons valid. The
saved clock is still the original one. See `holdout.moves` for a second
alignment. Even before checking the HUD, **4,989** pictures could each
move on some valid alignment within ±2 rows. Every one of those
ordered alignments still gives **17,687 frames** between the two marks.
The first mark is the very first tracked picture. For the adjacent
transition check, sentar decodes its predecessor separately.

We remeasured the proposed alignment against the cached replay.
All **17,660** pictures now fit the three regions. The interval
stayed at **4:54.299**. To save that fit, add `--fit-clock "$out/fitted.json"`
to the verification command above. Then run a fresh check with the
fit fixed in place.

```sh
python3 tools/sentar verify "$combo" "$src/gWerwfLe-MU.webm" "$ex/niftski-run.rnm" \
    --record "$out/fitted.json" --holdout 204,22,30,12 --holdout 24,24,48,8 \
    --holdout 152,24,24,8 --review "$out/fitted.html"
```

We also tried the coin counter at `96,24,24,8`. Stream alerts overlap
this region. **2,159** pictures still failed with that box included.
Using only its leftmost 16 pixels removed those failures, at the cost
of losing part of the counter. We excluded the coin counter from the
three-region result above. This illustrates why a disagreement needs
inspection, especially around overlays.

### When an input matters 22 seconds later

Watch the [4-2 warp zone](https://www.youtube.com/watch?v=gWerwfLe-MU&t=147s)
and the [8-1 flagpole](https://www.youtube.com/watch?v=gWerwfLe-MU&t=193s)
in Niftski’s recording. These are two examples from development. We
reopened earlier guesses in a partially recovered movie. The video
doesn't reveal the original controller sequence.

In the warp zone we held the prefix fixed through row 7,541 and inferred
the next 162 video pictures (8,850–9,011). The character goes above the
visible playfield. A brief release and second press of A at 7,587–7,588
can take dozens of rows to distinguish. At video picture 8,988 the
successful repair went back 37 console rows to change the approach to a
turn. Three searches produced **byte-identical RNMs** through this window.

| Search | Excluded region | Trial frames |
| --- | --- | ---: |
| Earlier tracker | Top 64 rows | 119,558 |
| Retry action presses and turns | Top 64 rows | 10,829 |
| Same retry, more of the playfield visible | Top 32 rows and the middle 96 pixels of rows 32–63 | 8,046 |

At picture 11,644 the ordinary tracker stopped even with 121,427 trials
at that step. With [sparse checkpoints](README.md#track-a-long-clean-recording)
it shifted a nine-row release of Right from row 8,984 to 8,983 and tried
a late reversal. The change was **1,357 rows before the mismatch**. Every
intervening observation still passed, and the repair took 5,093 trials.
The next few steps required further changes. A matching prefix can hide
a mistake for far longer than a typical search window.

### Transfer the start and finish

We marked two changes on **Kryisu's video** and looked for them in each
complete WebM. We gave `splits` the gameplay rectangles and allowed two
pixels of translation. It had no ROM, inputs, posted time or target
picture numbers. The first box watches the timer, the second the area
around the axe.

```sh
transfer_marks() {
    python3 tools/sentar splits "$src/4 57.mp4" "$src/$1.webm" \
        --mark 664,204,22,30,12 --mark 18542,205,96,47,64 --shift 2 \
        --crop "$2" --overscan 8 -o "$out/$3-marks.json" --review "$out/$3-marks.html"
}
transfer_marks gWerwfLe-MU 686,0,1234,1080 niftski
transfer_marks c8mZMi1FyU0 186,20,1024,896 lekukie
```

| Source | Pictures searched | Start → finish | Recording clock | Sampling range | Posted time |
| --- | ---: | --- | ---: | --- | ---: |
| [Niftski](https://www.youtube.com/watch?v=gWerwfLe-MU&t=319s) | 36,737 | 1,515 → 19,174 | 4:54.317 | 4:54.300–4:54.334 | 4:54.299 |
| [LeKukie](https://www.youtube.com/watch?v=c8mZMi1FyU0&t=316s) | 22,595 | 1,349 → 19,010 | 4:54.350 | 4:54.334–4:54.366 | 4:54.365 |

We checked the pictures on both sides of each transition. Both starts
agreed with the separate ROM-based synchronization above. The recorded
intervals differ from the posted times by +18 ms and −15 ms. The first
posted time is 1 ms outside the sampling range. The ranges account only
for time between adjacent observations on the WebM clock. Differences
in timestamps, capture clocks and timing conventions remain possible.

An earlier version using color alone could not choose between LeKukie's
finish and the pipe room fading to black at picture 16,923. The small
box changed in a similar way. Checking the surrounding edges reduced
that candidate's score to 0.089, against 0.430 at the finish. We used
these recordings to develop and check this method. Inspect the alternatives
on other runs before using the timings.

## Two views of a CRT run

[Kosmic’s April Fools video](https://www.youtube.com/watch?v=hDitYMLZ1QU&t=11s)
has two views of one game. See also the
[explanation](https://www.youtube.com/watch?v=QSxpKapMgn4). This disclosed
demonstration makes a useful experiment. How close can the tiny, tilted
TV on the left come to the much larger direct feed on the right?

Use [the archived MKV](https://archive.org/details/youtube-hDitYMLZ1QU)
at 1920×1080. The four corners are estimates in the original image,
in top-left, top-right, bottom-left, bottom-right order. We exclude the
HUD, bottom strip and right edge in both views. Each search separately
finds the start, fits the screen scale and position and tries releasing or pressing
A. **Right and B are assumed held throughout.**

```sh
views="$src/hDitYMLZ1QU.mkv"
recover_view() {
    name=$1
    shift
    python3 tools/sentar "$smb" "$views" --boot .:40,T,.:154 --sync 900 \
        --calibrate 12 --frames 160 --fps native --pads RB,RBA \
        --metric edges --beam 8 --lookahead 6 --ignore 0,0,256,64 \
        --ignore 0,216,256,24 --ignore 246,0,10,240 "$@" \
        -o "$out/$name.rnm" --review "$out/$name.html"
}
recover_view direct --crop 604,0,1316,1080 --overscan 8
recover_view camera --corners 39,377,348,333,120,658,376,540
```

| View | Transition | Start of search | A press offsets from start | Hold lengths |
| --- | ---: | ---: | --- | --- |
| [Direct RNM](examples/kosmic-direct.rnm) | 662 | 667 at 11.128 s | 69, 107, 138 | 27, 5, 7 |
| [Camera RNM](examples/kosmic-crt.rnm) | 665 | 670 at 11.178 s | 70, 108, 139 | 24, 4, 5 |

Sentar picked up an apparent **50 ms offset** between the views at the
start. The three A presses then agreed to within a frame. The releases
differed more. Neither view produced a single exact RGB picture. Repeating
the camera search with `--metric rgb` yielded just one A press at offset
129. This is a favorable test for edge matching with a stationary camera
and a small alphabet. Both searches share the same assumptions and neither
has ground truth.

Try synchronizing the views without a ROM or any button assumptions too.

```sh
python3 tools/sentar compare "$views" "$views" --ref-crop 604,0,1316,1080 \
    --ref-overscan 8 --ref-skip 530 --ref-frames 2600 --skip 570 --frames 2400 \
    --corners 39,377,348,333,120,658,376,540 --ignore 0,0,256,64 \
    --ignore 0,216,256,24 --ignore 246,0,10,240 --shift 4 --steady 2 \
    --motion-window 5 --max-conflict 48 --max-mae 60 --min-motion-score 0.40 \
    -o "$out/views.json" --review "$out/views.html"
```

Four spans passed these settings. The longest ran from picture 1,537 to
2,614 on the camera. Even in this known pair, the aligner used 138 repeated
and 138 unsampled reference pictures in that span. A local time warp can
fit artifacts and motion blur. Do not interpret every step as a dropped
frame or an edit.

## A disputed speedrun

[Xataka México](https://www.xataka.com.mx/videojuegos/badabun-canal-youtube-mexicano-acusado-mentir-speedrun-mario-bros-utilizando-clips-otros-jugadores)
reported the controversy around [Badabun’s upload](https://www.youtube.com/watch?v=OWn0XgBJuLI).
[Karl Jobst’s analysis](https://www.youtube.com/watch?v=AFrQ1_2bbsI)
suggests several possible sources. We tested one specific question. Does
the gameplay in the [archived video](https://archive.org/details/pasando-super-mario-en-5-minutos-1080p-30fps-h-264-128kbit-aac)
follow the [klmz TAS](https://tasvideos.org/1330M) more closely than a
[different TAS by HappyLee](https://tasvideos.org/1715M)?

Use the 1080p, 29.97 fps MP4 as `badabun.mp4`. Get the two **input files**
from TASVideos and extract them as `klmz.fm2` and `happy.fm2`. See the
hashes below. Each scan plays the FM2 from power-on. The video is allowed
to start late, sample some frames twice, miss others and cut to a different
part of the movie. Only the gameplay rectangle is compared.

```sh
scan_recording() {
    name=$1
    video=$2
    tas=$3
    shift 3
    python3 tools/sentar scan "$smb" "$video" --tas "$tas" --shift 2 \
        --min-motion-score 0.50 --max-mae 45 "$@" \
        -o "$out/$name.json" --review "$out/$name.html"
}
for tas in klmz happy
do
    scan_recording "$tas" "$src/badabun.mp4" "$src/$tas.fm2" \
        --crop 748,22,1138,1028 --overscan 8 --ignore 0,0,256,40
done
scan_recording control "$src/gWerwfLe-MU.webm" "$src/klmz.fm2" \
    --skip 1400 --frames 18600 --crop 686,0,1234,1080 --overscan 8 --ignore 0,0,256,64
```

### Count the coins

[Tiempo reported](https://www.tiempo.com.mx/noticia/badabun_acusan_video_falso_mario_bros_speed_run_youtube_2020/)
that the coin counter advanced by 12 during a jump that collected 11.
We checked the [room at 14 seconds](https://www.youtube.com/watch?v=OWn0XgBJuLI&t=14s)
without a ROM or a reference movie. The question here is whether the
visible coins could account for **all** the observed changes. Assume a
fixed view, no respawns, no other source of joint score and coin updates
and at most one such update per coin.

```sh
room() {
    name=$1
    layout=$2
    clip=$3
    shift 3
    python3 tools/sentar tally "$src/$clip" "$@" \
        --layout "tools/sentar/examples/$layout-tally.json" \
        -o "$out/room-$name.json" --review "$out/room-$name.html"
}
room disputed badabun badabun.mp4 --skip 430 --frames 100 \
    --crop 748,22,1138,1028 --overscan 8
room kryisu smb '4 57.mp4' --skip 1131 --frames 213 --scale-filter neighbor
room niftski smb gWerwfLe-MU.webm --skip 1984 --frames 211 \
    --crop 686,0,1234,1080 --overscan 8 --scale-filter neighbor
room lekukie smb c8mZMi1FyU0.webm --skip 1809 --frames 220 \
    --crop 186,20,1024,896 --overscan 8 --scale-filter neighbor
```

In pictures 430–529 all 19 sites started bright. **Eight remained**.
[The tally](README.md#check-a-stationary-room) found **12** adjacent pairs
in which both counters changed at all three settings. The later pictures
were 463, 468, 469, 472, 473, 474, 475, 478, 481, 484, 485 and 488,
between 15.449 and 16.283 seconds. The level digits stayed fixed. As a
separate check, read the crops for pictures 436 and 523 in the HTML.
The coin count goes from 01 to 13 and the score from 000400 to 002800.
These readings agree with the earlier report. The algorithm only counts
simultaneous changes.

![Eleven missing coins and twelve joint updates in one clip, versus zero to three fewer updates than coins in five controls.](examples/counter-check.svg)

We also passed pictures 666–843 inclusive of the two FM2 replays above
through the standard layout. On the raw 256×240 RGB24 frames from ratnes,
klmz had 10 joint updates for 11 removals and HappyLee had 10 for 13.
Several coins can contribute to the same update even at full frame rate.
Use `tally room.rgb --raw --layout tools/sentar/examples/smb-tally.json`
with `-o` for a raw clip containing just those pictures.

What breaks this check? Start from the disputed MP4 and change only
its sampling, noise or size.

```sh
for variant in noise half small
do
    case "$variant" in
        noise) filter="scale=640:576:flags=area,noise=alls=12:allf=t+u:all_seed=7" ;;
        half) filter="select='not(mod(n,2))',scale=640:576:flags=area" ;;
        small) filter="scale=320:288:flags=area" ;;
    esac
    ffmpeg -nostdin -v error -i "$src/badabun.mp4" -an \
        -vf "trim=start_frame=430:end_frame=530,setpts=PTS-STARTPTS,crop=1138:1028:748:22,$filter" \
        -fps_mode passthrough -pix_fmt yuv420p -c:v libx264 -crf 27 -threads 3 "$out/$variant.mp4"
    python3 tools/sentar tally "$out/$variant.mp4" --overscan 8 \
        --layout tools/sentar/examples/badabun-tally.json \
        -o "$out/$variant.json" --review "$out/$variant.html" || test $? = 1
done
```

All three versions still showed 11 disappearances. The noisy 640×576
copy preserved all 12 updates. Keeping every other picture hid one.
At 320×288, two settings found 12 and the strictest found eight. That
last result is `threshold_sensitive` (exit 1). Even perfect agreement
between the three settings cannot rule out blending, a bad layout or
another source of points. The excess is a specific reason to review a
short passage. It cannot explain how the recording was made.

### Which inputs made a visible difference?

For each full 12-row block in a proposed alignment, replay it from the
same reference state while holding the prior buttons. Count a block as
visible only when that intervention changes a sampled image. For those
blocks, count how often the original reference is a better fit and how
often it is worse. `release` repeats the test letting go of all buttons.
These are local interventions on an alignment already selected for visual
similarity. They are neither independent votes nor a statistical test.

| Video and TAS | Pictures in spans / scanned | Spans | Blocks | Hold visible | Reference better / worse | Release visible | Reference better / worse |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Disputed upload × klmz | 3,105 / 10,352 | 9 | 506 | 126 | 118 / 0 | 234 | 124 / 5 |
| Same upload × HappyLee | 421 / 10,352 | 3 | 68 | 4 | 3 / 0 | 8 | 4 / 0 |
| Niftski × klmz | 4,719 / 18,600 | 20 | 373 | 64 | 28 / 29 | 124 | 76 / 30 |

![Intervals of visual agreement and local responses to holding the previous pad](examples/scan-comparison.svg)

The gray bars mark the spans. Green ticks above the bars mean the original
inputs fit better. Orange ticks below mean holding the previous pad fit
better. Each tick is at the mean presentation time of the pictures sampled
in that block. Weak or invisible interventions have no tick.

The longest klmz match in the disputed upload ran from video picture
**4,099 to 5,194** and movie row 7,994 to 10,189. It had 1,090 changing
pictures. Of 56 visible hold tests, 52 favored the reference. The spans at
796–959 and 2,859–3,119 gave **no visible response at all** under either
intervention. An automatic sequence can move a lot.

The Niftski control also produced many visual matches. The two recordings
have different sampling rates and layouts. The totals are descriptive.
A long route in common can generate similar pixels, and an edit, a
different game state or a bad alignment can all produce a mismatch.

We also used [darbian’s 4:56.878](https://www.youtube.com/watch?v=j8CHsUFsi1A)
as a [video reference](https://archive.org/details/2016-10-05_4-56-878_Super-Mario-Bros-any-darbian).
The comparison found eight spans including 794–959, almost exactly the
first unresponsive span above. Visual agreement alone cannot identify
the source.

```sh
python3 tools/sentar compare "$src/darb.webm" "$src/badabun.mp4" \
    --ref-crop 424,0,856,720 --crop 748,22,1138,1028 --overscan 8 \
    --ignore 0,0,256,40 --shift 2 --min-motion-score 0.50 --max-mae 45 \
    -o "$out/darbian.json" --review "$out/darbian.html"
```

### Did the video require Left and Right together?

Run the same scan on the opening with `--skip 207 --frames 200` and new
output names. For klmz, all 200 pictures formed one span at 6.907–13.547 s
with 195 distinct changes, motion overlap 0.636 and mean RGB error 38.16.
HappyLee had no qualifying 90-picture span there. Of 33 tested blocks,
10 changed visibly on hold and nine favored klmz. A much more specific
claim is harder to test.

The reference presses both directions at row 195. The video did **not**
sample that row directly. Sentar replayed rows 192–203, replacing only
that pair of directions at 195. Four later observations changed. Positive
gain favors the reference. Negative gain favors the alternative.

| Replacement | Gain at selected shift (+1, −1) | Range over 25 allowed shifts |
| --- | ---: | ---: |
| Neither | +0.280 | −0.144 to +0.320 |
| Left alone | −0.201 | −0.256 to +0.282 |
| Right alone | +0.311 | −0.136 to +0.348 |

All three ranges cross zero. The preference can reverse with a small
change in registration. In the full scan all three blocks with opposing
directions were inconclusive.

We also tried a search **without the TAS** over the first two unknown
rows. The experiment uses just the player rectangle in a single observed
picture. These lossless intermediates fix the resize and pixel format.

```sh
ffmpeg -v error -i "$src/badabun.mp4" -frames:v 1200 \
    -vf 'crop=1138:1028:748:22,scale=256:224:flags=area,format=rgb24,pad=256:240:0:8' \
    -fps_mode passthrough -pix_fmt bgr0 -c:v ffv1 "$out/opening.mkv"
ffmpeg -v error -i "$src/4 57.mp4" -frames:v 1200 \
    -vf 'scale=256:240:flags=area,format=rgb24' \
    -fps_mode passthrough -pix_fmt bgr0 -c:v ffv1 "$out/check.mkv"
two_rows() {
    name=$1
    shift
    python3 tools/sentar "$smb" "$out/$name.mkv" --boot .:40,T,.:154 \
        --frames 1 --ignore 0,0,256,176 --ignore 0,208,256,32 \
        --ignore 0,176,24,32 --ignore 72,176,184,32 --shift 2 \
        --exhaustive 72 --outliers 200 --pads all --fold-final "$@" \
        -o "$out/$name.rnm"
}
two_rows opening --sync 900
two_rows check --skip 665 --lead 1 --fps native
```

Of 65,536 possible two-row inputs, **49,152** passed at picture 210.
Of those, **15,552** had no opposing pair. The smallest outlier count
rose from 162 to 176 when forbidding opposing directions. It was 42
either way on the control. Choosing a threshold between 162 and 176
after seeing the result would turn an uncertain measurement into an
apparently decisive test. The evidence supports investigating particular
spans. It does not establish the exact keys, who generated the video or
whether anyone cheated.

## A slow-motion repeat

[Loan Shark Joe describes using save states](https://www.youtube.com/watch?v=vaUaaefKrTY&t=225s)
in an NES Ghosts ’n Goblins run. The [upload shown later in the video](https://www.youtube.com/watch?v=vaUaaefKrTY&t=367s)
also labels the assistance. The available recording is a retrospective
with commentary, close-ups and slow motion. It gives us an example of an
admitted technique and a known edit. We cannot establish from it what
reviewers were told or what any leaderboard accepted.

Watch the [jumps at 5:26 and their repeat at 5:33](https://www.youtube.com/watch?v=vaUaaefKrTY&t=326s).
We used `2g7jj4.mp4` from the [archived copy](https://archive.org/details/youtube-vaUaaefKrTY).
Both inputs below use that same 1280×720, 30000/1001 fps file. The first
window ends immediately before the second. No playback rate was supplied.

```sh
joe="$src/2g7jj4.mp4"
for first in 9680 9270
do
    python3 tools/sentar compare "$joe" "$joe" \
        --ref-crop 224,37,834,646 --crop 224,37,834,646 \
        --ref-skip "$first" --ref-frames 287 --skip 9967 --frames 285 \
        --speed auto --motion-window 3 -o "$out/joe-$first.json" \
        --review "$out/joe-$first.html"
done
```

| Earlier window | Estimated speed | Pictures passing all filters | Motion overlap |
| --- | ---: | ---: | ---: |
| Jump sequence | 0.5× (58 of 59 anchors) | 245 of 285 | 96.53% |
| Different passage | Inconclusive (2 of 12) | 0 of 285 | — |

The fitted rate was 0.49794. Pictures **9,980–10,224** (332.999–341.141 s)
aligned to **9,778–9,900** (326.259–330.330 s). There were 91 distinct
changing reference pictures. The mean RGB channel error was 2.40 on
a 0–255 scale. The match identifies an editorial repeat. There is no
evidence here about how the earlier pictures were made.

As a separate test, we compared the surrounding passage with a published
TAS by [Arc and Koh1fds](https://toolassisted.run/runs/M3173/)
([FM2](https://raw.githubusercontent.com/ToolAssisted-run/archive/main/games/nes/ghosts-n-goblins/runs/M3173/M3173.fm2)).

```sh
python3 tools/sentar scan "/path/to/Ghosts'n Goblins (USA).nes" "$joe" \
    --tas "$src/M3173.fm2" --skip 9190 --frames 1010 \
    --crop 224,37,834,646 --overscan 21 --ignore 0,0,256,54 \
    --ignore 235,197,21,30 --shift 2 --smooth --challenge 0 \
    -o "$out/joe-tas.json" --review "$out/joe-tas.html"
```

The 29,300-row reference yielded **zero qualifying spans**. Averaging
the retrieval grid helped locate similar scenery, but even the best
proposed picture had a mean RGB channel error of 34.62, above the
limit of 22. This shows why searching for a known TAS cannot settle
a claim about save states. Someone could play every section themselves,
choose among many attempts and never copy a frame from that TAS.

## Source fingerprints

These SHA-256 values identify the exact video encodes, uncompressed
cartridges and extracted FM2 files used here. The source media and
cartridges are not distributed with sentar.

| Input | SHA-256 |
| --- | --- |
| Standalone game | `0b3d9e1f01ed1668205bab34d6c82b0e281456e137352e4f36a9b2cfa3b66dea` |
| Two-game cartridge | `23ec3f6bb68f8774070ce936869e7f62ac3490449f58e62d6ed33a0fb385d456` |
| Kryisu | `4d4e88dfd4a3fc479c9f19c125ca313df41d9f1d60204ea85a781f685e24a477` |
| Niftski | `1b4b5e5689a6ee6dd89f84a92d977295175a3629efd9b9c86ca58f44463d8355` |
| LeKukie | `caa5523fa1eafd47b6b1a4b02e38a235241ec36bd606a93392adf58539420cad` |
| Kosmic | `f8a7eff51398910c3f5ee54b19ea03a0887f02f6401886849fdc3a36bf748ea9` |
| Badabun | `dc1cf3fadeba94e18fb8a105e24f3aa8bcc6b9d6e14eaeccfee96b5d97d4392c` |
| darbian | `989e2ddf125849c98bae024756c98e95b3d676869d39318b6572d0047a3225f7` |
| klmz | `ed37f05ae73575d604308cec3539eb08ad8448809fd92f9009648f07bf5544cb` |
| HappyLee | `66f28af696f95f642ae962829d51a4d7071ee3255cf39b277c84c6f3ff6e191b` |
| Loan Shark Joe | `fbb9ac074836c3adb4eebc6b926c750fbb954f9e46837cf30b7c18d444fbbdd0` |
| Ghosts ’n Goblins (USA) | `a263db625853b563aca356a8651f69c9092428dd2b665b6fd5c75ea5b1439d31` |
| Arc and Koh1fds | `25e8b7170e745a86ec9b4586bebb9d8737fc49ffd19a927e3e20d7e4b13bbb3c` |
