"""pairhit.py CFG: while an enemy is compared with the other places (DA56-DAB1), and in what happens when two touch (DAB4-DB1B), the number of the other place (X, 0001) stays exact. Joined, "place 0-4 has flag 0 or 1" lets places without an enemy through, and they get a number to pay."""
import sys
f=sys.argv[1];L=open(f).read().rstrip('\n').split('\n');n=sum(l.startswith('class ') for l in L)
L+=['class 1 1 0 %d %d %d %d'%(0xDA58,0xDAB1,0xDAB4,0xDB1B),'class 2049 1 0 %d %d'%(0xDA55,0xDA77),'variant %d %d'%(0xDAB4,n)]
open(f,'w').write('\n'.join(L)+'\n')
