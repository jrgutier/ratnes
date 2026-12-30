#!/bin/bash
# from.sh NAME SEED: the writer on $OUT/NAME.cfg, started from the ways out in SEED (made by seedfill.py) instead of the start rows of the settings.
# BWNEWREL=1 when the piece in front has other laps (the first step of control in front of page 1). BW = writer/bw96i.cpp, -DNPS=8, or -DNPS=16 with sink=1.
mkdir -p "$OUT/d_$1"; cd "$OUT/d_$1" || exit 2; ulimit -v 6500000
BWSEED=$2 BWSTARTROWS=1 BWCAPTRUST=1 BWPACK=1 BWLONG=1 BWEXITOWN=1 BWPAIRS=ok BWSTEPS=60000000 BWEVERY=20 "$BW" "$OUT/$1.cfg" "$ROM" "$OUT/$1.rltj" > "$OUT/$1.out" 2>&1; echo "exit $?" >> "$OUT/$1.out"
