"""nofire.py CFG: no fire power on loader pages 1 to 3. Tile C1 (the power-up block of column 21) is only in map cell 0645, and three links hold: C1 there: 0756 = 00 and no power-up object (001B = 2E); 0756 = 01: no power-up object.
So 0756 never gets 02, and there are no fireballs. Run after notile.py CFG 24,25,57,58,60 (star, coins, 1-up: later columns). The checker has to see that nothing breaks it."""
import sys
f=sys.argv[1];CELL=0x645;L=[l.rstrip('\n') for l in open(f)];F=(1<<256)-1;h=lambda m:'%064x'%m;C1=1<<0xC1;T={}
for i,l in enumerate(L):
    w=l.split(None,4)
    if w[:1]==['top']:
        c=int(w[1]);m=int(w[2],16)
        if 0x500<=c<0x6A0 and c!=CELL or c in(0x3E8,0x3E9): m&=~C1
        if c==CELL: m|=C1
        if c==0x756: m=3
        T[c]=m;L[i]='top %d %s'%(c,h(m))
    elif w[:1]==['alsofirst']:
        c=int(w[2]);m=int(w[3],16)
        if 0x500<=c<0x6A0 and c!=CELL or c in(0x3E8,0x3E9): m&=~C1
        if c==0x756: m&=3
        if c==0x756 and w[1]!='0': m=1
        L[i]='alsofirst %s %d %s'%(w[1],c,h(m))
for c,z in ((0x24,1),(0x25,1)):
    if c not in T: L.append('top %d %s'%(c,h(z)))
bits=lambda m:[v for v in range(256) if m>>v&1];no=T[0x1B]&~(1<<0x2E)
def pair(p,q,g): L.extend(['canon %d %d '%(p,q)+' '.join('%d %s'%(v,h(g(v))) for v in bits(T[p])),'carry %d %d'%(p,q),'track %d %d'%(p,q)])
pair(CELL,0x756,lambda v:1 if v==0xC1 else 3);pair(CELL,0x1B,lambda v:no if v==0xC1 else T[0x1B]);pair(0x756,0x1B,lambda v:T[0x1B] if v==0 else no)
k=next(l for l in L if l.startswith('keep 1849 ') or l.startswith('keep 1760 ')).split(None,2)[2]
for p in (CELL,0x756): L.append('keep %d %s'%(p,k))
o=next(i for i,l in enumerate(L) if l.startswith('own '));W=L[o].split();L[o]+=''.join(' %d'%c for c in (CELL,0x756,0x1B,0x24,0x25) if str(c) not in W)
open(f,'w').write('\n'.join(L)+'\n')
