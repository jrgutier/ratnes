"""hold.py CFG [CELL=SET ..]: the wide start row (Mario anywhere) keeps camera, loader debt, enemy list and enemy places at their values of the first step of control. SET hex, e.g. 71C=0"""
import sys
f=sys.argv[1];D={0x71A:{0},0x71B:{0},0x71C:{0},0x71D:{255},0x73D:{0},0x3A1:{0},0x739:{3},0x73A:{1},0x73B:{0},0x57:set(range(0x29))|set(range(0xD8,0x100)),0x6FF:{0,1,2,3,0xFD,0xFE,0xFF},0x340:{0},0x300:{0}}
for i in range(5): D[0xF+i]=D[0x110+i]=D[0x12C+i]={0}
for a in sys.argv[2:]:
    c,s=a.split('=');D[int(c,16)]={v for p in s.split(',') for v in range(int(p.split('-')[0],16),int(p.split('-')[-1],16)+1)}
L=[l.rstrip('\n') for l in open(f)];o=[]
for l in L:
    w=l.split()
    if w[:2]==['alsofirst','1'] and int(w[2]) in D: continue
    if w[:2]==['alsopair','1'] and (int(w[2]) in D or int(w[3]) in D): continue
    o.append(l)
o+=['alsofirst 1 %d %064x'%(c,sum(1<<v for v in s)) for c,s in sorted(D.items())];open(f,'w').write('\n'.join(o)+'\n')
