# mkx.sh NAME: first half of page 1 (loader 01/08 to 01/0C) with solid ground and Mario's place
bash nopit.sh $1.cfg 1 first=1 endcol=0C > /tmp/$1.log 2>&1; python3 mariox.py $1.cfg 24 28 && mv $1.cfg ../run/
