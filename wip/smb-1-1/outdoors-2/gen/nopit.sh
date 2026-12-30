#!/bin/bash
# nopit.sh OUT.cfg PAGE [options of ground.py]: settings of loader page 1 to 4 with solid ground: he sinks at most to 00CE = C4 (coarse.py sink=1, ground.py, groundrow.py), so no block of the ground is hit from below. No region.py, no goomba.py. Needs a writer built with -DNPS=32. ROM has to be set
set -e; O=$1; P=$2; C="a2=3 page0=sum assume= meas=0 lean=1 settle=1 edge=1 rb=1 col=1 lap=1 gate=1 price=1 cam=1 lpage=$P sink=1"
bash gen.sh $O $C; python3 notile.py $O 24,25; python3 opened.py $O
if [ $P = 1 ]; then python3 fewer.py $O 05 1; python3 enemypage.py $O; python3 hold.py $O; python3 rightedge.py $O; python3 firstslot.py $O; python3 pairhit.py $O; python3 payers.py $O 1; N=1
elif [ $P = 2 ]; then python3 fewer.py $O 07 2; python3 enemies.py $O 2; python3 hold.py $O; N=2
else python3 fewer.py $O 0B 4; python3 enemies.py $O $P; python3 hold.py $O; N=4; fi
sed -i "s/^start 36614 35435$/start 36614 35435 35437/" $O
[ $P = 1 ] || echo "widew 34014 42" >> $O
python3 risefall.py $O; python3 resid.py $O $N; [ $P = 1 ] || python3 edge.py $O
if [ $P -le 2 ]; then python3 notile.py $O 24,25,57,58,60; else python3 notile.py $O 57,58,60; fi
python3 nofire.py $O; python3 ground.py $O $3 $4; python3 groundrow.py $O $ROM
