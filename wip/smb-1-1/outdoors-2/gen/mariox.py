"""mariox.py CFG FIRST LAST: Mario's place 006D/0086 tied to the picture, for a book in which the loader's column (0725 x 16 + 0726, decimal) goes from FIRST to LAST. The camera is at most C1 = 16 x LAST - 331 (facts/camera.md, the sum "cam" of coarse.py cam=1, with 073D as a set up to 22 hex) and B000-B033 puts him back when he leaves the picture, 16 px inside the right edge, so his x stays below C1 + 244: he never reads a column of the map that isn't loaded yet.
From outdoors-1/generator/coarse.py (piece c), here also for camera 0 (x = -1 to -4 is page FF). Run it after ground.py and groundrow.py."""
import sys
f=sys.argv[1];A,B=int(sys.argv[2]),int(sys.argv[3]);L=[l.rstrip('\n') for l in open(f)]
F=(1<<256)-1;h=lambda x:'%064x'%x;RG=lambda a,b:sum(1<<v for v in range(a,b+1));n=sum(l.startswith('class ') for l in L)
C0=max(0,16*A-384);C1=16*B-16+32-384+34+3;R0,R1=C0+255,C1+255;assert C0>>8==0 and C1<256 and R1>>8==1
def XF(a,b):
    Z={}
    for x in range(a,b+1): p=(x>>8)&255;Z[p]=Z.get(p,0)|1<<(x&255)
    return Z
def new(l):
    global n
    L.append(l);n+=1;return n-1
