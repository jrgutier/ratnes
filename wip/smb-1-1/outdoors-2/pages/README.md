# Pages 1 to 5, one book each (30 December 2026)

**No bound comes from this yet.** The public bound for `smb-1-1` stays 434. These are parts for a higher one.

Loader page = byte 0725, the page the level loader is drawing. Each book follows everything outdoors while the loader is on one page and ends when it reaches the next. Same labels as in `../README.md`.

| book | loader positions | rows | game | false-a | false-b |
|---|---|---|---|---|---|
| q1 | 01/08/00 to page 2 | 1,056,503 | **CHECKED**, 62 s | refused at DCDF | refused at F0BA |
| q2 | 02/00/00 to page 3 | 1,084,656 | **CHECKED**, 64 s | refused at DCDF | refused at F0BA |
| q3 | 03/00/00 to page 4 | 1,084,782 | **CHECKED**, 63 s | refused at DCDF | refused at F0BA |
| q4b | 04/02/07 to page 5 | 1,074,857 | **CHECKED**, 63 s | refused at DCDF | refused at F0BA |
| q5 | 05/00/00 to page 6 | 1,085,529 | **CHECKED**, 64 s | refused at DCDF | refused at F0BA |

Nothing is assumed and nothing is cut in these five. `liftcheck` ran with 2 threads, SHA-256 `5356febc3f44...`.

**What acceptance says:** as for p89, from the one state in the claim file, which is written into memory and not reached by play, the claim holds until the book ends, and every row of the book was checked. **What it does not say:** that the exits of one page fit the start of the next. That is not done.

## Reproduce
`ROM=... BW=... LIFTCHECK=... OUT=... bash pages/page.sh q3`. The false games come from `tools/falsify.py`, stored as `$OUT/false-a.nes` and `$OUT/false-b.nes`. The settings are derived from the game, so they are not stored here; their hashes are:

```
8969ffaccff0e5df8f25e81b1bc513091caa27d56718fd87dafcfd6dbd42fc5e  q1.cfg
69a699901e13ddb91b2757d4701ed1183ee1667947b4b8798d55b0bef54ba9aa  q2.cfg
42d1333742d1ead704408778eb150995fd73dba484c82f95f76f3a58c3e88900  q3.cfg
904c2d5febc9d883f61cddfb35e3c2b9698fd2b8f900f03cab6ad6c9be28e441  q4b.cfg
6b7603845d1eee9a1d742f86a84a91f5d14bc8931d76c0557c084217828d53d3  q5.cfg
042613f7e88049f4a7866e1072a56b0e07d00a9017b04c7c5f7924c487b84d25  q1.rltj
cad70d42f19ce713d29b74470e0c192179824d63fa6d1f624ffe977fbf722abf  q2.rltj
957be143f111513cd7fe29dd1b90464b0ad3c1710b67320532b8e23842f5dfae  q3.rltj
7b9dbe321b2f0a81bed9790dc20f5e05fbb4e7c961b368b11206ec266877b797  q4b.rltj
ae5fd9fcd6191433d14757fef93f98e4498791700a32c442610fe69790118f37  q5.rltj
```
New generator options: `lap=1` follows pages 1 to 6 one by one (in pairs, as before, a one-page book never ends, because 0725 = {3,4} never meets the end test); `from=COL/PHASE` picks the first loader state in `lpage`.

## The gap: first eight frames of page 4
Started at 04/00/00 (`lpage=4`), the writer closes with 1,090,038 rows and one broken line, `89A2 byte 0398 {01}`, and `liftcheck` refuses the book at exactly 89A2. 0398 is the vine flag.
- [READ] Only the colour record of the step 04/01/01 to 04/02/00 can write 01 there, and only if 0340 = 48 at that moment. That takes a block hit in a column 4 mod 16 with list 1 already long (0300 = 3E or 39), so about four score payments at once, while Mario is inside the ground.
- [MEASURED, not a proof] 500 random runs, 317,909 states up to column 66: list 1 never longer than 25 hex, never more than one score payment at once, 0340 never odd.
- [READ] A flag of 01 matters only if enemy slot 5 is then used (B94B), which needs 0739 = 1D or 00.

