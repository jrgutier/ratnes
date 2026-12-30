"""firstslot.py CFG: page 1 only. The first goomba can only be loaded into enemy place 0. In one frame the places are gone through with X = 0 to 5 and the camera stands still, so if place 0 didn't load it, no other place does. For that the loop (AF01-AF0E) and the enemy routine (C047-C264) keep apart on which side of the goomba's column the right edge is, and 0739 = 03 goes with place 0 being free."""
import sys
f=sys.argv[1];h=lambda v:'%064x'%sum(1<<x for x in v);L=[l.rstrip('\n') for l in open(f)]
for i,l in enumerate(L):
    if l.startswith('own ') and '15' not in l.split()[1:]: L[i]=l+' 15'
n=sum(l.startswith('class ') for l in L);W='44801 44814 49223 49624';V='44801 44814 49223 49701 49744 49764'
L+=['canon 1849 15 3 %s 5 %s'%(h([0]),h([0,1])),'carry 1849 15','track 1849 15','class 1821 0 3 %s %s %s %s'%(h(range(0x30)),h(range(0x30,0xD0)),h(range(0xD0,256)),W),'class 1819 1 0 '+W,'class 1849 1 0 '+V,'class 15 1 0 '+V]
L+=['variant %d %d'%(p,n+i) for p in (44801,49223) for i in range(4)]      # both are entries of routines
open(f,'w').write('\n'.join(L)+'\n')
