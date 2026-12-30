#!/bin/bash
# page.sh NAME: make, close and check one page book. NAME = q1 q2 q3 q4b q5 (settings below).
# Needs: ROM (game image), BW (writer/bw96i.cpp built with -DNPS=8), LIFTCHECK (binary), OUT (scratch folder, outside the repository).
# Only the last step, liftcheck, decides anything: exit 0 on the game, exit 1 on both games of tools/falsify.py.
set -e; H=$(cd "$(dirname "$0")/.." && pwd); export ROM RATNES=${RATNES:-$(cd "$H/../../.." && pwd)}; N=$1; mkdir -p "$OUT/$N"
case $N in q[1235]) W="lpage=${N#q}";; q4b) W="lpage=4 from=2/7";; *) echo "unknown page $N"; exit 2;; esac
(cd "$H/gen"; bash gen.sh "$OUT/$N.cfg" a2=3 page0=sum assume= meas=0 lean=1 settle=1 edge=1 rb=1 col=1 lap=1 $W) > "$OUT/$N.gen"
(cd "$OUT/$N"; ulimit -v 6500000; BWPACK=1 BWLONG=1 BWEXITOWN=1 BWPAIRS=ok BWSTEPS=60000000 BWEVERY=20 "$BW" "$OUT/$N.cfg" "$ROM" "$OUT/$N.rltj") > "$OUT/$N.out" 2>&1
python3 "$H/tools/claim1.py" "$OUT/$N.cfg" "$OUT/$N.rlft"
for i in true a b; do f="$ROM"; [ $i = true ] || f="$OUT/false-$i.nes"; r=0; "$LIFTCHECK" "$f" "$OUT/$N.rlft" --joint "$OUT/$N.rltj" --threads 2 || r=$?; echo "$N $i exit $r"; done