So either bound the number of score payments (012C and up, with Mario's upward speed after a stomp), or allow 0398 = 01 and rule out 0739 = 1D and 00 at the start of page 4.

## Second round: price, real start, two open problems (30 December, later)
- **r5** = q5 with `gate=1 price=1` and `gen/notile.py r5.cfg 24,25` (no flagpole tile in the map cells and in 03E8/03E9, so touching the pole is no way out on these pages). 0 broken lines; `liftcheck` accepts the book, both false games are refused (DCDF, F0BA). It is the one-contract form that was checked, not the frames form, so the price itself was not used as a claim yet. **CHECKED.**
- **h1** = page 1 started from the ways out of `joints/start/s00n` instead of a hand-set state (`gen/opened.py`, `pages/seedfill.py`, `pages/from.sh`, `BWNEWREL=1`). `pages/fits.py` finds no byte that doesn't fit, and the writer closes it with 0 broken lines. **WRITER only.** The first refusal by `liftcheck` (`entry of a book, row=1`) was my test claim leaving register A open; A must be one of 90, B0, D0, F0. With that set, the entry passes and `liftcheck` stops at `link to a book`, because the claim asks for less than the price at the ways out; that needs the real join.
- **h2** = page 2 started from the ways out of h1. Closes with **45 broken lines** (88FD, 8903, BEF4): h1's ways out allow 0340 and 0300 values that only come from four or more payments in one step.
- **Correction to h1 and h2:** with `BWSTARTROWS` the writer still adds the "Mario anywhere" start row of the cfg, in which the camera and the loader debt are open. So neither run started from the real start alone, and their wide ways out may come from that row. That h2's broken lines need too many payments in one step is still so; that they can follow from the real start is not shown.
- **k4a** = page 4 up to 04/02/00 with `sink=1` (needs `-DNPS=16`) and `gen/ground.py k4a.cfg endcol=2`: no pits before column 69, and the speed limit near the ground from `outdoors-1` with speeds 04 and 05 kept apart. Closes with **99 broken lines**; hits of ground row B0 are still there, so 0398 = 01 is too. The limit is lost somewhere, not found yet.
- [MEASURED, not a proof] 439,133 more random states up to column 66: Mario is never below 00CE = B0 while 00B5 = 01.

**What both open problems come down to:** too many score payments at once. That needs a limit on how many enemies can be loaded by a page, which needs the camera tied to the loader (`../facts/camera.md`, statement (a) and (b)): on page 1 at most one goomba, on page 2 two, up to column 66 four [MEASURED: 0739 at most 05, 07, 0B, 0B].

## Third round: camera and enemy limits (30 December, later still)
- **f13** = page 1 from the ways out of `joints/start/s00n` plus a wide start row "Mario anywhere, camera and enemies as at the start" (`gen/hold.py`). With `cam=1` the camera is tied to the loader (`../facts/camera.md` a, b). Order: `gen.sh .. cam=1 lpage=1`, `notile.py`, `opened.py`, `fewer.py CFG 05 1`, `enemypage.py`, `hold.py`, `rightedge.py`, `firstslot.py`, `pairhit.py`, `payers.py CFG 1`. The writer closes it with **0 broken lines** in 438 s (10,071 contracts, 1,038,479 rows). On this page 0739 stays at 03 or 05, 073D at most 22, 03A1 = 00. **WRITER only.**
- `liftcheck` refused f13 at the call of C30E: the entry kept an own pair (0739, 000F) after `edrop` had dropped 0739 from it. Fixed in the writer. **f15**: closed again, 0 broken lines, same size, 412 s; `liftcheck` now gets past the calls and stops at "entry of a book" (row 1), because the test claim names one state only. That needs the join. Both falsified games are refused ($DCDF, $F0BA). So page 1 from the real start is **not accepted yet**.
- What each script was needed for: start rows without a value for a sum erased it everywhere (writer, `fillsums`); 071F = 0 and "under way" joined at 92B0; carry of 071D + 30 joined with the page (C164); all five enemy places open although the first goomba always takes place 0; empty places let through when two enemies touch (DA5A); len300 still counted six payers.
- `writer/oldform.cpp` writes a compact book in the old form, for `callchk.py`, `entrychk` and `links.py`.
- **Page 2 does not close yet** (start rows: ways out of f15, `pages/seedfill.py .. split=739,73B,73A,F:..`). Every run ends with STOP "entry of 93FC splits into classes". WRITER only, nothing here went to the checker.
  - Fixed on the way: `enemies.py CFG 2` ties 073A - 073B to 0739 from both sides; one start row per joint value of 0739, 073B, 073A, 000F; the start rows keep page 1's own pairs (no BWNEWREL: without the pair (009F, 0433) the falling speed creeps from 5 to 7F and the writer stops at BFF1).
  - Size at the stop: 5.6 million rows with the right screen edge kept apart everywhere (AF01: 10,800 versions), 1.65 million with it kept apart only while the next goomba can still come in (`only` lines in `enemies.py`).
  - Speed: `widew 34014 42` (0x84DE; new in the writer): a score timer that is below 2B takes all values up to 2A at once. The run gets to the same point about three times faster. Without the 42 it also covers the values that still have to pay, and the limit len300 is lost.
  - **Cause of the stop:** len300 is K = 40 + 14 N with N goombas that can pay (put-back 10, clock 6, block hit 24, 14 each). 0301 + 62 is the last byte in front of 0340, so N = 1 (54) is fine and N = 2 (68) is not: 0340 gets list data, the column routine writes from there on up to 03F9, and its entry changes.
  - **Can the game do it?** NOT PROVED either way. Two stomps in one frame are possible in the code: D9E5 raises 0791, and D90E takes the next enemy as stomped while it isn't 0. By hand calculation (not checked): the put-back comes 13 frames after a hit, a new hit 16 frames after it, so put-back and hit need the same 4 frames without a transfer (071F = 03 in the first). To exclude the 68, one of these has to be shown: the two goombas of page 2 (list places x = 1:60 and 2:80) are never touched together, or the 4-frame case can't line up with both awards and the clock.
  - Pages 3 and 4 have the pair of goombas as well (N = 4 or 5), so they need the same argument in a stronger form.
- **Page 3**, trial from made-up start rows (page 2's rows moved on by one page, not part of any proof): no stop in 11 minutes, then ended by hand.
- **k4g** = k4a with `gen/groundrow.py`: he now always lands from B0-B4, but the ground row is still hit from below, because he can pass B5 with speed 05 and a carry. The limit on sinking alone doesn't close page 4's first 8 frames. [NOT PROVED either way whether the game can do it]

## What is left before this raises the bound
1. The enemy limit above, then the gap in page 4 and page 2 from page 1.
2. Give the books the price (`price=1 gate=1`) and make each page's exits fit the next page's start rows.
3. Remove pole and pipe exits that cannot happen on these pages.
4. Pipe, room and lost-life ways out, then join (`../joints/`).

Estimate [CALCULATED]: 152 frames, 1 for the first step, then 4 for each column from 24 on. Column 96, the end of page 5, would give 441.
