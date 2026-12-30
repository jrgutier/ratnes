"""enemypage.py CFG: page 1 only. 073A, the page of the next enemy of the list, is 1 while its page mark 073B is not used and 2 after it. With it the second goomba (page 2, x = 80) can't be loaded early."""
import sys
f=sys.argv[1];L=[l.rstrip('\n') for l in open(f)];k=next(l for l in L if l.startswith('keep 1849 '));h=lambda *v:'%064x'%sum(1<<x for x in v)
L=[l for l in L if not l.startswith('top 1850 ')]
for i,l in enumerate(L):
    if l.startswith('own ') and '1850' not in l.split(): L[i]=l+' 1850'
    if l.startswith('top 87 '): L[i]='top 87 %064x'%(int(l.split()[2],16)|sum(1<<v for v in (0x2B,0x2C,0xD4,0xD5)))
L+=['top 1850 '+h(1,2),'canon 1851 1850 0 %s 1 %s'%(h(1),h(2)),'carry 1851 1850','track 1851 1850','keep 1851 '+k.split(None,2)[2],'class 1850 1 0 49356 49523 49525 49611','class 1851 1 0 49356 49523 49525 49611']
open(f,'w').write('\n'.join(L)+'\n')
