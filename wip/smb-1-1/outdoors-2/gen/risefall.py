"""risefall.py CFG: the clock's routine (B74F) keeps rows with a rising Mario (009F = 80-FF) apart from the others. It can write 009F itself (time over: D931), so its contract gives 009F back as a set.
With one version for all callers a Mario below the ground line (00CE = D0-FF, always falling: DC41 skips every touch there) came back as rising, rose to CE and hit ground row C0 from below with any list length: 0340 was spoilt."""
import sys
f=sys.argv[1];L=[l.rstrip('\n') for l in open(f)];n=sum(l.startswith('class ') for l in L);NEG=sum(1<<v for v in range(128,256))
L+=['class 159 0 2 %064x %064x %d %d'%(NEG,((1<<256)-1)^NEG,0xB74F,0xB7A3),'variant %d %d'%(0xB74F,n)]
open(f,'w').write('\n'.join(L)+'\n')
