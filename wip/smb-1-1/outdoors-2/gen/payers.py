"""payers.py CFG N: only the first N enemy places can ever have a number to pay (fewer.py holds 012C+i at 00 for the others), so the limit on the length of list 1 (len300) drops by 14 for each of the 5-N others. With the full limit, 0300 = 3E at a block hit stays possible, and that hit writes over 0340."""
import sys
f=sys.argv[1];d=14*(5-int(sys.argv[2]));o=[];n=0
for l in open(f):
    w=l.split()
    if w[:2]==['famk','0']: l='famk 0 %s %d\n'%(w[2],int(w[3])-d);n+=1
    o.append(l)
open(f,'w').writelines(o);print(f,n,'limits lower by',d)
