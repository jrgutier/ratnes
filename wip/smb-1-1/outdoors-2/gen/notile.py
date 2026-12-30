"""notile.py CFG T[,T..]: takes tiles (hex) out of the table and start rows of every map cell 0500-069F. The checker then has to see that nothing writes them."""
import sys
f=sys.argv[1];m=~sum(1<<int(t,16) for t in sys.argv[2].split(','));o=[];n=0
for l in open(f):
    w=l.split(None,4)
    if w and w[0]=='top' and (0x500<=int(w[1])<0x6A0 or int(w[1]) in (0x3E8,0x3E9)): x=int(w[2],16);n+=x&m!=x;l='top %s %064x\n'%(w[1],x&m)
    elif w and w[0]=='alsofirst' and (0x500<=int(w[2])<0x6A0 or int(w[2]) in (0x3E8,0x3E9)): l='alsofirst %s %s %064x\n'%(w[1],w[2],int(w[3],16)&m)
    o.append(l)
open(f,'w').writelines(o);print(f,n,'cells narrower')
