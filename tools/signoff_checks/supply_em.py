#!/usr/bin/env python3
"""Supply-grid current against the electromigration limits of the technology LEF.

    supply_em.py VDD|VSS <dir with VDD.sp, VSS.sp>          (needs numpy and scipy)

The .sp files are the resistor network of supply_net.tcl. Current enters only at the six Metal2 landings the A40 pad
frame really has per net, not at every pin as in the default IR-drop run. Limits are DC at 125 C (mA/um, and mA per
via cut); the Metal1 rails are also rated at 85 C.
"""
import re,sys,pathlib,collections,numpy as np,scipy.sparse as sp,scipy.sparse.linalg as sl
net=sys.argv[1]; D=sys.argv[2]+'/'; U=2000
LIM={'Metal1':.67,'Metal2':.67,'Metal3':.67,'Metal4':.67,'Metal5':1.5}; VIA=.18
d=open(pathlib.Path(__file__).resolve().parents[2]/'final/def/trouper_top.def').read(); b=d[d.index('\nPINS '):d.index('END PINS')]
b=re.search(r'- %s \+ NET.*?;\n'%net,b,re.S)[0]
rect=[]
for m in re.finditer(r'LAYER (Metal\d) \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)\s*\+ (?:FIXED|PLACED) \( (-?\d+) (-?\d+) \)',b):
    l,*v=m.groups(); v=list(map(int,v)); rect.append((l,v[0]+v[4],v[1]+v[5],v[2]+v[4],v[3]+v[5]))
def width(l,x0,y0,x1,y1):   # um, of the strap carrying this segment
    ver=x0==x1; best=None
    for r in rect:
        if r[0]==l and r[1]<=min(x0,x1) and max(x0,x1)<=r[3] and r[2]<=min(y0,y1) and max(y0,y1)<=r[4]:
            w=(r[3]-r[1]) if ver else (r[4]-r[2]); best=max(best or 0,w)
    return best/U if best else None
ids={}; R=[]; I={}
gi=lambda n: ids.setdefault(n,len(ids))
for l in open(D+net+'.sp'):
    if l[0]=='R': _,a,c,r=l.split(); R.append((gi(a),gi(c),float(r[2:])))
    elif l[0]=='I': _,a,_,_,v=l.split(); I[gi(a)]=I.get(gi(a),0)+float(v)
nm=[None]*len(ids)
for k,v in ids.items(): nm[v]=k
xy=lambda n:(lambda p:(p[1],int(p[2]),int(p[3])))(n.split('_'))
VDD=[(1331.36,1340.86),(1343.76,1354.01),(1355.61,1365.86),(1369.14,1379.39),(1380.99,1391.24),(1394.14,1403.64)]
VSS=[(6.36,15.86),(18.76,29.01),(30.61,40.86),(44.14,54.39),(55.99,66.24),(69.14,78.64)]
land=[('Metal5',(a+c)/2,1098.18) for a,c in VDD] if net=='VDD' else [('Metal4',3.62,(a+c)/2) for a,c in VSS]
seg=[(i,j,r) for i,j,r in R]; n=len(ids)
# split the ring segment under each landing so current enters at its true position
src=[]
for L,x,y in land:
    X,Y=round(x*U),round(y*U); hit=None
    for k,(i,j,r) in enumerate(seg):
        a,c=nm[i],nm[j]
        if a.startswith('ITerm') or c.startswith('ITerm'): continue
        la,xa,ya=xy(a); lc,xc,yc=xy(c)
        if la!=L or lc!=L: continue
        if L=='Metal5' and abs(ya-Y)<=5000 and ya==yc and min(xa,xc)<=X<=max(xa,xc): f=(X-xa)/(xc-xa) if xc!=xa else 0; hit=(k,f,X,ya); break
        if L=='Metal4' and abs(xa-X)<=5000 and xa==xc and min(ya,yc)<=Y<=max(ya,yc): f=(Y-ya)/(yc-ya) if yc!=ya else 0; hit=(k,f,xa,Y); break
    assert hit,(L,x,y); k,f,X,Y=hit; i,j,r=seg[k]; m=n; n+=1; nm.append(f'Node_{L}_{X}_{Y}')
    seg[k]=(i,m,max(r*f,1e-6)); seg.append((m,j,max(r*(1-f),1e-6))); src.append(m)
