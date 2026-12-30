#!/bin/bash
# page.sh OUT.cfg PAGE LAST N PAY "HOLD ARGS": settings of one loader page (2 to 4) from the generator, as used for pages 2 (07 2 2) and 3 (0B 4 4). LAST, N: fewer.py; PAY: resid.py; HOLD: hold.py. ROM has to be set. See pages/README.md
set -e; O=$1; P=$2
bash gen.sh $O a2=3 page0=sum assume= meas=0 lean=1 settle=1 edge=1 rb=1 col=1 lap=1 gate=1 price=1 cam=1 lpage=$P
python3 notile.py $O 24,25; python3 opened.py $O; python3 fewer.py $O $3 $4; python3 enemies.py $O $P; python3 hold.py $O $6
sed -i "s/^start 36614 35435$/start 36614 35435 35437/" $O
echo "widew 34014 42" >> $O; python3 risefall.py $O; python3 resid.py $O $5; python3 edge.py $O