M1=R1-16;assert M1>>8==1;XT,XL=XF(C0-1,M1+1),XF(C0-4,M1+4)
cut=lambda c,z:[i for i,l in enumerate(L) if l.startswith('top %d '%c) and [L.__setitem__(i,'top %d %s'%(c,h(int(l.split()[2],16)&z)))]]
for c,z in ((0x71C,RG(C0&255,C1&255)),(0x71D,RG(0,R1&255)|(1<<255))): assert cut(c,z)
# only the loader's columns of this book: a routine that doesn't look at the column (AF93) is shared by all of them, and the camera's limit there is that of the last one
P,Q=A>>4,B>>4
for c,z in ((0x726,sum(1<<(k&15) for k in range(A,B+1))),(0x6A0,sum(1<<(k&31) for k in range(A,B+1))|(1<<32 if B&31==0 else 0)),(0x725,1<<P|1<<Q)): assert cut(c,z),c
L=[('widen %s 1 '%w[1])+h(int(w[3],16)&(RG(C0,C1) if w[1]=='1820' else RG(0,R1&255)|1<<255)) if (w:=l.split())[:1]==['widen'] and w[1] in('1820','1821') else l for l in L]
for Z in (XF(C0,M1),XT,XL): L.append('canon 109 134 '+' '.join('%d %s'%(p,h(z)) for p,z in sorted(Z.items())))
L+=['low %d 109 134'%p for p in (0xB15F,*range(0xDF81,0xDF8B))]
W=set(map(int,next(l for l in L if l.startswith('pcarry 33298 ')).split()[1:]))|{0x8057,0x9131,0xAF93,0xBF09,0xDF4B,0xF1F6,0xE3E9,0xE3F0,0xB855,0xB35A,0xBF0F}
L+=['carry 109 134','track 109 134 1853','keep 109 '+' '.join(map(str,sorted(W))),'top 109 '+h(sum(1<<p for p in XL))]
i=next(i for i,l in enumerate(L) if l.startswith('own '));L[i]='own '+' '.join(map(str,sorted(set(map(int,L[i].split()[1:]))|{109})))
q=new('class 109 1 0 %d %d'%(0xBF3C,0xBF46));L.append('only %d 2049 %s'%(q,h(1)));new('class 109 1 0 %d %d'%(0xDF76,0xDF7F))      # the page exact where x changes: carry and low byte belong together
q=new('class 0 0 2 %s %s %d %d'%(h(RG(0,127)),h(RG(128,255)),0xBF25,0xBF46));L.append('only %d 2049 %s'%(q,h(1)))      # left and right apart
new('class 2050 1 0 %d %d'%(0xDF6F,0xDF74));new('class 0 1 0 %d %d'%(0xDF76,0xDF7F));new('class 2050 1 0 %d %d'%(0xB013,0xB021))
q=new('class 2048 1 0 %d %d'%(0xBF46,0xBF46));L.append('only %d 2049 %s'%(q,h(1)));new('class 2048 1 0 %d %d'%(0xDF7F,0xDF7F))
X3=[RG(0,M1&255),RG((M1&255)+1,251),RG(252,255)]      # on page 1 the second group is less than 16 px from the right edge or beyond it for certain (F1F6 gives bit 20), on page 0 anywhere; the third group on page FF left of it
X3=' '.join([str(len(X3))]+[h(z) for z in X3])
for l in ('class 109 1 0 %d %d %d %d'%(0xF1F8,0xF22A,0xB005,0xB011),'class 134 0 %s %d %d %d %d'%(X3,0xF1F8,0xF22A,0xB005,0xB011)): L.append('only %d 4 %s'%(new(l),h(1)))
# the right edge 071B/071D: page 0 only with FF. B038 works it out from the left one; the clamp takes 16 off, with a borrow for 00-0F
L+=['canon 1819 1821 0 %s 1 %s'%(h(1<<255),h(RG(0,R1&255))),'carry 1819 1821','track 1819 1821','keep 1819 '+' '.join(map(str,sorted(W))),'keep 1821 '+' '.join(map(str,sorted(W)))]
hi=1<<255;L+=['only %d 2049 %s'%(new('class %d 0 2 %s %s %d %d'%(c,h(hi),h(F&~hi),a,b)),h(F)) for c,a,b in ((2048,0xB03E,0xB03E),(1821,0xB041,0xB044))]
ED='3 %s %s %s'%(h(hi),h(RG(0,15)),h(RG(16,254)))
for a,b in ((0xB013,0xB021),(0xF1F8,0xF20C)): new('class 1819 1 0 %d %d'%(a,b));new('class 1821 0 %s %d %d'%(ED,a,b))
v=[]
for l in ('class 109 1 0 %d %d'%(0xF1F6,0xF1F6),'class 134 0 %s %d %d'%(X3,0xF1F6,0xF1F6)): q=new(l);L.append('only %d 2049 %s'%(q,h(1)));v.append(q)
L+=['variant %d %d %d'%(0xF1F6,*v),'sharpif %d 1 4 %s'%(0xF1FE,h(1))]
# the map cell at his head (adders 00 07 0E): his column exact. At his feet and sides only the page and which third of it, so that columns after the last loaded one stay out
HY=1|1<<7|1<<14
for l,y in (('class 109 1 0 %d %d'%(0xE3F3,0xE3FD),F),('class 5 0 16 '+' '.join(h(RG(16*i,16*i+15)) for i in range(16))+' %d %d'%(0xE3FB,0xE408),HY),('class 5 0 3 %s %s %s %d %d'%(h(RG(0,15)),h(RG(16,127)),h(RG(128,255)),0xE3FB,0xE408),F&~HY)):
    q=new(l);L.append('only %d 2049 %s'%(q,h(1)))
    if y!=F: L.append('only %d 2050 %s'%(q,h(y)))
if any(l.startswith('alsofirst 0 14 ') for l in L):      # the wide start row: he stands where the level puts him (x = 28), with the pair to go with it
    for k in {l.split()[1] for l in L if l.startswith('alsofirst ')}: L+=['alsofirst %s 109 %s'%(k,h(1)),'alsofirst %s 134 %s'%(k,h(1<<0x28))]
open(f,'w').write('\n'.join(L)+'\n');print('camera %X-%X, right edge up to %X, his x at most %X, map columns up to %d'%(C0,C1,R1,M1+4,(M1+4+15)>>4))
