"""page2.py CFG: page 2 with cam=1 (run fewer.py CFG 07 2 before it). The same as rightedge, firstslot, enemypage and pairhit do for page 1, for two goombas.
- the second goomba goes into place 0 or 1: 0739 = 05 goes with place 1 being free, 03 with both free
- the page 073A of the next enemy: with n = 0, 1, 2 for 0739 = 03, 05, 07 the sum n + 073B - 073A stays at 0 or less, so the third entry (page 3) isn't loaded early
- classes for the right edge (071B, 071D) at the columns of both goombas"""
import sys
f=sys.argv[1];h=lambda v:'%064x'%sum(1<<x for x in v);F=set(range(256))
L=[l.rstrip('\n') for l in open(f)]
k=next(l for l in L if l.startswith('keep 1849 '));L=[l for l in L if not l.startswith('top 1850 ')];own=('15','16','1850')
for i,l in enumerate(L):
    if l.startswith('own '): L[i]=l+''.join(' '+c for c in own if c not in l.split()[1:])
    if l.startswith('top 87 ') or l.startswith('top 88 '): w=l.split();L[i]='top %s %064x'%(w[1],int(w[2],16)|sum(1<<v for v in (0x2B,0x2C,0xD4,0xD5)))      # x of a goomba after its first step
N=lambda:sum(l.startswith('class ') for l in L)
def cl(t,entries=()):
    n=N();L.append('class '+t);L.extend('variant %d %d'%(e,n) for e in entries)
W='44801 44814 49223 49624';V='44801 44814 49223 49701 49744 49767';E_=(44801,49223)
cl('1823 1 0 %d %d'%(0x92B0,0x92BA));cl('1823 1 0 %d %d'%(0xAF6F,0xAF92))
S=[range(0x30),range(0x30,0x50),range(0x50,0xD0),range(0xD0,256)];cl('1821 0 4 '+' '.join(map(h,S))+' '+W,E_);cl('1819 1 0 '+W,E_)
for c in (1849,15,16): cl('%d 1 0 '%c+V,E_)
for c in (1850,1851): cl('%d 1 0 49356 49523 49525 49611 49744 49767'%c)
cl('1 1 0 %d %d %d %d'%(0xDA58,0xDAB1,0xDAB4,0xDB1B),(0xDAB4,));cl('2049 1 0 %d %d'%(0xDA55,0xDA77))
L+=['top 1850 '+h(range(1,5)),'canon 1851 1850 0 %s 1 %s'%(h((1,2,3)),h((2,3,4))),'carry 1851 1850','track 1851 1850','keep 1851 '+k.split(None,2)[2]]
L+=['canon 1849 15 3 %s 5 %s 7 %s'%(h([0]),h([0,1]),h([0,1])),'carry 1849 15','track 1849 15','canon 1849 16 3 %s 5 %s 7 %s'%(h([0]),h([0]),h([0,1])),'carry 1849 16','track 1849 16']
fn=sum(l.startswith('pfn ') for l in L);ps=sum(l.startswith('psum ') for l in L)
L+=['pfn '+' '.join(str(max(0,min(2,(v-3)//2))) for v in range(256)),'pfn '+' '.join(str(v if v<8 else 0) for v in range(256)),'pfn '+' '.join(str(-v if v<8 else 0) for v in range(256))]
L+=['psum pages 3 0 1849 %d 1851 %d 1850 %d 2 %d -1 -1'%(fn,fn+1,fn+2,ps),'pat %d 32768 65529'%ps,'pbig %d %d'%(0xC17E,0xC269)]
open(f,'w').write('\n'.join(L)+'\n')
