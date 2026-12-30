"""rowlack.py BOOK.rltj CONTRACT ROW,TARGET..: rows of a compact book by the number the checker prints (row= is the contract, node= the row), and what TARGET asks for that ROW lacks. Needs joints/tools. Proves nothing."""
import sys,struct
from callchk import *
from slimbook import opened
B=opened(sys.argv[1]);want,js=int(sys.argv[2]),[int(x) for x in sys.argv[3].split(',')]
at=B.end
for i in range(want): at+=8+struct.unpack_from('<I',B.b,at+4)[0]
n=struct.unpack_from('<I',B.b,at)[0];B.at=at+8;last=B.pacts[want][0];R=[]
for j in range(n): last=B.slim(last);call=B.v();cut=[B.v() for _ in range(B.v())];R.append(last)
for s in (974,975,976,977,978,979,980,981): print(s,[(cellname(c),f) for c,f in B.sums[s]] if s<len(B.sums) else '-')
r=R[js[0]]
print('g',r.g,'pairs',len(r.twos),r.caps)
for j in js[1:]:
    e=R[j];print(j,'g',e.g,e.caps,asks(B,e,r)[:12])
