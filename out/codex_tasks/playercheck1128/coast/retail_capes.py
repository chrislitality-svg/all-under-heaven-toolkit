"""Fit intact vanilla 2x2 shores, on their original layer-three seabed, onto two marked Kyushu headlands."""
from ridge_source import *
from build_alpha_lakes import make_tile_list
from PIL import Image
from collections import defaultdict,Counter
import argparse,io
from scipy import ndimage as nd
BAS=WORK.parent/'control/candidate5'
D=WORK/'retail_capes';D.mkdir(exist_ok=True)
REGIONS={'southwest':(1840,1856,399,408),'southeast':(1891,1901,399,407)}
FLAGS=(16,32,64,128)
def palette():
 (pn,original),(ph,hh),(pd,db)=map_files();names,_,rows=parse_tile_list(original);defs=parse_database(db)[2]
 x=rows['pos']&65535;y=rows['pos']>>16
 allowed=np.array([n.startswith(r'terrain\tiles\campaign\sea_coast\2x2_') for n in names])
 # Actual game placements in the calibrated stock eastern Mediterranean coastal sample.
 mask=allowed[rows['s']]&(rows['a']==7)&(x>=950)&(x<1238)&(y>=902)&(y<1114)
 inserts={};template={}
 for j in np.flatnonzero(mask):
  row=rows[j]; n=names[row['s']]; f=int(row['f']); k=n,f
  if k in inserts:continue
  if n not in template:
   pk,b=get(n+'\\blend.dds'); im=Image.open(io.BytesIO(b)).convert('RGB');w,h=im.size
   im=im.crop((w//4,h//4,3*w//4,3*h//4)).resize((8,8),Image.Resampling.LANCZOS)
   template[n]=np.flipud(np.array(im)[:,:,0]<=128)
  v=template[n];v=np.fliplr(v) if f&4 else v;v=np.rot90(v,-FLAGS.index(f&~4))
  inserts[k]=(v,row.copy(),int(j),int(x[j]),int(y[j]))
 return inserts
def inventory(raw,defs):
 names,end,r=parse_tile_list(raw);xy=np.array([((z.width,z.height) if (z:=defs.get(n.rsplit('\\',1)[0])) else (1,1)) for n in names])
 dims=xy[r['s']].copy();sw=(r['f']&(32|128))!=0;dims[sw]=dims[sw,::-1]
 return names,end,r,(r['pos']>>16).astype('i4'),(r['pos']&65535).astype('i4'),dims[:,0],dims[:,1]
def choose(t,h,s,defs,library):
 names,en,r,Y,X,W,H=t;out={};wets={}
 classes=np.array([n.split('\\')[3] for n in names])
 for k,box in REGIONS.items():
  yy,xx,depth,raw,lev=art.coast.terrain(box,h,s)
  y0,y1,x0,x1=art.coast.pixels(box);dy,dx=y0//4,x0//4
  eligible=(Y+H>dy)&(Y<y1//4)&(X+W>dx)&(X<x1//4)
  ids=np.flatnonzero(eligible); nh,nw=(y1-y0)//4,(x1-x0)//4
  blocked=np.zeros((nh,nw),bool);existing=np.zeros_like(blocked)
  for i in ids:
   fam=classes[r[i]['s']];a=int(r[i]['a']);y=int(Y[i]-dy);x=int(X[i]-dx);w=int(W[i]);hh=int(H[i])
   view=np.s_[max(0,y):min(nh,y+hh),max(0,x):min(nw,x+w)]
   if a not in (1,3,6) and fam not in ('sea_coast',):blocked[view]=True
   if a==7 and fam=='sea_coast':existing[view]=True
   if a in (1,3,6) and (not fam.startswith(('sea','sbank','grass','mud','sand')) or w!=hh):blocked[view]=True
  dry=depth>=0;boundary=dry^nd.binary_erosion(dry,border_value=1)
  # Each original shoreline piece covers one full map hex; try every original lattice offset.
  candidates=[]
  split={}
  for py in (0,1):
   for px in (0,1):
    plan=[];sum_err=0;covered=0
    for y in range(py,nh-1,2):
     for x in range(px,nw-1,2):
      pos=np.s_[4*y:4*y+8,4*x:4*x+8];a=dry[pos];area=int(a.sum())
      if not 4<=area<=60 or blocked[y:y+2,x:x+2].any() or existing[y:y+2,x:x+2].any():continue
      pick=[]
      for (name,f),(bits,rr,index,ox,oy) in library.items():
       err=int(np.sum(a!=bits))
       # Avoid steps at the connection between two native game pieces.
       edge_error=sum(int(np.count_nonzero(ar[0]!=ar[1])) for ar in ((a[0,:],bits[0,:]),(a[-1,:],bits[-1,:]),(a[:,0],bits[:,0]),(a[:,-1],bits[:,-1])))
       pick.append((err+.3*edge_error,err,name,f,index,ox,oy))
      score,err,name,f,index,ox,oy=min(pick)
      if score>24:continue
      covered+=int(np.count_nonzero(boundary[pos]));sum_err+=err
      plan.append((dx+x,dy+y,name,f,index,ox,oy,err,area))
    rank=covered-0.28*sum_err
    candidates.append((rank,covered,-sum_err,px,py,plan))
  best=max(candidates,key=lambda v:v[:3]);plan=best[-1]
  # Some coast-tracing tiles use a stagger (visible corners crossing fixed lattice cells).
  # Fill unoccupied gaps with exact native masks at half-cell phase, with no overlaps.
  seen={(x+i,y+j) for x,y,*_ in plan for i in (0,1) for j in (0,1)}
  extra=[]
  for y in range(nh-1):
   for x in range(nw-1):
    addr={(x+dx+i,y+dy+j)for i in (0,1)for j in (0,1)}
    if addr&seen or blocked[y:y+2,x:x+2].any() or existing[y:y+2,x:x+2].any():continue
    pos=np.s_[4*y:4*y+8,4*x:4*x+8];a=dry[pos];area=int(a.sum())
    if not 5<=area<=59:continue
    dd,kk=min((int(np.count_nonzero(bits!=a)),(n,f)) for (n,f),(bits,*_) in library.items())
    if dd>14:continue
    n,f=kk;_,oo,ii,ox,oy=library[kk]
    extra.append((dd,-min(area,64-area),x+dx,y+dy,n,f,ii,ox,oy,area))
  for err,pa,x,y,n,f,ix,ox,oy,area in sorted(extra):
   adr={(x+i,y+j)for i in (0,1)for j in (0,1)}
   if adr&seen:continue
   plan.append((x,y,n,f,ix,ox,oy,err,area));seen|=adr
  out[k]=plan
  print(k,'phase',best[3:5],'patches',len(plan),'max/mean error',max(z[-2] for z in plan),round(float(np.mean([z[-2] for z in plan])),2),flush=True)
 return out

def run(src,dest):
 rawb=src.read_bytes();p,lib,defs,h,s=art.coast.inputs(BAS);t=inventory(rawb,defs);names,end,r,Y,X,W,H=t
 opts=palette();plans=choose(t,h,s,defs,opts)
 chosen=sum(plans.values(),[]);newcells={(x+i,y+j) for x,y,*_ in chosen for i in (0,1) for j in (0,1)}
 assert len(newcells)==4*len(chosen)
 rows=[];delete=[];classes=np.array([n.split('\\')[3] for n in names]);lookup={n:i for i,n in enumerate(names)}
 addition=r'terrain\tiles\campaign\sea\1x1\aa'
 assert addition in lookup and all(c[2] in lookup for c in chosen)
 # Replace foreground and background only under exact stock shore footprints.
 # Split every larger rectangular donor so its unrelated neighbour cells retain exactly the original family.
 for tag,box in REGIONS.items():
  a,b,c,d=box;ids=np.flatnonzero(np.isin(r['a'],[1,3,6])&(Y+H>2*(880-d))&(Y<2*(880-c))&(X+W>2*a)&(X<2*b))
  for i in ids:
   y,x,w,hh=map(int,(Y[i],X[i],W[i],H[i]));cells={(y+j,x+k) for j in range(hh) for k in range(w) if (x+k,y+j) in newcells}
   if not cells:continue
   if w!=hh or (w&(w-1)):raise ValueError('Unsplit stock stamp',int(i))
   name=names[r[i]['s']]; old=r[i];fam=classes[old['s']]
   if not fam.startswith(('sea','sbank','grass','mud','sand')):raise ValueError(('protected ground',i,name))
   delete.append(int(i));pieces=[] if w==1 else art.tiles.split(name,old,cells,y,x,w,defs)
   for key,record,*_ in pieces:
    if key not in lookup:raise ValueError(('missing kept ground asset',key))
    rr=record.copy();rr['s']=lookup[key];rows.append(rr)
 s3=[n for n in lookup if n==addition][0]
 src_names,_,stock_recs=parse_tile_list(get(VAN+r'\terrain.tile_list')[1])
 matches=np.flatnonzero((stock_recs['a']==3)&(stock_recs['s']==src_names.index(s3)))
 native_beds={int(stock_recs['pos'][i]):int(i) for i in matches}
 ref=[]
 for x,y,name,f,ii,ox,oy,err,ar in chosen:
  slot=[]
  for sy in (0,1):
   for sx in (0,1):
    ident=native_beds[((oy+sy)<<16)|(ox+sx)]
    slot.append((stock_recs[ident].copy(),lookup[s3],3,x+sx,y+sy,1))
  slot.append((opts[name,f][1].copy(),lookup[name],7,x,y,2))
  for rr,idx,layer,rx,ry,sz in slot:
   rr['s']=idx;rr['pos']=(ry<<16)|rx;rr['a']=layer
   ground=h[4*ry-9:4*(ry+sz)+9,4*rx-9:4*(rx+sz)+9]
   rr['hmin']=np.float32(ground.min()/65535);rr['hmax']=np.float32(ground.max()/65535)
   rows.append(rr)
  ref.append({'target_halfcell':[x,y],'asset':name,'flag':f,'original_record':ii,'original_halfcell':[ox,oy],'wrong_samples_in_64':err})
 keep=np.ones(len(r),bool);keep[delete]=False
 final=np.concatenate([r[keep],np.asarray(rows,dtype=r.dtype)])
 write_json(D/'stock_placements.json',{'zones':REGIONS,'chosen':ref,'removed_fg_bg_records':len(delete),'source_seabeds':'four original 1x1 placements directly under each donor record'})
 print('stock records',len(chosen),'replaced foreground or seabed records',len(delete),'added',len(rows),flush=True)
 if dest.exists():raise FileExistsError(dest)
 dest.write_bytes(make_tile_list(rawb,end,len(names),[],final))
if __name__=='__main__':
 run(Path(sys.argv[1]),Path(sys.argv[2]))
