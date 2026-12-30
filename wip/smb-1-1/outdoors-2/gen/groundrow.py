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
rng=lambda a,b:sum(1<<v for v in range(a,b));S=[rng(0xB0,0xB5),rng(0xB5,0xC0),rng(0xC0,0xC5),rng(0xC5,0xD0)];S.append(((1<<256)-1)&~sum(S))      # B0-B4 and C0-C4 land, B5-BF and C5-CF are pushed out sideways
L.append('class 206 0 %d '%len(S)+' '.join('%064x'%x for x in S)+' '+' '.join('%d %d'%p for p in P))
L+=['variant %d %d'%(e,n) for e in E_]
if any(l.startswith('psum sink ') for l in L): L.append('pbig %d %d'%(0xDC64,0xDEFF))      # the sum is worked out again from the sets there: rising (009F = FB-FF) it is at most 0
open(f,'w').write('\n'.join(L)+'\n');print(' '.join('%04X'%e for e in E_))
