"""limtest.py: the two limits of lim300.py (length, and what is in the list) against every order of records in one window of four frames, and step by step (a check of the tables, not part of the proof)"""
import collections,lim300 as l
G,GW=l.G,l.GW;T={r:l.tab(r,'P0') for r in range(4)};V={r:l.tabW(r,'P0') for r in range(4)}
S=lambda L,r,k,b,a,c,h:G[L]+T[r][5][k]+T[r][6][b]+14*a+7*c+7*h
W=lambda L,r,k,b:GW[L]+V[r][1][k]+V[r][2][b]
seen={(0,r,k,b,6,1,1) for r in (3,2) for k in range(0x19) for b in range(0x11)};q=collections.deque(seen);b1=[];b2=[]
while q:
    x=q.popleft();L,r,k,b,a,c,h=x
    if S(*x)>l.K: b1.append(x)
    if W(L,r,k,b)>l.KW: b2.append(x)
    n=[]
    if a:n.append((L+14,r,k,b,a-1,c,h))
    if c and L<0x31:n.append((L+7,r,k,b,a,0,h))
    if h:n.append((L+7,r,k,b,a,c,0))
    if k==0:n.append((L+6,r,0x18,b,a,c,h))
    if b==0:n+=[(L+24,r,k,0x10,a,c,h),(L+10,r,k,0x10,a,c,h)]
    if L==0:n.append((10,r,k,b,a,c,h))
    if r:n+=[(L,r-1,max(k-1,0),max(b-1,0),a,c,h),(L,r-1,k,b,a,c,h)]
    for y in n:
        if y[0]<256 and y not in seen: seen.add(y);q.append(y)
print('states',len(seen),'over the length limit',len(b1),'over the other',len(b2),b1[:3],b2[:3])
e=collections.Counter()
for r in range(4):
    k,b=T[r][5],T[r][6];kw,bw=V[r][1],V[r][2]
    for L in range(0,220):
        for w,n,g,gw in (('clock',6,k[0]-k[24],kw[0]-kw[24]),('hit',24,b[0]-b[16],bw[0]-bw[16]),('bump',10,b[0]-b[16],bw[0]-bw[16]),('score',14,14,0),('colour',7,7,0))+((('put-back',10,0,0),) if L==0 else ()):
            if G[L+n]-G[L]>g and GW[L]<=l.KW: e[w,'length',L%7]+=1
            if GW[L+n]-GW[L]>gw: e[w,'what',L%7]+=1
print('steps that raise a sum:',dict(e))
for N in (1,2,3,4,5): print('goombas',N,'greatest list at a hit while Mario moves:',max(L for L in range(1,256) if G[L]+T[3][5][24]+T[3][6][0]+7<=l.K-14*(5-N)),'| 3E possible:',G[62]+T[3][5][24]+T[3][6][0]+7<=l.K-14*(5-N))
