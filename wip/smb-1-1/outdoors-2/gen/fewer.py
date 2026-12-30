"""fewer.py CFG LAST N: the enemy list pointer 0739 is at most LAST (hex) and only the first N enemy places are ever in use, nor do the others ever have a number to pay (0110, 012C). A narrower table only: the checker has to see that nothing breaks it."""
import sys
f=sys.argv[1];last=int(sys.argv[2],16);n=int(sys.argv[3]);keep=sum(1<<v for v in (0,3,5,7,9,11,13,15,17,19,21,23,25,27,29) if v<=last);shut={b+i for b in (0xF,0x110,0x12C) for i in range(n,5)};miss=set(shut);o=[];had=False
for l in open(f):
    l=l if l.endswith('\n') else l+'\n';w=l.split()
    if w[:1]==['top'] and int(w[1])==0x739: l='top 1849 %064x\n'%(int(w[2],16)&((2<<last)-1));had=True
    elif w[:1]==['top'] and int(w[1]) in shut: miss.discard(int(w[1]));l='top %s %064x\n'%(w[1],1)
    elif w[:1]==['alsofirst'] and int(w[2])==0x739: l='alsofirst %s 1849 %064x\n'%(w[1],int(w[3],16)&keep)
    elif w[:1]==['alsofirst'] and int(w[2]) in shut: l='alsofirst %s %s %064x\n'%(w[1],w[2],1)
    elif w[:1]==['own'] : l=l.rstrip('\n')+''.join(' %d'%c for c in sorted(shut|{0x739}) if str(c) not in w)+'\n'
    o.append(l)
if not had: o.append('top 1849 %064x\n'%keep)
o+=['top %d %064x\n'%(c,1) for c in sorted(miss)]
open(f,'w').writelines(o)
