"""region.py CFG: Mario rising below the ground line (00B5 = 01, 00CE = CE-FF, 009F = 80-FF) can only come from a stomp below the picture (00B5 = 02), at most 5 pixels a step. Rows there are kept apart by 00CE in steps of 5,
and the award of slot i (0110+i) is tied to its timer (012C+i): no award, or a timer of at most 2A .. 2F. So from 00CE = E6 on no score is paid any more, and the list has been drawn once before the head can reach row C0 at 00CE = CE."""
import sys
f=sys.argv[1];L=[l.rstrip('\n') for l in open(f)];F=(1<<256)-1;h=lambda m:'%064x'%m;R=lambda a,b:sum(1<<v for v in range(a,b+1));T={}
for l in L:
    w=l.split()
    if w[:1]==['top']: T[int(w[1])]=int(w[2],16)
nc=sum(l.startswith('class ') for l in L);NO=F&~(1<<3|1<<0xB);NEG=R(128,255)
def cls(c,sets,only):
    global nc
    k=nc;nc+=1;L.append('class %d 0 %d %s'%(c,len(sets),' '.join(map(h,sets))))
    for q,s in only: L.append('only %d %d %s'%(k,q,h(s)))
    return k
E=[(14,NO)];LOW=R(0xCE,0xFF)
K1=cls(181,[2,F&~2],E);K2=cls(206,[LOW,F&~LOW],E+[(181,2)]);K3=cls(159,[NEG,F&~NEG],E+[(181,2),(206,LOW)])
K4=cls(206,[R(0xFB,0xFF),R(0xF6,0xFA),R(0xF1,0xF5),R(0xEC,0xF0),R(0xE7,0xEB),R(0xE2,0xE6),R(0xDD,0xE1),R(0xD8,0xDC),R(0xD3,0xD7),R(0xD0,0xD2),R(0xCE,0xCF),R(0,0xCD)],E+[(181,2),(206,LOW),(159,NEG)])
L.append('mainclass %d %d'%(K3,K4))
for p in (0x8212,0xAEDC,0xAEEA):
    for k in (K1,K2,K3,K4): L.append('conclass %d %d'%(p,k))
MOVE=[0xB04A,0xB069,0xB0E6,0xB0E9,0xB1E5,0xB213,0xB233,0xB245,0xB269,0xB273,0xB27D,0xB329,0xB36D,0xB376,0xB3AC,0xBF4D,0xBFAD,0xBFD7]
PAY=[0x810E,0x8212,0xAEDC,0xAEEA,0xAF01,0x84C3,0xC047,0xC8E0,0xC998,0xD853,0xDA11,0xD67A,0xB624]
for p in MOVE+PAY: L.append('variant %d %d %d %d %d'%(p,K1,K2,K3,K4))
k=next(l for l in L if l.startswith('keep 1849 ') or l.startswith('keep 1760 ')).split(None,2)[2];own=[]
for i in range(6):
    p,q=0x110+i,0x12C+i;m=T.get(p,F)
    if m==1: continue
    own+=[p,q]
    for b in range(0x2A,0x30): L.append('canon %d %d '%(p,q)+' '.join('%d %s'%(v,h(T[q] if v==0 else T[q]&R(0,b))) for v in range(256) if m>>v&1))
    L+=['carry %d %d'%(p,q),'track %d %d'%(p,q),'keep %d %s'%(p,k)]
o=next(i for i,l in enumerate(L) if l.startswith('own '));W=L[o].split();L[o]+=''.join(' %d'%c for c in own+[181,206,159] if str(c) not in W)
open(f,'w').write('\n'.join(L)+'\n');print('classes',K1,K2,K3,K4)
