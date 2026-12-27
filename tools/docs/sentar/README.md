# sentar · From a recording to a replay

[**Watch Badabun’s run with reconstructed inputs** · 8:50](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/badabun.mp4) · [See the two split frames · 1:00](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/badabun-evidence.mp4)

Pause at **6:39** to see three fish in one picture. Compare the [two source sequences](badabun.md#check-the-split), then [step through the controller, RAM and timing evidence](badabun.md). This demo uses a known input movie and six separately searched rooms.

## Try the short tutorial

[Watch the 56-second demo](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/sentar.mp4) · [MP4 in this checkout](sentar.mp4) · [Interactive version](demo.html) · [Command reference](../../sentar/README.md)

Can a button press explain a particular jump? With the right game image,
sentar can try a press, play forward, compare the resulting pictures and
save the whole attempt as a [ratnes movie](../../../docs/movie-format.md).
It can then remove the press and show you where the two stories diverge.

The tutorial is silent. For frame stepping, save [the HTML file](https://raw.githubusercontent.com/mikolalysenko/ratnes/main/tools/docs/sentar/demo.html)
and open it locally. Pick a chapter, drag the time slider or click the
picture and use Space and the arrow keys. All the pictures and data are
inside that file. The chapters below also serve as a text version.

## Try it with just Python

Run these from the repository root. The two commands inspect saved measurements.
They need neither a ROM nor a video download.

```sh
ex=tools/sentar/examples
python3 tools/sentar time "$ex/niftski-run.json" 1515 19174
python3 tools/sentar inputs "$ex/kryisu-reconstruction.rnm" "$ex/kryisu-hidden.rnm"
```

In the first result, look for **17,687 NTSC frames** over 17,659 video
intervals. In the second, read the A line as shared, reference and inferred
events. On the included pair, 195 presses agree, out of 197 on the controller
display and 196 in the reconstruction. Look at the releases too. The same
press can be held for different lengths of time.

## Recover a movie of your own

Use a matching recording and cartridge, a [ratnes build](../../../README.md#building),
Python and FFmpeg. Keep the JSON file next to the RNM. The JSON tells the
checker which video pictures, crop, clock and error limits to use.

```sh
game='Super Mario Bros. (World).nes'
python3 tools/sentar "$game" stream.webm --preset smb --frames 600 \
    --keep-prefix --review search.html -o run.rnm
python3 tools/sentar verify "$game" stream.webm run.rnm --review check.html -o check.json
```

This example expects the standalone NTSC game and a roughly 60 Hz stream
that includes the opening. Open `search.html` and check the crop, the menu
timing and the first disagreement. If tracking stops early, check the saved
prefix and [resume the search](../../sentar/README.md#resume-a-partial-search).
The [recording presets](../../sentar/README.md#mario-recording-presets)
explain which cartridge, controls and parts of the screen each preset assumes.
For another game, begin with a [short clip](../../sentar/README.md#start-with-a-short-clip).
For a TV recording, see the [two views of a CRT](../../sentar/recordings.md#two-views-of-a-crt-run)
and the [off-axis test](../../sentar/experiments.md#simulated-off-axis-capture).

## In the video

### 0:00 · Read a movie row

Each `f` line holds the controller inputs for one step. Player 1 is
written in the order Right, Left, Down, Up, Start, Select, B, A.
For example, `f . .......A ........` holds A on the first controller.
A dot in a button column means released. The video slows down the rows
so you can compare the inputs and the pictures.

### 0:05.5 · Recover twelve bytes through noise

[Generate the little test game](../../sentar/experiments.md#when-the-buttons-are-visible)
and its recording. Each of eight squares drops when its button is held.
The decoder sees the squares in the opposite order from the movie columns.
The recording starts after seven idle rows and has scaling, noise and
H.264 compression. Sentar tries 256 controller bytes on each of 12 pictures.
No decoded picture equals the raw replay. With a limit of 80 per color
channel, exactly one history survives all 3,072 trials.

```text
00 ff a5 5a 01 02 04 08 10 20 40 80
```

### 0:15.5 · Remove one A press

Add [`--audit-presses A`](../../sentar/README.md#remove-one-press-at-a-time)
to that search. On video picture 4, movie row 11, the original maximum
error is 27. Removing A moves one 8×8 square up by 32 pixels. Both the
old and new positions count, leaving 128 pixels over the limit. That press
matters even though the game occupies only a small part of the screen.

### 0:23 · Share work between inputs

In this [two-row Mario experiment](../../sentar/README.md#add-a-game-specific-lift),
256 input bytes lead to four groups of states. The game stores all the
buttons, then uses only some of those bits. The `--game-lift smb` search
checks which differences survive each continuation. It runs **1,280
frame trials and 1,025 observer checks**, down from 65,792 ordinary
trials. Both searches retain all 65,536 histories. One saved movie
can represent many explanations of the same picture.

The [controller lift](../../sentar/README.md#reduce-the-search-with-lifted-controller-reads)
also works without a game profile. Custom [profiles](../../sentar/README.md#write-a-profile)
can propose memory locations for a particular cartridge. A runtime guard
checks those proposals against the emulator. The search itself has no
formal proof.

### 0:31.5 · Check the result against a hidden display

We hid the controller display during the search on
[Kryisu’s 4:57.976](https://archive.org/details/4-57_20261130).
The chart shows a [second reconstruction after deleting an unnecessary
220-row hold](../../sentar/recordings.md#what-happens-if-we-remove-the-extra-jump).
All 195 remaining A presses lined up with the display. Two displayed
presses were missing. Only 146 releases and 9,996 of 18,854 whole pads
agreed. The earlier example files in the Python exercise give 9,995
whole pads and one extra inferred A press. Both results round to 53%.

![Press and release matches in the first reconstruction](../../sentar/examples/kryisu-run.svg)

### 0:41 · Time a run with two clocks

On [Niftski’s 4:54.299](https://www.youtube.com/watch?v=gWerwfLe-MU&t=25s),
[visual cues from Kryisu’s run](../../sentar/recordings.md#from-the-stream-to-the-axe)
located the start and finish. The stream timestamps give **4:54.317**.
The replay has 171 steps without a video sample and 143 repeated pictures.
The net 28-step difference maps the two events to movie rows 644 and
18,331. Their separation gives **4:54.299** on the console clock.
A different alignment can change individual assignments. The
[hidden-region check](../../sentar/recordings.md#checking-the-clock-with-hidden-pixels)
tests whether one clock can also explain the hidden score, world and timer.

![How the video clock and replay clock separate over the run](../../sentar/examples/niftski-clock.svg)

### 0:51.5 · Check what the evidence supports

The [verification command](../../sentar/README.md#independently-check-a-reconstruction)
plays the candidate again from power-on. You can also [look for pieces of a
known TAS](../../sentar/experiments.md#scanning-a-full-movie-and-locating-edits)
or [compare counter updates with disappearing coins](../../sentar/recordings.md#count-the-coins).
Preserve the original footage, check the same measurement on controls and
repeat with nearby timing and error settings. A match demonstrates a way
to produce the measured pictures. A failed search can follow from the
wrong ROM, dropped frames, an inaccurate crop or a search budget.
**Neither result identifies a player or establishes cheating.**
