"""Which SPI bit do the differing clocks of a window fall on? spi_bits.py <window> <first-last> ..."""
import sys
L=open(sys.argv[1]).read().split('\n'); k=int(L[1].split()[2])
rows=[l.split() for l in L[2+k:] if l.strip()]
wave=[]                                            # (clock, cs, sck, mosi), high half then low half
for i in range(len(rows)-1):
    for v in (rows[i][1],rows[i+1][0]): v=int(v,16); wave.append((i,v>>15&1,v>>14&1,v>>13&1))
tr=[];cur=None;p=wave[0]
for w in wave[1:]:
    if p[1] and not w[1]: cur=[w[0],[]]
    if cur and not w[1] and w[2] and not p[2]: cur[1].append((w[0],w[3]))
    if cur and w[1] and not p[1]: tr.append((cur[0],w[0],cur[1])); cur=None
    p=w
for a,b,bits in tr:
    v=[x for _,x in bits]; c=int(''.join(map(str,v[:8])),2) if len(v)>=8 else None
    hit=[]
    for r in sys.argv[2:]:
        f,l=map(int,r.split('-'))
        if a<=f<=b: hit+=[f'bit {15-j}' for j,(t,_) in enumerate(bits) if f<=t<=l]
    print(f"clocks {a}-{b}: {'read' if c and c>>7 else 'write'} 0x{(c or 0)&127:02x}, {len(v)} bits",'DIFFERS on data',hit if hit else '-')