rl=4.5/96*(3 if net=='VDD' else 2)+.09*1.0       # via stack plus the M2 finger
i=np.array([s[0] for s in seg]);j=np.array([s[1] for s in seg]);g=1/np.array([s[2] for s in seg])
G=sp.coo_matrix((np.r_[g,g,-g,-g],(np.r_[i,j,i,j],np.r_[i,j,j,i])),shape=(n,n)).tolil()
for s in src: G[s,s]+=1/rl
rhs=np.zeros(n)
for k,v in I.items(): rhs[k]-=abs(v) if net=='VDD' else -abs(v)
used=np.array(G.diagonal())>0
v=np.zeros(n); G=G.tocsc(); ix=np.where(used)[0]; v[ix]=sl.spsolve(G[ix][:,ix],rhs[ix])
tot=sum(abs(x) for x in I.values())*1e3
print(f'== {net}: total {tot:.1f} mA, worst IR drop {abs(v).max()*1e3:.1f} mV; landings carry',[round(abs(v[s])/rl*1e3,1) for s in src],'mA')
UN={}
cur=abs(v[i]-v[j])*g*1e3; res=[]; unk=0
for k in np.argsort(-cur)[:60000]:
    a,c=nm[i[k]],nm[j[k]]
    if a.startswith('ITerm') or c.startswith('ITerm'): continue
    la,xa,ya=xy(a); lc,xc,yc=xy(c)
    if la!=lc: 
        res.append((cur[k]/(VIA*round(4.5*g[k])) if g[k]*4.5>=1 else 0,'Via '+la+'-'+lc,cur[k],round(4.5*g[k]),xa/U,ya/U,xc/U,yc/U)); continue
    w=width(la,xa,ya,xc,yc)
    if w is None:
        unk+=1; UN[la]=max(UN.get(la,(0,)),(cur[k],xa/U,ya/U,xc/U,yc/U)); continue
    res.append((cur[k]/(LIM[la]*w),la,cur[k],w,xa/U,ya/U,xc/U,yc/U))
print("  unrated worst mA per layer:",UN)
res.sort(reverse=True); by=collections.defaultdict(list)
for r in res: by[r[1]].append(r)
for l in sorted(by): 
    r=by[l][0]; print(f'  {l}: worst {r[0]:.2f}x limit, {r[2]:.2f} mA in {r[3]} {"cuts" if "Via" in l else "um"} at ({r[4]:.1f},{r[5]:.1f})-({r[6]:.1f},{r[7]:.1f}); over limit: {sum(q[0]>1 for q in by[l])}')
print('  segments with no strap width found (followpin rails etc.):',unk)
m1=[(cur[k],)+xy(nm[i[k]])[1:]+xy(nm[j[k]])[1:] for k in range(len(cur)) if not nm[i[k]].startswith('ITerm') and not nm[j[k]].startswith('ITerm') and xy(nm[i[k]])[0]=='Metal1'==xy(nm[j[k]])[0]]
m1.sort(reverse=True)
for T,L in ((125,.67),(85,2.09)): print(f'  Metal1 0.6 um rails over the {T}C limit ({L*.6:.2f} mA): {sum(c[0]>L*.6 for c in m1)} of {len(m1)} segments in {len({c[2] for c in m1 if c[0]>L*.6})} rows')
rows=collections.Counter()
for c in m1[:12]: print('   ',round(c[0],2),[round(q/U,1) for q in c[1:]])
sink=sum(abs(v2) for n2,v2 in I.items() if nm[n2].startswith('ITerm')); print('  sinks',len(I))
