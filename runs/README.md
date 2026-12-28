# Best Runs

Tool-assisted runs discovered and verified with `ratnes` across the NES games analyzed in this repository.

- Standard whole-frame runs that work across emulators without extra power-on settings are stored in **FCEUX `.fm2`** format (`<game>-<frames>.fm2`).
- Runs that require **sub-frame controller changes** (cycle-stamped `e` events) or an explicit **power-on clock phase** are stored in native **`ratnes` `.rnm`** format (`<game>-<frames>.rnm`, see [docs/movie-format.md](../docs/movie-format.md)).
- No ROM images are distributed here; bring your own cartridge dump matching the hashes below.

## Summary

| Game | File | Frames | Time (NTSC) | Category / Scope | Format & Notes |
| --- | --- | ---: | ---: | --- | --- |
| **Super Mario Bros.** (World, NROM) | [`mario-3416.fm2`](mario-3416.fm2) | **3,416** | `0:56.839` | Credits warp in World 1-2 (first Start to victory) | Standard `.fm2`. Verified on `ratnes`, Mesen (`4,976/4,976` identical RAM frames), FCEUX (old & new PPU), and all `26/26` power-on states. |
| **The Legend of Zelda** (USA, Collector's Edition, MMC1) | [`zelda-162.rnm`](zelda-162.rnm) | **162** | `0:02.696` | Staff credits & final screen (skips text pages) | Sub-frame `.rnm` (`11,054` `e` events), `0/0/0` clock phase. Verified on `ratnes` and Mesen 2.1.1. |
| **The Legend of Zelda** (USA, Collector's Edition, MMC1) | [`zelda-181.rnm`](zelda-181.rnm) | **181** | `0:03.012` | Whole ending (text pages + staff credits + final screen) | Sub-frame `.rnm` (`11,179` `e` events), `0/0/0` clock phase. Verified on `ratnes` and Mesen 2.1.1. |
| **The Legend of Zelda** (USA, Collector's Edition, MMC1) | [`zelda-191.rnm`](zelda-191.rnm) | **191** | `0:03.178` | Whole ending, returns cleanly to game main loop | Sub-frame `.rnm` (`12,361` `e` events), `0/0/0` clock phase, no open-bus execution after last input. Verified on `ratnes` and Mesen 2.1.1. |
| **Battletoads** (USA, AxROM) | [`battletoads-3349.rnm`](battletoads-3349.rnm) | **3,348** | `0:55.708` | Power-on to closing scene & text | Native `.rnm` recording required `power-on.dot-offset 1` (`get-first 0`). Verified on proof-checked `ratnes` (`run 51672481983`) and `tools/clocked`. |
| **Contra** (USA, UNROM) | [`contra-4598.rnm`](contra-4598.rnm) | **4,598** | `1:16.51` | Two-player Stage 1 warp to the full ending | [Requires a specific power-on phase](#4-contra). Verified in `ratnes`, `tools/clocked` and Mesen 2.1.1 with matching clocks. |

---

## Visual Previews

<table>
  <tr>
    <td align="center" width="25%">
      <img src="media/mario-3416.gif" alt="Super Mario Bros. 3,416 frames credits warp in World 1-2" width="210"><br>
      <b><a href="mario-3416.fm2">mario-3416.fm2</a></b><br>
      Super Mario Bros. — 3,416f (<code>0:56.839</code>)
    </td>
    <td align="center" width="25%">
      <img src="media/zelda-181.gif" alt="The Legend of Zelda 181 frames full ending from name screen" width="210"><br>
      <b><a href="zelda-181.rnm">zelda-181.rnm</a></b><br>
      The Legend of Zelda — 181f (<code>0:03.012</code>)
    </td>
    <td align="center" width="25%">
      <img src="media/battletoads-3349.gif" alt="Battletoads 3,348 frames ending warp" width="210"><br>
      <b><a href="battletoads-3349.rnm">battletoads-3349.rnm</a></b><br>
      Battletoads — 3,348f (<code>0:55.708</code>)
    </td>
    <td align="center" width="25%">
      <img src="media/contra-4598.gif" alt="Contra 4,598 frames Stage 1 credits warp" width="210"><br>
      <b><a href="contra-4598.rnm">contra-4598.rnm</a></b><br>
      Contra — 4,598f (<code>1:16.51</code>)
    </td>
  </tr>
</table>

---

## Per-Game Details & Replay Commands

### 1. Super Mario Bros. — `mario-3416.fm2` (`3,416` frames, `0:56.839`)

[Elián’s 3,389-frame run](../docs/optimality.md#the-3389-frame-replay)
is 27 frames faster. That recording is private. The download, images
and verification results here describe `mario-3416.fm2`.

- **Clock:** Counted from the first Start press (frame `40`) to the first victory frame in World 8 (frame `3,455`), matching the standard TAS clock (`17,826` frames for the Axe route). The `.fm2` includes trailing idle frames (`6,056` total) so the entire closing text finishes on screen.
- **What happens:** Triggers memory execution inside World 1-2 from power-on (zero savestates, zero planted bytes) and displays the full closing text (`THANK YOU MARIO! YOUR QUEST IS OVER. WE PRESENT YOU A NEW QUEST. PUSH BUTTON B TO SELECT A WORLD`).
- **Credits:** The route through World 1-1 (first pipe, bonus room, side pipe) is the one of [TASVideos #1715](https://tasvideos.org/1715M) by HappyLee. The second half of 1-1, from the side pipe to the flag, is taken from a movie that somebody made from an earlier run of ours; we don't know the name, so please tell us if it was you. The mushroom at the start of 1-2 was found with MrWint's search program [smb-opt](https://github.com/MrWint/smb-opt). The rest was searched for here.
- **Verification:** Replays identically in `ratnes` and Mesen 2.1.1 (`4,976 / 4,976` frames matching across all 2,048 bytes of RAM), reaches the full closing text in FCEUX (both old and new PPU), and finishes in exactly `3,416` frames across all `26 / 26` tested power-on states (all 24 clock phases plus `fill:FF` and `stripes`). Not yet tested on a real console.
- **ROM:** `Super Mario Bros. (W) [!].nes` (PRG+CHR MD5 `8e3630186e35d477231bf8fd50e54cdd`).
- **Replay & export:**
  ```sh
  ratnes run smb.nes --movie runs/mario-3416.fm2 \
    --split start=press-any:T --split end=ram:eq:0770:02,eq:075F:07 \
    --interval start..end --time

  ./tools/clip.sh export smb.nes -m runs/mario-3416.fm2 -o mario-3416.mp4 --hud pad1,frame,time,ratnes
  ```

<details>
<summary>Keyframe contact sheet (<code>mario-3416-sheet.png</code>)</summary>

![Super Mario Bros. 3,416 frames contact sheet](media/mario-3416-sheet.png)

</details>

---

### 2. The Legend of Zelda — `zelda-162.rnm`, `zelda-181.rnm`, `zelda-191.rnm`

- **Clock:** Last button frame from power-on (`162` = `2.696 s`, `181` = `3.012 s`, `191` = `3.178 s`); after the last input nothing is pressed and the game plays its ending by itself.
- **How it works:** Uses rapid sub-frame controller changes during the game's poll-until-equal controller routine (the same family of sub-frame tricks pioneered on *Super Mario Bros. 3* by Masterjun, ais523, OnehundredthCoin, and TASBot). Extending the routine past vertical blank nests frame handlers until the stack wraps and transfers control into the ending sequence.
  - **`zelda-162.rnm` (`162` frames):** Staff credits and final screen (skips text pages); reaches final screen by frame `1,364`.
  - **`zelda-181.rnm` (`181` frames):** Whole ending sequence (intro, text pages, staff credits, final screen by frame `3,828`); waits in open bus after last input.
  - **`zelda-191.rnm` (`191` frames):** Whole ending sequence returning cleanly to the game's own main loop (no open-bus execution — strongest candidate for real hardware).
- **Verification:** Each `.rnm` uses native cycle-stamped `e` lines replayed directly by `ratnes run` with default power-on (`alignment 0`, `get-first 0`, `dot-offset 0`, `fill:00`) and matches Mesen 2.1.1 across all 2,048 bytes of RAM through the final screen. Requires that specific power-on clock phase (`1` of `6`) and a sub-frame replay device on real hardware; not yet tested on a real console.
- **ROM:** `Legend of Zelda, The (USA) (Collector's Edition).nes` (whole-file SHA-256 `a968f14e8099b3c1ead3d38f843b47946eeb9fa6c4d1cff98989e2be9df6a5e5`).
- **Replay:**
  ```sh
  ratnes run zelda.nes --movie runs/zelda-162.rnm --frames 1700 --time
  ratnes run zelda.nes --movie runs/zelda-181.rnm --frames 3900 --time
  ratnes run zelda.nes --movie runs/zelda-191.rnm --frames 3950 --time
  ```

<details>
<summary>Keyframe contact sheet (<code>zelda-181-sheet.png</code>)</summary>

![The Legend of Zelda 181 frames contact sheet](media/zelda-181-sheet.png)

</details>

---

### 3. Battletoads — `battletoads-3349.rnm` (`3,348` frames, `0:55.708`)

- **Clock:** Power-on to last button (`3,348` frames; counted from 0, the last button is in frame `3,347`). After the last input, the closing scene is set up in frame `3,373` and the ending text stands by frame `3,406`. The file name still has the count that was given first, one too many.
- **How it works & credits:** Builds on the route of TASVideos `#3528` (by MESHUGGAH, feos, and Koh1fds) up to the Level 3 restart (Level 1 hidden warp into Turbo Tunnel, death before checkpoint), followed by a new `ratnes`-searched 30-frame ending sequence from frame `3,319`. Holds opposite directions (`L+R` or `U+D`) on `18` frames.
- **Verification:** Verified on the proof-checked `ratnes` binary (hosted run `51672481983`) and `tools/clocked` (`4,047 / 4,048` identical RAM frames; the lone post-ending bit difference at frame `3,691` is the PPU sprite-overflow flag unmodelled by `tools/clocked`). Requires `power-on.dot-offset 1`, `power-on.get-first 0` (encoded directly in the `.rnm` header). Note: diverges on Mesen 2.1.1 at frame `416` due to Mesen's taken-branch NMI timing difference ([docs/compare-sweep.md](../docs/compare-sweep.md)); executes open-bus memory and has not yet been tested on a real console.
- **ROM:** `Battletoads (USA).nes` (whole-file SHA-256 `2cc2a9afae9b9e875f0fd2f36affb615d81ce4301dbf530336fc23add999e63d`).
- **Replay & export:**
  ```sh
  ratnes run battletoads.nes --movie runs/battletoads-3349.rnm --frames 3420 --time
  ./tools/clip.sh export battletoads.nes -m runs/battletoads-3349.rnm -o battletoads-3349.mp4 --hud pad1,frame,time,ratnes
  ```

<details>
<summary>Keyframe contact sheet (<code>battletoads-3349-sheet.png</code>)</summary>

![Battletoads 3,348 frames contact sheet](media/battletoads-3349-sheet.png)

</details>

---

### 4. Contra

[**Download `contra-4598.rnm`**](contra-4598.rnm) · USA, NTSC · Two players · Last input on frame **4,598** (`1:16.51`)

**Keep `power-on.dot-offset 0` and `power-on.get-first 0`.** The movie sets the dot offset
and uses the default GET/PUT parity, so no command-line overrides are needed. It records
`power-on.alignment 0` and `power-on.ram fill:00`.

We tested all 24 NTSC [clock combinations](../docs/nondeterminism.md) in `ratnes` with
zero-filled RAM. **Four reached the ending and returned to Stage 1.** All four used dot
offset 0 and get-first 0, one for each sub-dot alignment (0–3). The other 20 missed the
warp. At the recorded clock settings, `fill:ff` and `stripes` also passed the replay checks.

From the repository root, use your own US cartridge dump as `contra.nes`. Continue past
the last input to see the ending and the start of the second loop.

```sh
ratnes run contra.nes --movie runs/contra-4598.rnm --frames 4605 --peek 0018,0019
ratnes run contra.nes --movie runs/contra-4598.rnm --frames 10500 --peek 0018,0019
```

The first command should report `0018=06`, `0019=01` during the ending. The second should
report `0018=05`, `0019=05` after the credits.

**Timing and route.** Frame 0 is power-on, so the file contains 4,599 input frames. The
players enter the Konami Code, select two-player mode and use spread shots to
[warp from the Stage 1 boss to the ending](../docs/second-game.md#contra-credits-warp).
Both controllers stay idle after frame 4,598. The helicopter escape, island explosion and
staff credits run for 5,900 frames (4,599–10,498). Stage 1 starts again on frame 10,499.

**Verification.** `ratnes` and `tools/clocked` agreed on all 2,048 bytes of RAM at each of
11,099 frame boundaries. The inputs never press opposite directions together. The warp uses
unofficial CPU instructions. Mesen 2.1.1 reached the same ending and second loop with
[`--mesen-start ratnes`](../tools/compare/mesen_trace.py), even though its RAM first
differed at `$0034` on frame 48. Mesen's own startup timing missed the warp.
Original NES hardware remains untested. The faster 4,292-frame search
has yet to produce a verified ending. See [issue #55](https://github.com/mikolalysenko/ratnes/issues/55).

**ROM identification**

- Whole-file SHA-256 `1f4a9b3f04e2f828688512c0b83611a87c3fc1bd4f85ed91da1b19abc5816d73`
- PRG SHA-1 `979494e7869ac7ab4815fdbd1dc99f893f713fbf`

**Video export.** The clip tool stops at the end of the input file. Record a copy with
idle frames first to include the credits and the start of the second loop.

```sh
ratnes run contra.nes --movie runs/contra-4598.rnm --frames 10650 --record contra-ending.rnm
./tools/clip.sh export contra.nes -m contra-ending.rnm -o contra-4598.mp4 --hud pad1,pad2,frame,time,ratnes
```

<details>
<summary>Keyframe contact sheet (<code>contra-4598-sheet.png</code>)</summary>

![Contra 4,598 frames Stage 1 credits warp contact sheet](media/contra-4598-sheet.png)

</details>
