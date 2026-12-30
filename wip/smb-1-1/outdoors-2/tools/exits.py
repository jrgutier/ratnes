"""exits.py GATE PAGE CELL ..: how often each set of these bytes occurs in the ways out of a gate file that lead to loader page PAGE (hex)"""
import sys,os,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)));from gatesel import load,sh
F=(1<<256)-1
b,c,R=load(sys.argv[1]);w=[r for r in R if r[2].get(0x725,F)==1<<int(sys.argv[2],16)]
print(len(R),len(w),'at next page')
for cell in sys.argv[3:]:
    k=collections.Counter(sh(r[2].get(int(cell,16),F)) for r in w);print(cell,[(a[:90],n) for a,n in k.most_common(6)])
