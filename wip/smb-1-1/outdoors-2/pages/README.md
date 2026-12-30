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
- Page 2 before that (start rows: ways out of f15, `pages/seedfill.py .. split=739,73B,73A,F:..`). Every run ends with STOP "entry of 93FC splits into classes". WRITER only, nothing here went to the checker.
  - Fixed on the way: `enemies.py CFG 2` ties 073A - 073B to 0739 from both sides; one start row per joint value of 0739, 073B, 073A, 000F; the start rows keep page 1's own pairs (no BWNEWREL: without the pair (009F, 0433) the falling speed creeps from 5 to 7F and the writer stops at BFF1).
  - Size at the stop: 5.6 million rows with the right screen edge kept apart everywhere (AF01: 10,800 versions), 1.65 million with it kept apart only while the next goomba can still come in (`only` lines in `enemies.py`).
  - Speed: `widew 34014 42` (0x84DE; new in the writer): a score timer that is below 2B takes all values up to 2A at once. The run gets to the same point about three times faster. Without the 42 it also covers the values that still have to pay, and the limit len300 is lost.
  - **Cause of the stop (READ from traces of the writer; an earlier version of this note was wrong):** not the length of list 1 alone. 0340 gets a harmful value (86-BE) only if Mario hits ground row C0 from below at 00CE = CE with 0300 = 3E (or 39). With one goomba the older len300 (K = 82 with the mushroom's score and both colour records) excludes that; with two (K = 96) it doesn't, so the hit itself has to be impossible, as `../README.md` says for O2.
  - One source: the clock's routine B74F had one version for all callers. It can write 009F (time over), so it gave back a set, and a Mario below the ground line (00CE = D0-FF, always falling) came back rising and got to CE. `gen/risefall.py CFG` keeps rising and falling apart there.
- **Page 2 closes (g11)**, 30 December, from the ways out of page 1 (g5), 0 broken lines, 12,255 contracts, 1,496,313 rows, 704 s. `liftcheck` checks every row and refuses only "entry of a book" (row 1): the test claim names one state, so this needs the join, as page 1 does. false-a is refused at $DCDF, false-b at $F0BA. **Not accepted yet, no bound from it.** What it took, after `risefall.py`:
  - A second way to rise from below the ground line: a stomp at 00B5 = 02, 00CE = 00-05. It is still there; the harmful hit is excluded instead, by the length of list 1.
  - `gen/resid.py CFG N` (tables in `lim300.py`, `RES=1`): the length mod 7 tells what is in list 1, because every record but the put-back (10), the hit (24, or 10 without a coin) and the clock (6) is a multiple of 7 long. Two limits: `len300` counts 10 more once no put-back can come, `what300` ties the clock and the hit to 0787 and 0784. `limtest.py` tries every order of records in a window of four frames (127,120 states: none over a limit, no step raises a sum). By these numbers 0300 = 3E at a hit is impossible with one or two goombas, not with three or more.
  - Inside the hit (8A6D to 863F) the limits stay as strict as at the call; before, 3E was let in again there.
  - `start 35437` (8A6D): that routine has to be a contract of its own from the first step, or a hit that is met before the first put-back has no limit.
  - `gen/edge.py CFG`, run last: 071B from the carry at B038, 0739 between two INC, and `pbig` for AFDD: the writer didn't add 256 to the camera's sum when 071A goes from 00 to 01. The writer reported no broken line there; **liftcheck** refused the row.
  - Order: `f20`-type settings, `risefall.py`, the `start` line, `resid.py CFG 2`, `edge.py`. Page 1: `risefall.py`, `resid.py CFG 1`.
- **Page 3**, trial from made-up start rows (page 2's rows moved on by one page, not part of any proof): no stop in 11 minutes, then ended by hand.
- **Page 3 from page 2's ways out (p3a)** stops at the old place (entry of 93FC) at 3,187,573 rows, 1,109 s. WRITER only. With four goombas and the mushroom, four scores plus the clock still give 0300 = 3E at the harmful hit, as `limtest.py` says.
  - Letting the garbage through is no way out: 03E8 and 03EC can become 24, and 24 written into the map is a flagpole tile.
  - Plan [NOT DONE]: the way there is a stomp at 00B5 = 02, 00CE = 00-05, then rising to CE. That takes at least 10 frames at 5 pixels a frame, but a score is paid 5 frames after the stomp, so it has left the list by then. Needs 00CE in steps of 5 while he rises below D0, linked to 0110+i and 012C+i, and no fireball kills (`gen/nofire.py`, being tested on page 1).
- **Page 1 without fire power (n7)**: closed with 0 broken lines, 10,882 contracts, 1,177,954 rows, 539 s (settings: g5, `notile.py CFG 24,25,57,58,60`, `nofire.py`). WRITER only. The links 0645 = C1 => 0756 = 00, no power-up; 0756 = 01 => no power-up hold only if
  - the tile reader (E3E9) is called apart for 0756 = 00, and rows with tile C1 stay apart up to the block routine, so the address of the hit block is exact and its byte is rewritten;
  - D67A is called apart for 001B = 2E; 0645 is not a `forget` byte; the start rows state the links (`alsopair`).
  - Finding such places: `BWREL=645:C1:756:1` prints every row that is the first to have both.
- **The timing rules (`region.py`)** close page 1 too (1,919,864 rows, before the fire fix). There Mario is never rising below D0 with a live 000E, so page 1 does not need them.
- **Page 2 with `nofire.py` and `region.py`, first form (v2, v4)**: the writer closes both with 0 broken lines (24,940 contracts, 3,155,209 rows, 2,139 s and 2,661 s). **liftcheck refuses both**, on all three games at the same place: v2 at a call at 8082, v4 at the closure of the tick (8057). The link "award pending => timer at most 2A .. 30" changed its number over a call or the end of a frame, and the checker wants the same number on both sides.
  - So `region.py` now writes one sum per slot instead: 0100 for a pending award + the timer. A sum is an upper limit in each row and may change from frame to frame. Needs a writer built with `-DNPS=24`. **Page 2 with it (v5)**: closed, 24,940 contracts, 3,155,009 rows, 1,697 s. liftcheck: the real game is refused only at the entry of a book row (8057), the missing join; false-a is refused at DCDF, false-b at F0BA.
  - **In v5 the sums did nothing**: the settings had no `pat` line, so no row ever had one. Found with a trace of the sum itself. Since then `region.py` also writes, for each slot, `pat` (where the sum lives), `pset` (no award: at most 30, or a join with such a row loses the limit), and `pcarry` for every routine that can write an award or erase an enemy.
  - `goomba.py` (after `region.py`): enemies that touch could pay a score as shells do (DAB4), at any height of Mario. What the script states is in its head. "In use, so type 06" is false: when a bumped block kills a goomba, E018 runs on into E01B with what DA11 left in A, so the defeated goomba can become type 00 or 01. It needs `pcutx` (new in `writer/bw96i.cpp`: split on byte BASE + X only where X is known). Start rows only get a tie if they already obey it, so page 1 has to be made with it first.
  - Page 3's goombas come in groups, and the group's code doesn't clear 001E + i. So the kicked states (80 and up) have to be ruled out for empty places too. The one way to get there was an enemy that E87D had just erased with a bumped block "under" it (E035 gives it state 02), then D853 (D8D9). It can't happen: he's erased at 00B6 + i = 02, and then F239 gives 0F whatever his height, 03D8 + i isn't 0 and D853 leaves at D860. For the writer: calls split by enemy at F1AF, F1D7 and F239, the borrow kept at F241, the two laps of F239 kept apart. A bound on how far goombas fall would be the hard way.
  - Quick tests: `seedfill.py .. split=..,B6:..,2` makes start rows with goomba 0 already on page 2 of the screen. What took 230 s to come up came up in 2 s. Such rows are for tests only.
  - With all this, pages 1 and 2 are refused by the proved checker only for the missing join (page 1: 1,116,789 rows; page 2: 2,858,301 rows, 1,587 s), and both falsified games are refused. Page 3 in one piece ran out of memory (16 GB) after 57 million steps and 7.3 million rows, in 41,706 contracts. The trial without these facts stopped at contract 7,896. It hadn't hit the harmful case by then, which proves nothing yet. Halves don't help: the run never left the page's first column (the writer works in the order of the loader's column), so all of that is column 0 with four goombas.
  - The loop over the enemy places (AF01) was half of page 2's rows, split by facts about Mario that it doesn't ask for. `skipk` there for 070B and 0784 (`goomba.py`): page 2 closes with 16,020 contracts and 2,008,017 rows instead of 20,325 and 2,858,301, 0 broken lines, and `liftcheck` says the same as before on all three games. Leaving out 001D or 0300 as well makes it larger again.
  - Memory: about 1.5 to 1.8 KB a row. A swap file on the container's disk works (`mkswap`, `swapon`); raise `CAPKB` to match.
- **Three ways to rule out the harmful hit (ground row C0 hit from below, 00CE = CE, 0300 = 3E) on page 3.** [READ FROM THE CODE and CALCULATED, nothing here is proved]
  - *Score timing* (`region.py`, `goomba.py`): a stomp's score is paid long before he is up at CE. Open: goombas killed by a bumped block (E18E), which the writer allows at any height. In the game he needs at least 14 frames from CE to page 2 of the screen, and the bumped block is back after about 11 to 14. A sum over 0784, his height and his fall speed could say this: his fastest fall from CE (gravity 90) leaves 0784 at 2 when he gets to page 2. With whole speeds only, the sum leaves about 3, so it needs 0433 too.
  - *Gravity*: once he falls, 0709 = 070A = 60, 70 or 90 until his next jump, so after a stomp at 00B5 = 02 he gets no higher than E8. Open: a power-up taken in mid-air sets 001D = 00 (D800), and then he can jump again; and 070A = 28 from the level's start until the first jump, with which he reaches CA.
  - *No pits*: on pages 1 to 3 he lands at C0-C4 at the latest. Open: he can pass B4 with a step of 5 and a carry, and a ground tile bumped from below is 00 for some frames while a goomba stands on it (E007).
  - *Score timing on page 3, whole page*: after 72 minutes, 36,567 contracts and 5,535,926 rows, still in the first column, the writer reaches the harmful hit and stops (entry of 93FC). Dropped.
  - *No pits* is now the main way (`gen/nopit.sh`; `ground.py`, `groundrow.py`). [WRITER ONLY, no checker run yet] Page 3 with made-up start rows: past the middle column with 2.4 million rows and no stop. Page 1 with the ground ahead assumed solid (its cells 0688-068F and 0698-069F are 00 until they are loaded): closed, but with 67 broken lines, since he could still bump ground row B0 from inside. `groundrow.py` now adds the facts for that: b6 (rising at BE-C0 only with speed FB or FC), b7 (small Mario doesn't stand at BE or BF), q1 and q2 (small exactly if his power is 0), and rows apart by 000E and 0747 while he grows or shrinks. Being tested.
  - What a book row lists isn't enough to tell where a long list comes from: the writer leaves out limits that nothing needs.
- **Page 3 from v2's ways out (v3)**: 0340 can still get 86 when the block is hit. The start rows already have long lists (0300 up to 3E) while Mario rises, also for 00CE = D0-E6, where the timing argument says the list must be short. Where that comes from is [NOT FOUND yet]. v3 was stopped by hand.
- **k4g** = k4a with `gen/groundrow.py`: he now always lands from B0-B4, but the ground row is still hit from below, because he can pass B5 with speed 05 and a carry. The limit on sinking alone doesn't close page 4's first 8 frames. [NOT PROVED either way whether the game can do it]

## What is left before this raises the bound
1. The enemy limit above, then the gap in page 4 and page 2 from page 1.
2. Give the books the price (`price=1 gate=1`) and make each page's exits fit the next page's start rows.
3. Remove pole and pipe exits that cannot happen on these pages.
4. Pipe, room and lost-life ways out, then join (`../joints/`).

Estimate [CALCULATED]: 152 frames, 1 for the first step, then 4 for each column from 24 on. Column 96, the end of page 5, would give 441.

## Stopped on 30 December 2026

Upstream has a checked bound of 1,803 frames, so the pages here no longer lead to a better number.
The work towards 435 was stopped. What was left at that moment:

- `gen/mariox.py` ties Mario's place (`006D`, `0086`) to the camera. Its run on the first half of
  page 1 was stopped before it finished, so `liftcheck` has not seen a book made with it.
- The way without pits (`gen/nopit.sh`, `gen/ground.py`, `gen/groundrow.py`): the books made before
  this commit are not valid. `liftcheck` refused them at `$BFF9`, because the writer keeps the limit
  of a sum when only A changes. `pbig 49131 49176` in the settings is meant to avoid that. No
  finished book has been checked with it yet, and the sizes given above for that way are from
  before the fix.
