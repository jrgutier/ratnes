"""enemies.py CFG PAGE: loader page 2, 3 or 4 with cam=1; run fewer.py CFG LAST N before it (page 2: 07 2, pages 3 and 4: 0B 4). It does for the first four goombas what rightedge, firstslot, enemypage and pairhit do for the first one on page 1.
- a place is in use only if so many goombas have been loaded: place 1 from 0739 = 07 on, places 2 and 3 from 09 on, place 4 never
- the page 073A of the next entry: with n = 1, 1, 2, 3, 4 for 0739 = 03, 05, 07, 09, 0B both n + 073B - 073A and its negative stay at 0 between entries, so no entry is loaded a page early or late
- classes for the right edge (071B, 071D) at the columns of the entries"""
import sys
f=sys.argv[1];P=int(sys.argv[2]);h=lambda v:'%064x'%sum(1<<x for x in v);L=[l.rstrip('\n') for l in open(f)]
PT=[3,5,7] if P==2 else [3,5,7,9,11];S=2 if P==2 else 4;PG=[1,2,3] if P==2 else [1,2,3,5];A73={3:[1],5:[1,2],7:[2,3],9:[3],11:[5]}
k=next(l for l in L if l.startswith('keep 1849 '));L=[l for l in L if not l.startswith('top 1850 ')];own=[str(15+i) for i in range(S)]+['1850']
for i,l in enumerate(L):
    if l.startswith('own '): L[i]=l+''.join(' '+c for c in own if c not in l.split()[1:])
    w=l.split()
    if w[:1]==['top'] and 87<=int(w[1])<87+S: L[i]='top %s %064x'%(w[1],int(w[2],16)|sum(1<<v for v in (0x2B,0x2C,0xD4,0xD5)))      # x of a goomba after its first step
def cl(t,entries=()):
    n=sum(l.startswith('class ') for l in L);L.append('class '+t);L.extend('variant %d %d'%(e,n) for e in entries)
W='44801 44814 49223 49624';V='44801 44814 49223 49701 49744 49767'+(' %d %d'%(0xC71B,0xC787) if P>2 else '');E_=(44801,49223)
cl('1823 1 0 %d %d'%(0x92B0,0x92BA));cl('1823 1 0 %d %d'%(0xAF6F,0xAF92))
# the right edge is kept apart only while the next goomba of the list can still come in there: its page exact, its place only on the page of that goomba
def only(t,entries,conds):
    n=sum(l.startswith('class ') for l in L);cl(t,entries);L.extend('only %d %d %s'%(n,c,h(v)) for c,v in conds)
WAIT={3:[3,4],5:[5,6],7:[7,8]}
only('1819 1 0 '+W,E_,[(1849,sum((WAIT[v] for v in ((3,5) if P==2 else (3,5,7))),[]))])
for v,page,R in ((3,1,(0x30,0x50,0xD0)),(5,2,(0x50,0xD0)),(7,3,(0x30,0x50,0xD0))):
    if page<=P: b=[0,*R,256];only('1821 0 %d '%(len(b)-1)+' '.join(h(range(x,y)) for x,y in zip(b,b[1:]))+' '+W,E_,[(1849,WAIT[v]),(1819,[page])])
cl('1821 0 2 %s %s %d %d'%(h(range(0xD0)),h(range(0xD0,256)),0xC164,0xC1D8))      # whether 071D + 30 carries into the page
for c in [1849]+list(range(15,15+S)): cl('%d 1 0 '%c+V,E_)
for c in (1850,1851): cl('%d 1 0 49356 49523 49525 49611 49744 49767'%c+(' %d %d'%(0xC71B,0xC787) if P>2 else ''))
cl('1 1 0 %d %d %d %d'%(0xDA58,0xDAB1,0xDAB4,0xDB1B),(0xDAB4,));cl('2049 1 0 %d %d'%(0xDA55,0xDA77))
if P>2: cl('2049 1 0 %d %d'%(0xC750,0xC784))
L+=['top 1850 '+h(PG),'canon 1851 1850 0 %s 1 %s'%(h([1,2,3]),h(PG[1:])),'canon 1849 1850 '+' '.join('%d %s'%(p,h(A73[p])) for p in PT),'carry 1849 1850','track 1849 1850','carry 1851 1850','track 1851 1850','keep 1851 '+k.split(None,2)[2]]
FROM=[5,7,9,9]      # place i is in use from this value of 0739 on
for i in range(S): L+=['canon 1849 %d '%(15+i)+' '.join('%d %s'%(p,h([0,1] if p>=FROM[i] else [0])) for p in PT),'carry 1849 %d'%(15+i),'track 1849 %d'%(15+i)]
fn=sum(l.startswith('pfn ') for l in L);ps=sum(l.startswith('psum ') for l in L)
N=lambda v:{0:1,1:1,2:2,3:3}.get(max(0,(v-3)//2),4)
if P==2: N=lambda v:min(2,max(1,(v-3)//2))
for sg,nm in ((1,'pages'),(-1,'pagesU')):        # both ways: 073A - 073B is the same as N(0739) between two entries
    L+=['pfn '+' '.join(str(sg*N(v)) for v in range(256)),'pfn '+' '.join(str(sg*v if v<8 else 0) for v in range(256)),'pfn '+' '.join(str(-sg*v if v<8 else 0) for v in range(256))]
    L+=['psum %s 3 0 1849 %d 1851 %d 1850 %d 2 %d -1 -1'%(nm,fn,fn+1,fn+2,ps),'pat %d 32768 65529'%ps];fn+=3;ps+=1
L+=['pbig %d %d'%(0xC17E,0xC269)]
open(f,'w').write('\n'.join(L)+'\n')
