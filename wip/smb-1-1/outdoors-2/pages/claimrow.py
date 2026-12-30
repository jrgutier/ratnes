"""claimrow.py SEED.rltj BOOK.cfg OUT.cfg: BOOK.cfg with its start row replaced by one state (the lowest value of every byte) of the first row of SEED, so that claim1.py writes a claim that a book started from ways out can take"""
import sys,os
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','tools'));from gatesel import load,hexset,sh
F=(1<<256)-1
_,_,R=load(sys.argv[1]);f=R[0][2];low=lambda m:m&-m;o=[];seen=set();T={}
for l in open(sys.argv[2]):
    w=l.split(None,3)
    if w and w[0]=='top': T[int(w[1])]=int(w[2],16)
    if w and w[0]=='alsopair': continue
    if w and w[0]=='alsofirst':
        if w[1]=='0' and int(w[2]) not in f: o.append(l)
        continue
    o.append(l if l.endswith("\n") else l+"\n")
o+=['alsofirst 0 %d %064x\n'%(c,low(f[c]&T.get(c,F))) for c in sorted(f) if c<2048]
open(sys.argv[3],'w').writelines(o)
