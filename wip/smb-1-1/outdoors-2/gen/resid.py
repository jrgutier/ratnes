"""resid.py CFG N: replaces the limit on the length of list 1 (len300) by the sharper one of lim300.py (RES=1), N = number of enemy places that can pay (as payers.py). Every record but the put-back (10), the hit (24) and
the clock (6) is a multiple of 7 long, so 0300 mod 7 tells what is in the list. Used for one thing: 0300 = 3E or 39 at a hit of ground row C0 (which would spoil 0340) can't be with one or two paying enemies while Mario moves (0747 = 00)."""
import sys,os
sys.argv,a=sys.argv[:1],sys.argv
import l300
f=a[1];d=14*(5-int(a[2]));N=[l for l in l300.lines(0,f=0,slot=True,move=True)[0] if l.startswith('fam') and l.split()[1]=='0']
if os.environ.get('CHECK'):      # with RES=0 the lines have to be those of the file (before payers.py changed the famk lines)
    k=lambda L:sorted(l for l in L if not l.startswith('famk')); O=[l.rstrip('\n') for l in open(f) if l.startswith('fam') and l.split()[1]=='0'];print('same tables and rules:',k(O)==k(N),len(O),len(N));sys.exit()
if l300.RES: W=l300.what300(2)
else: W=[]
o=[];put=False
for l in open(f):
    if l.startswith('fam') and l.split()[1]=='0':
        if not put:
            put=True
            for x in N:
                w=x.split()
                if w[0]=='famk': x='famk 0 %s %d'%(w[2],int(w[3])-d)
                o.append(x+'\n')
        continue
    o.append(l)
o+=[x+'\n' for x in W];open(f,'w').writelines(o);print(f,'limits',sum(x.startswith('famk') for x in N))
