"""fits.py GATE FROM.cfg TO.cfg [CELL=SET ..]: exit rows of GATE (book of FROM.cfg; a byte a row doesn't name is held by FROM's table) against the tables of TO.cfg"""
import sys,os
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','tools'));from gatesel import load,hexset,sh
F=(1<<256)-1
top=lambda f:{int(w[1]):int(w[2],16) for w in map(str.split,open(f)) if w[:1]==['top']}
_,_,R=load(sys.argv[1]);W={int(w.split('=')[0],16):hexset(w.split('=')[1]) for w in sys.argv[4:]};A=top(sys.argv[2]);S=top(sys.argv[3])
R=[r for r in R if all(r[2].get(c,F)&~m==0 for c,m in W.items())];T={}
for r in R:
    for c in range(2048):
        z=r[2].get(c,F)&A.get(c,F)&~S.get(c,F)
        if z: t=T.setdefault(c,[0,0]);t[0]+=1;t[1]|=z
print(len(R),'rows',len(T),'bytes with too much')
i=0;L=sorted(T)
while i<len(L):
    j=i
    while j+1<len(L) and L[j+1]==L[j]+1 and T[L[j+1]]==T[L[i]] and S[L[j+1]]==S[L[i]]: j+=1
    c=L[i];print('%04X-%04X x%d too much %s of %s'%(c,L[j],T[c][0],sh(T[c][1])[:60],sh(S[c])[:60]));i=j+1
