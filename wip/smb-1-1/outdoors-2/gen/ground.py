"""ground.py CFG [endcol=N] [ce=B0] [first=N]: no pits on these pages: the ground rows B0 and C0 of both map halves hold 54 and nothing else, no block hit is recorded there, and the wide start row has Mario at most on the ground. first=N: the map columns from 23 + N on (page 1) are not loaded yet at the start and left out; mariox.py keeps him from reading them. endcol=N: the book also ends when 0726 reaches N. The checker has to see that nothing else is ever written there."""
import sys
f=sys.argv[1];o=dict(a.split('=') for a in sys.argv[2:]);G=set(range(0x5B0,0x5D0))|set(range(0x680,0x6A0));G-=(set(range(0x687+int(o["first"]),0x690))|set(range(0x697+int(o["first"]),0x6A0))) if "first" in o else set();t54=1<<0x54;ce=int(o.get('ce','AF'),16);out=[];n=0
nohit=~(1<<0xB0)
for l in open(f):
    w=l.split();k=(1 if w[:1]==['top'] else 2 if w[:1]==['alsofirst'] else 0)
    if k:
        c=int(w[k]);x=int(w[k+1],16);y=x
        if c in G and c&0xF0 in (0xB0,0x80): y=x&t54 or t54
        elif c in G: y=x&(t54|1<<0x23) or t54      # the second ground row can be hit (00CE = CE)
        elif c in (0x3E4,0x3E5): y=x&nohit
        elif c==0xCE and k==2: y=x&((2<<ce)-1)
        if y!=x: n+=1;l=' '.join(w[:k+1]+['%064x'%y]+w[k+2:])+'\n'
    if l.startswith('widen 206 '):      # his height is widened up to C4 (feet on the second ground row) and beyond as sets of their own, B1-B3 and C1-C4 last (he lands there in the same step), or everything up to CD comes in at once
        A=((1<<0xB1)-1)|sum(1<<v for v in range(0xB4,0xC1));C=(1<<0xC5)-1;z=[]
        for x in (int(x,16) for x in l.split()[3:]):
            for y in ((x&A,x&C&~A,x&~C) if x&A and x&~A else (x,)):
                if y and y not in z: z.append(y)
        l='widen 206 %d %s\n'%(len(z),' '.join('%064x'%x for x in z))
    out.append(l)
if 'endcol' in o: out.append('endat 32855 1 1830 %064x\n'%(1<<int(o['endcol'],16)))
open(f,'w').writelines(out);print(f,n,'sets narrower')
