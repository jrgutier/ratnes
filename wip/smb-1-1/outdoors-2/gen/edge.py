"""edge.py CFG: loader page 2 and later (071A no longer always 00), run last. B038 computes the right edge (071D = 071C + FF, 071B = 071A + carry): its rows are split by 071A and by the carry (071D = FF: none), or the page 071B would be open. Also the top set of 0739 gets the values between the two INC at C25E/C261."""
import sys
f=sys.argv[1];L=open(f).readlines();F=(1<<256)-1;hi=1<<255
for i,l in enumerate(L):
    w=l.split()
    if w[:2]==['top','1849']:
        s=int(w[2],16);n=s
        for v in range(1,255):
            if s>>v-1&1 and s>>v+1&1: n|=1<<v
        L[i]='top 1849 %064x\n'%n
L+=['class 1818 1 0 %d %d\n'%(0xB03B,0xB046)]+['class %d 0 2 %064x %064x %d %d\n'%(c,hi,F&~hi,a,b) for c,a,b in ((2048,0xB03E,0xB03E),(1821,0xB041,0xB044))]
L.append('pbig %d %d\n'%(0xAFDD,0xAFDF))      # the writer looks at a sum with A only where told to: ADC at AFDD changes camA (the checker refused this step on page 2)
open(f,'w').writelines(L)
