"""goomba.py CFG SLOTS: the first SLOTS enemy places only ever hold goombas on these pages. Facts:
- a state (001E+i) is 0-5, or that + 20 (defeated) and/or + 80 (kicked);
- never all three: place in use (000F+i = 01), type 00 or 01 (0016+i), not defeated. And never in use and kicked: that mark can only get onto a place whose enemy was erased earlier in the same frame. One sum per place says both: 3 in use + 1 type 00/01 + (1 plain, 2 kicked) is at most 4. Not simply "in use, so type 06": when a bumped block kills a goomba, E018 runs on into E01B with what DA11 left in A, and that can make the defeated goomba type 00 or 01;
- place 5 (power-up, flag) in use never has type 00 or 01;
- an enemy that E87D has just erased has state 00 for the rest of this frame.
Without them two enemies that touch could pay a score (DAB4 with a state from 6 on: a shell), at any height of Mario. Run after region.py. The writer finds a gap if one of them isn't kept. Start rows get a tie only if they already obey it: make page 1 with it first. Needs a writer that knows `pcutx`."""
import sys
f=sys.argv[1];S=int(sys.argv[2]);h=lambda v:'%064x'%sum(1<<x for x in v);L=[l.rstrip('\n') for l in open(f)]
T={int(l.split()[1]):int(l.split()[2],16) for l in L if l.startswith('top ')};F=(1<<256)-1
ST=sum(1<<v for b in (0,0x20,0x80,0xA0) for v in range(b,b+6));bits=lambda m:[v for v in range(256) if m>>v&1]
def tie(p,q):
    w=' '.join('%d %s'%(v,h([0]) if v<2 else '%064x'%T[q]) for v in bits(T[p]))
    L.extend(['canon %d %d %s'%(p,q,w),'carry %d %d'%(p,q),'track %d %d'%(p,q)]+['alsopair %d %d %d %s'%(n,p,q,w) for n in (0,1)])
for i in range(S):
    s=30+i;T[s]=T.get(s,F)&ST;L=[l for l in L if not l.startswith('top %d '%s)]+['top %d %064x'%(s,T[s])]
tie(27,20)
nf=sum(l.startswith('pfn ') for l in L);ns=sum(l.startswith('psum ') for l in L)
L+=['pfn 0'+' 3'*255,'pfn 1 1'+' 0'*254,'pfn'+' 1'*32+' 0'*96+' 2'*128]
for i in range(S): L+=['psum live%d 3 0 %d %d %d %d %d %d 2 %d -1 -1'%(i,15+i,nf,22+i,nf+1,30+i,nf+2,ns),'pat %d 32768 65535'%ns,'track %d %d %d'%(15+i,22+i,30+i)];ns+=1
k=next(l for l in L if l.startswith('keep 1849 ') or l.startswith('keep 1760 ')).split(None,2)[2]      # the ties go into the same calls as the older ones
L+=['keep 27 '+k,'pcarry '+k]
# a state is split where it is read (X or Y: the enemy at hand only) and the two halves stay apart up to the branch
X,Y,M=2049,2050,(1<<S)-1;LOW=h(v for v in range(256) if not v&0x20),h(v for v in range(256) if v&0x20);TWO=h([0,1,0x20,0x21]),'%064x'%(F&~int(h([0,1,0x20,0x21]),16))
def split(a,b,c): 
    for i in range(S): L.append('class %d 0 2 %s %s %d %d'%(30+i,*c,a,b))
split(0xDFC3,0xDFC5,LOW);L.append('pcutx %d %d 30 %d'%(0xDFC1,X,M))      # defeated: leaves DFC1 at once, or E0F9 would read past its table of six states
split(0xDAB7,0xDABB,LOW);L+=['pcutx %d %d 30 %d'%(0xDAB4,Y,M),'pcutx %d %d 30 %d'%(0xDAB7,X,M)]      # defeated: ends DAB4, or 20-25 would count as a shell (from 6 on)
split(0xD8C7,0xD8CD,TWO);L.append('pcutx %d %d 30 %d'%(0xD8C5,X,M))      # only a state from 2 on can be kicked (D8D9), and then the type isn't 00
n=sum(l.startswith('class ') for l in L);L.append('variant %d %d'%(0xE01B,n));L.append('class 2048 0 4 %s %s %s %s %d %d'%(h([0]),h([1]),h([6]),h(v for v in range(256) if v not in (0,1,6)),0xE01B,0xE02D));L.append('class 2048 1 0 %d %d %d %d'%(0xD797,0xD7A1,0xE00B,0xE011));L.append('pcutx %d %d 22 %d'%(0xE009,X,M))      # the type just read stays exact up to E02D, which makes a flying turtle (09 on) a walking one, type 00 or 01
# whether the enemy at hand has just been erased is kept apart from there on
n=sum(l.startswith('class ') for l in L)
for i in range(S): L.append('class %d 1 0 %d %d %d %d %d %d %d %d'%(15+i,0xE87D,0xEBA9,0xC8EE,0xC8FA,0xD853,0xD8CD,0xE01B,0xE02D))
for a in (0xE87D,0xE243,0xDFC1,0xDA33,0xD853,0xE01B): L.append('variant %d '%a+' '.join(str(n+i) for i in range(S)))
o=next(i for i,l in enumerate(L) if l.startswith('own '));W=L[o].split();own=[c for i in list(range(S))+[5] for c in (15+i,22+i)]+[30+i for i in range(S)]
L[o]+=''.join(' %d'%c for c in own if str(c) not in W)
open(f,'w').write('\n'.join(L)+'\n')
