# Where two recordings meet

[**Watch Badabun’s run with reconstructed inputs** · 8:50](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/badabun.mp4) · [See the two split frames · 1:00](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/badabun-evidence.mp4)

[Full cut in this checkout](badabun.mp4) · [One-minute cut](badabun-evidence.mp4) · [Playback controls and CLI](../../sentar/README.md#search-the-missing-rooms) · [All examples](README.md)

Look just below the score at **1:28** in the full cut. A moving platform reaches the status bar and loses its top edge. At **6:33**, two fish jump past the same line and the tip of a third fish appears above it. Watch the three strips together at one eighth speed.

[![Three unmodified game strips for picture 8375. The top follows klmz. Two lower fish track darbian.](badabun-fish.png)](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/badabun-evidence.mp4)

These measurements strongly support a **composite game feed** in the published recording. Different parts of a single picture track two independently timed game sequences. Button difficulty alone would be much weaker evidence. This test cannot identify who assembled the video, their intent, what the person on camera pressed, or which generation of a recording was used.

## Follow the cut

The left panel preserves the full presentation, including the person, game, heart graphic and timer. The right panel displays one candidate controller and the 2 KiB of CPU RAM read from that replay. The mint pixels mark changes. A tilde marks an input timed between recorded pictures. The clock above the picture refers to the original upload. The table uses times in the edited video.

| Full cut | Look for | Original picture or interval |
| --- | --- | --- |
| 0:00 | Buttons to video, then video to buttons | Same short action in both directions |
| 0:09 | The overlay starts counting | 209 |
| 0:21 | The status bar disappears and the coin icon flashes late | 428–499 |
| 0:30 | Eleven coins vanish. The counter rises twelve times | 430–499 |
| 0:36 | Compare the counter and the remaining coins across three sources | 499 |
| 1:28 | Moving platform, then the diverging scores | 1,805 and 1,822 |
| 1:53 | The world number changes over the old room | 2,021–2,028 |
| 2:51 | Two counter changes in 4-2, then an early room change | 3,487, 3,582 and 3,725 |
| 4:51 | Test every two-row input choice at the wall | 6,302–6,303 |
| 6:03 | Two more side-by-side score checks in 8-4 | 7,901 and 8,109 |
| 6:33 | The top of a third fish, followed by another room change | 8,375 and 8,413 |
| 7:15 | The overlaid clock freezes | 9,103 |
| 7:27 | Review the discrepancies, including inconclusive tests | All measured intervals |
| 8:28 | Hear Ratnes, then the pitched-up recording | Same phrase |

The cut omits the preamble and closing commentary. It keeps all 9,185 original pictures from 204 through 9,388 in order, with pauses, inserts and slow motion. The display changes at 60,000/1,001 Hz. The underlying video has half that many samples. [Full edit list](../../sentar/examples/badabun/edits.csv) · [Short edit list](../../sentar/examples/badabun/excerpt.csv)

## Which buttons came from where?

**This is a reference-assisted analysis.** The input file on [klmz’s TAS publication](https://tasvideos.org/1080M) supplied the reference. The [RNM conversion](../../sentar/examples/klmz-1080m.rnm) has 17,890 playable inputs. Every one agrees with the decoded FCM after its initial neutral reset row. There are no guessed buttons in that conversion. This answers a different question from recovering the controller behind a recording with no reference.

1. Replay the movie in Ratnes and leave the top 40 rows out of the video fit. Find seven local matches covering 6,762 of 10,352 recorded pictures. The fit allows capture skips and repeats.
2. Find black transitions and playable rooms. For six of them, estimate Mario’s position, facing, camera motion and jump sounds from the upload. Search sequences with the lifted game. Keep the complete candidate state with each path. Never add opposite directions in these searches.
3. Start Ratnes from power-on for each new RNM. Play its unchanged reference prefix and then the proposed inputs. Check the predicted RAM and compare the new pictures and sound to the recording. No RAM is copied into the console. The room searches take precedence over overlapping reference matches in the display.
4. Test the status bar, the external clock and the alternative footage independently of the search for controller buttons.

[Input timeline](../../sentar/examples/badabun/inputs.csv) · [Status readings](../../sentar/examples/badabun/status.csv) · [Discrepancy log](../../sentar/examples/badabun/discrepancies.csv) · [Measurements](../../sentar/examples/badabun/measurements.json)

The combined timeline proposes inputs for **every picture from 129 through 9,035**. Of 8,907 pictures, 6,619 use aligned reference inputs and 1,604 use the room searches. Another 443 interpolate a reference clock, 103 cover entrances, 134 cover exits and four mark a fade. `between` rows give unsampled inputs on the proposed clock. `restart` changes the playback anchor. `outside` has no supported mapping. These files preserve uncertainty about the controller and intervening time.

| Room replay | Source pictures | Predicted RAM rows reproduced | Player and scroll within 4 px | Score / coin / timer disagreements |
| --- | ---: | ---: | ---: | ---: |
| [1-1](../../sentar/examples/badabun/1-1-000429.rnm) | 429–499 | 142/142 | 58/67 | 27 / 27 / 6 |
| [1-2](../../sentar/examples/badabun/1-2-001344.rnm) | 1,344–2,013 | 1,345/1,345 | 519/562 | 515 / 9 / 50 |
| [4-2](../../sentar/examples/badabun/4-2-003391.rnm) | 3,391–3,714 | 651/651 | 249/309 | 168 / 138 / 90 |
| [8-4 a](../../sentar/examples/badabun/8-4-007710.rnm) | 7,710–7,982 | 548/548 | 267/267 | 84 / 0 / 99 |
| [8-4 b](../../sentar/examples/badabun/8-4-008057.rnm) | 8,057–8,204 | 304/304 | 139/142 | 96 / 0 / 18 |
| [8-4 c](../../sentar/examples/badabun/8-4-008280.rnm) | 8,280–8,397 | 243/243 | 112/112 | 0 / 0 / 30 |

Every search reached its intended exit in full emulation. The RAM comparison is **between two simulations**. It verifies the lift on the chosen path, and says nothing directly about the contents of the recorded machine. In 1,459 positions with a sprite measurement, 1,344 passed the four-pixel check and 115 missed. A further 115 had no usable sprite measurement. The counter columns count pictures where both values were readable and differed. One persistent difference can account for hundreds of rows.

The six files run from power-on with their own prefixes. Concatenating the proposed room inputs into a single controller file failed. In the first attempt Mario died in 1-1. Waiting for each pipe exit recovered more of the route, then the 4-1 enemy pattern differed. A failed search is inconclusive. The video does not present all six rooms as one verified console trajectory.


## Check the split

The test aligns each room using gameplay lower down. In rows 15–55 of the
256×240 game image it then counts reddish pixels, masking the coin icon and
edges. Sentar picks the horizontal cut on even pictures and counts mismatched
pixels on odd ones. Lower counts mean closer agreement. At the middle red
threshold of 110 the best cut in both examples was just above row 31.

| Odd pictures | klmz alone | darbian alone | klmz above, darbian below | Other way round |
| --- | ---: | ---: | ---: | ---: |
| 1-2 platform | 6,500 | 4,438 | **1,883** | 9,055 |
| 8-4 fish | 4,432 | 1,667 | **1,473** | 4,626 |

The same ordering against the two single feeds held at red thresholds
90 and 130. Four other rooms and all six comparisons with the Kosmic
recording were inconclusive for this split test. Adjacent frames are
correlated. These comparisons have no calibrated false positive rate.

Other measurements have narrower interpretations.

* The visible timer advanced two labels at a time 468 times. Each double
  step was 19 pictures after the preceding one. The counter read 05;12;12
  after 296.763 seconds of recording. This describes an overlay clock.
* With the prefix through row 12,411 fixed, Sentar checked every P1 pair
  for rows 12,412 and 12,413. It kept P2 fixed and released P1 on row
  12,414. Of 65,536 pairs, 160 reproduced the **exact TAS pictures** at
  12,412 and 12,414. All 160 used opposed directions. Other initial
  states, longer histories or a lossy picture match could change that result.
* The game audio fits a pitch ratio of 1.123 and a lag parameter of
  260 ms. Playing the material faster could explain a higher pitch.
  Separate pitch processing could also do it. The track alone gives
  no reliable speed multiplier for this video.

## Reproduce it

Use the original [Badabun upload](https://www.youtube.com/watch?v=OWn0XgBJuLI)
as input, **not the edited demo**. The [darbian recording](https://archive.org/details/2016-10-05_4-56-878_Super-Mario-Bros-any-darbian)
is the 2016-10-05 run. The comparison named Kosmic uses a 640×360,
30 fps encode. Check the exact SHA-256 values under
`video_sha256`, `reference` and `recovery.comparisons` in the
[measurements](../../sentar/examples/badabun/measurements.json).
No game image is included. Start with a clean output directory.

```sh
game='Super Mario Bros. (World).nes'
python3 tools/sentar scan "$game" badabun.mp4 --preset badabun \
    --recover rooms --audio --test-pair longest \
    --compare-run darbian darb.webm 424,0,856,720 \
    --compare-run Kosmic kosmic994.mp4 226,42,384,282 \
    --timeline alignment.csv --review review.html -o report.json
for movie in tools/sentar/examples/badabun/*.rnm
do
    python3 tools/sentar verify "$game" badabun.mp4 "$movie"
done
```

You can omit both `--compare-run` lines for the single-recording scan
with the TAS. The source comparisons and split test then stay out of
the report. The published JSON omits per-picture arrays to save space.
The complete command regenerates them and writes the two RAM streams.
The [earlier tests](../../sentar/recordings.md#count-the-coins) describe
the independent coin count and controls.
