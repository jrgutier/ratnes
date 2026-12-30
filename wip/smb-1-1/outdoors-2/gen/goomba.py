"""goomba.py CFG SLOTS: the first SLOTS enemy places only ever hold goombas on these pages. Two facts: a place in use (000F+i = 01) never has type 00 or 01 (0016+i), as the type is written before the flag and cleared after it; and a state (001E+i) is 0-5 or that + 20. The first also goes for place 5 (power-up, flag): with type 00 there and any state it would take part too.
Without them two enemies that touch could pay a score (DAB4 with a state from 6 on: a shell), at any height of Mario. Run after region.py. The writer finds a gap if one of the two isn't kept."""
import sys
f=sys.argv[1];S=int(sys.argv[2]);h=lambda v:'%064x'%sum(1<<x for x in v);L=[l.rstrip('\n') for l in open(f)]
T={int(l.split()[1]):int(l.split()[2],16) for l in L if l.startswith('top ')};F=(1<<256)-1
ST=sum(1<<v for b in (0,0x20) for v in range(b,b+6));bits=lambda m:[v for v in range(256) if m>>v&1]
for i in list(range(S))+[5]:
    q,p,s=15+i,22+i,30+i
    if i<5: L=[l for l in L if not l.startswith('top %d '%s)]+['top %d %064x'%(s,T.get(s,F)&ST)]
    w=' '.join('%d %s'%(v,h([0]) if v<2 else '%064x'%T[q]) for v in bits(T[p]))
    L+=['canon %d %d %s'%(p,q,w),'carry %d %d'%(p,q),'track %d %d'%(p,q)]+['alsopair %d %d %d %s'%(n,p,q,w) for n in (0,1)]
k=next(l for l in L if l.startswith('keep 1849 ') or l.startswith('keep 1760 ')).split(None,2)[2]      # the links go into the same calls as the older ones
for i in list(range(S))+[5]: L.append('keep %d %s'%(22+i,k))
for a in (0xC882,0xDA5E): L.append('pcut %d '%a+' '.join(str(22+i) for i in list(range(S))+[5]))      # a tie narrows a byte only where the writer splits on it: here the place is known to be in use
# a defeated goomba (+ 20) leaves DFC1 at once: kept apart there, or E0F9 would read past its table of six states
for i in range(S): L.append('class %d 0 2 %s %s %d %d'%(30+i,h(range(0x20)),'%064x'%(F&~0xFFFFFFFF),0xDFC3,0xDFC5))
L.append('pcut %d '%0xDFC1+' '.join(str(30+i) for i in range(S)))
if S>1:      # the same where two of them touch: + 20 in either one ends DAB4 at DABB, or 20-25 would count as a shell (from 6 on)
    for i in range(S): L.append('class %d 0 2 %s %s %d %d'%(30+i,h(range(0x20)),'%064x'%(F&~0xFFFFFFFF),0xDAB7,0xDABB))
    L.append('pcut %d '%0xDAB4+' '.join(str(30+i) for i in range(S)))
o=next(i for i,l in enumerate(L) if l.startswith('own '));W=L[o].split();L[o]+=''.join(' %d'%c for i in list(range(S))+[5] for c in (15+i,22+i) if str(c) not in W)
open(f,'w').write('\n'.join(L)+'\n')
