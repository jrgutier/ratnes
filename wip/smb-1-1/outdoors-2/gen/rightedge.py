"""rightedge.py CFG: page 1 only. Keeps two cases apart that the camera run needs. (1) At the start of the level loader (92B0-92BA, AF6F-AF92) a column is about to start (071F = 0) or under way: together, the sum "rest" of the first is lost. (2) While the next enemy is compared with the right edge + 48 (C164-C1D8), whether 071D + 30 carries into the page: together, page 2 goes with x = 80 and the second goomba loads too early."""
import sys
f=sys.argv[1];s=open(f).read().rstrip('\n');lo=sum(1<<v for v in range(0xD0))
s+='\nclass 1823 1 0 %d %d\nclass 1823 1 0 %d %d\nclass 1821 0 2 %064x %064x %d %d\n'%(0x92B0,0x92BA,0xAF6F,0xAF92,lo,((1<<256)-1)&~lo,0xC164,0xC1D8)
open(f,'w').write(s)
