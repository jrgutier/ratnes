"""opened.py CFG: bytes that the start of play leaves open and no piece needs (joints notes, "note A"): their tables take all values the first step of control hands on."""
import sys
f=sys.argv[1];FU=(1<<256)-1;W={}
for c in (0x74C,0x74D,0x75D,0x764,0x777,*range(0x7A3,0x7A7),*range(0x7D7,0x7DD)): W[c]=FU
for c in range(0x7DD,0x7F5): W[c]=0xFFFF
W[0x779]=FU
o=[];n=0
for l in open(f):
    w=l.split()
    if w[:1]==['top'] and int(w[1]) in W: n+=1;l='top %s %064x\n'%(w[1],int(w[2],16)|W[int(w[1])])
    o.append(l)
open(f,'w').writelines(o);print(f,n,'tables opened of',len(W))
