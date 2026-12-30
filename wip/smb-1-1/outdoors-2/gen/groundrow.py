"""groundrow.py CFG ROM: from the move of Mario (BFEF) to the end of his collision routine, rows with his top in B0-BF stay apart from the others. Joined, "00CE = 00-B3 with speed 00-03" goes through the landing test as one case, comes out unlanded, and Mario can sink and later hit ground row B0 from below."""
import sys
f=sys.argv[1];L=[l.rstrip('\n') for l in open(f)];n=sum(l.startswith('class ') for l in L)
P=[(0xB0E9,0xB1BA),(0xB329,0xB4BF),(0xBF4D,0xC046),(0xDC64,0xDEFF),(0xE388,0xE43F)]
d=open(sys.argv[2],'rb').read()[16:16+32768]
E_=sorted({t for i in range(32765) if d[i]==0x20 for t in (d[i+1]|d[i+2]<<8,) if any(a<=t<=b for a,b in P)})
for i in range(32765):      # routines reached through a table behind JSR 8E04
    if d[i:i+3]==b'\x20\x04\x8e':
        for j in range(i+3,i+43,2):
            t=d[j]|d[j+1]<<8
            if t<0x8000: break
            if any(a<=t<=b for a,b in P): E_.append(t)
have={int(l.split()[1]) for l in L if l.startswith('variant ')}
E_=sorted(set(E_)|{e for e in have if any(a<=e<=b for a,b in P)})
rng=lambda a,b:sum(1<<v for v in range(a,b));S=[rng(0xB0,0xB5),rng(0xB5,0xBE),rng(0xBE,0xC0),rng(0xC0,0xC1),rng(0xC1,0xC5),rng(0xC5,0xD0)];S.append(((1<<256)-1)&~sum(S))      # B0-B4 and C0-C4 land, B5-BF and C5-CF are pushed out sideways
L.append('class 206 0 %d '%len(S)+' '.join('%064x'%x for x in S)+' '+' '.join('%d %d'%p for p in P))
L+=['variant %d %d'%(e,n) for e in E_]
if any(l.startswith('psum sink ') for l in L): L.append('pbig %d %d'%(0xDC64,0xDEFF));L.append('pbig %d %d'%(0xBFEB,0xC018))      # the sum is worked out again from the sets there: rising (009F = FB-FF) it is at most 0. And in the gravity step: the writer keeps the limit of a sum with A in it as it is when only A changes (ADC 00 at BFF9), which is wrong there [liftcheck refused it]
# rising inside the ground: at 00CE = BE, BF, C0 only with the speed of a jump or a stomp that has just begun (FB, FC), at C1-C4 never. So after the step he is at most at BD and his head (12 lower) isn't in ground row B0. One sum of two bytes, like `b5`: g(009F) + w(00CE) <= 0
if any(l.startswith('psum b5 ') for l in L):
    f0=sum(l.startswith('pfn ') for l in L);p0=sum(l.startswith('psum ') for l in L);cond=' '.join(next(l for l in L if l.startswith('psum b5 ')).split()[-2:])
    L.append('pfn '+' '.join(str(0 if v<0x80 else 1 if v in (0xFB,0xFC) else 2) for v in range(256)));L.append('pfn '+' '.join(str(-1 if v in (0xBE,0xBF,0xC0) else 0 if 0xC1<=v<=0xC4 else -2) for v in range(256)))
    L+=['psum b6 2 0 159 %d 206 %d 2 %d -1 %s'%(f0,f0+1,p0,cond),'pat %d 32768 65529'%p0]
    # small Mario standing (001D = 0) in play (000E = 8, 0A) isn't at BE or BF: he lands on multiples of 16, and a power-up caught in the air, which sets 001D = 0 too, freezes him (000E = 9) until he is big. Without it a row "standing at BE-BF, 009F = FB-FF" skips the move and meets the ground. (That he has no speed while standing is false: a second enemy touched just after a stomp, 0791 > 0, sets 009F = FC)
    f1=f0+2;p1=p0+1
    for g in (lambda v:int(v in (0xBE,0xBF)),lambda v:int(v==0),lambda v:int(v!=0),lambda v:-2 if v==8 else -1 if v==10 else -3): L.append('pfn '+' '.join(str(g(v)) for v in range(256)))
    L+=['psum b7 4 0 206 %d 29 %d 1876 %d 14 %d 2 %d -1 %s'%(f1,f1+1,f1+2,f1+3,p1,cond),'pat %d 32768 65529'%p1]
# his size (0754, 1 = small) from his power (0756), so that he is known to be big after a power-up: in play (000E = 8) small exactly if the power is 0. While he grows (000E = 9, turned over at 0747 = F8) and after a hit (0A, at F0) rows are apart by state and countdown
if any(l.startswith('psum b7 ') for l in L):
    f2=sum(l.startswith('pfn ') for l in L);p2=sum(l.startswith('psum ') for l in L)
    for g in (lambda v:int(v==0),lambda v:int(v!=0),lambda v:-1 if v==8 else -2): L.append('pfn '+' '.join(str(g(v)) for v in range(256)))
    L+=['psum q1 3 0 1876 %d 1878 %d 14 %d 2 %d -1 %s'%(f2,f2,f2+2,p2,cond),'pat %d 32768 65529'%p2,'psum q2 3 0 1876 %d 1878 %d 14 %d 2 %d -1 %s'%(f2+1,f2+1,f2+2,p2+1,cond),'pat %d 32768 65529'%(p2+1)]
    n=sum(l.startswith('class ') for l in L)
    for c,S in ((14,[1<<9,1<<10]),(0x747,[rng(0xF9,256),1<<0xF8,rng(0xF1,0xF8),1<<0xF0])):
        S.append(((1<<256)-1)&~sum(S));L.append('class %d 0 %d '%(c,len(S))+' '.join('%064x'%x for x in S))
    L.append('mainclass %d %d'%(n,n+1));L.append('variant %d %d'%(0xD948,next(i for i,l in enumerate([l for l in L if l.startswith('class ')]) if l.split()[:3]==['class','1876','0'])))
open(f,'w').write('\n'.join(L)+'\n');print(' '.join('%04X'%e for e in E_))
