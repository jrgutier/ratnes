"""seedfill.py GATE FROM.cfg TO.cfg OUT [CELL=SET ..] [split=CELL,CELL:V,V/V,V/..]: start rows for the next book. Takes the exit rows of GATE inside the given sets and names every byte that only FROM's table holds and TO's table doesn't. split: one row for each of the given joint values of those bytes (what the last book's own limits leave), because a row's sets alone don't say which go together"""
import sys,os,struct
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','tools'));from gatesel import load,hexset,sh
F=(1<<256)-1
top=lambda f:{int(w[1]):int(w[2],16) for w in map(str.split,open(f)) if w[:1]==['top']}
b,cnt,R=load(sys.argv[1]);A=top(sys.argv[2]);S=top(sys.argv[3]);W={int(w.split('=')[0],16):hexset(w.split('=')[1]) for w in sys.argv[5:] if not w.startswith('split=')}
SP=[w[6:] for w in sys.argv[5:] if w.startswith('split=')];SC=[int(c,16) for c in SP[0].split(':')[0].split(',')] if SP else [];SV=[[int(v,16) for v in t.split(',')] for t in SP[0].split(':')[1].split('/')] if SP else [[]]
places=32+(struct.unpack_from('<I',b,4)[0]-248)//4;H=48+places*4+72;out=[];added=0
for a,z,f in R:
    if any(f.get(c,F)&~m for c,m in W.items()): continue
    n=struct.unpack_from('<I',b,a+H)[0];rest=b[a+H+4+36*n:z];g=dict(f)
    for c in range(2048):
        if c not in g and A.get(c,F)!=F and S.get(c,F)&~A[c]: g[c]=A[c];added+=1
    for t in SV:
        if any(not g.get(c,F)>>v&1 for c,v in zip(SC,t)): continue
        q=dict(g);q.update((c,1<<v) for c,v in zip(SC,t))
        out.append(b[a:a+H]+struct.pack('<I',len(q))+b''.join(struct.pack('<I',c)+q[c].to_bytes(32,'little') for c in sorted(q))+rest)
open(sys.argv[4],'wb').write(b[:cnt]+struct.pack('<I',len(out))+b''.join(out));print(len(out),'of',len(R),'rows,',added,'bytes named');load(sys.argv[4])
