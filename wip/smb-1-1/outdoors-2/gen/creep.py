"""creep.py CFG: bytes that only creep upwards value by value when a book starts from one exact state (timers, places and speeds of enemies, sprite bytes): at the idle loop they jump to their whole table at once. Faster, and never a wrong book."""
import sys
f=sys.argv[1];FU=(1<<256)-1;L=[l.rstrip('\n') for l in open(f)];T={int(l.split()[1]):int(l.split()[2],16) for l in L if l.startswith('top ')};W={int(l.split()[1]) for l in L if l.startswith('widen ')}
C=[*range(0x302,0x340),*range(0x341,0x398),*range(0x399,0x3A1),*range(0x3A2,0x3AD),0x6D4,*range(0x2A,0x33),*range(0x6D0,0x6D4),0x6D,0x86,0x6CE,0x3F0,0x700,0x75,0x74,0x781,0x782,0x785,0x789,*range(0xA0,0xB6),*range(0x6E,0x74),*range(0x87,0x93),*range(0x12C,0x132),*range(0x434,0x440)]
C=[c for c in C if c not in W]
L+=['widen %d 1 %064x'%(c,T.get(c,FU)) for c in C];open(f,'w').write('\n'.join(L)+'\n');print(len(C),'bytes')
