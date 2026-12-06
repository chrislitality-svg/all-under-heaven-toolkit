"""Transplant the actual underwater and foreshore profiles belonging to each chosen vanilla shore model."""
from retail_capes import *
from merge_heights import merge
from scipy import ndimage as nd
from pathlib import Path
import struct
B6=WORK.parent/'control/candidate6'
Z=WORK/'cape_native';Z.mkdir(exist_ok=True)
LOCAL=(1838,1903,396,410)
def create():
 p,lib,defs,h,s=art.coast.inputs(B6);t=art.coast.tile_inventory(p,defs)
 v4=ROOT/'out/build/east_geo_r6/w23/content/p11_101V4';art.BASE=v4;art.SETS['V4']=v4;art.ROIS=engine.ROIS=REGIONS;m=art.Map('V4')
 isl,gf,_=art.placement_masks(m,p,h,t,Z)
 native_src=get(VAN+r'\lf_height_map.dds')[1];vh=np.frombuffer(native_src,'<u2',offset=128).reshape(struct.unpack_from('<II',native_src,12))
 ask=json.loads((D/'stock_placements.json').read_text())['chosen']
 new=np.array(h);log={}
 for name,box in REGIONS.items():
  yy,xx,dep,raw,level=art.coast.terrain(box,h,s);sl=art.coast.crop(box);mask=np.zeros(dep.shape,bool)
  actual=raw.astype('f4').copy()
  for k in ask:
   x,y=k['target_halfcell'];ox,oy=k['original_halfcell'];j=4*y-yy[0];i=4*x-xx[0]
   if j<0 or i<0 or j+8>mask.shape[0] or i+8>mask.shape[1]:continue
   src=vh[4*oy:4*oy+8,4*ox:4*ox+8].astype('f4');nativewet=src<3522
   # The record comes from exactly this source patch, in exactly this orientation.
   # Keep original samples on both sides of its actual physical waterline.
   actual[j:j+8,i:i+8]=src;mask[j:j+8,i:i+8]=True
  dist,ijk=nd.distance_transform_edt(~mask,return_indices=True)
  near=actual[tuple(ijk)]
  # Offset the surrounding existing slope to join the exact native band.
  # Source/source boundaries remain unaltered in both records.
  delta=actual-raw
  extend=delta[tuple(ijk)]
  w=art.polish.smoothstep(np.clip((14-dist)/14,0,1))
  w*=art.polish.smoothstep(nd.distance_transform_edt(np.pad(~gf[sl],1))[1:-1,1:-1]/4)
  w*=art.polish.smoothstep(nd.distance_transform_edt(np.pad(np.ones_like(mask),1))[1:-1,1:-1]/4)
  goal=raw.astype('f4')+w*extend
  wet=(dep<0)
  # Keep every originally marine area navigable and retain protected dry approaches.
  goal=np.where(wet,np.minimum(goal,raw),goal)
  out=np.clip(np.rint(goal),0,65535).astype('<u2')
  untouched=out.copy()
  native=art.polish.full_water_level(s)
  held=art.protect_landwet(yy,xx,raw,out,native[sl],m)
  assert np.array_equal(out[gf[sl]],raw[gf[sl]])
  assert not (wet&(out>level)).any()
  log[name]={'coast_models':int(mask.sum()/64),'changed':int((out!=raw).sum()),'wet_source64_below_3522':int(((out<3522)&mask).sum()),
   'prior_below_3522':int(((raw<3522)&mask).sum()),'protected_walkable':int(held),'shape_flips_at_analytical_6732':int(np.sum((out>=level)!=(raw>=level))),
   'preserved_complete_donor_samples':int(np.sum((out==actual)&mask)),'inside_patches':int(mask.sum()),'kept_dry_centers':int(np.sum(out!=untouched))}
  print(name,log[name],flush=True)
  new[sl]=out
 # Dryness and visual cliff checks are separate from sea travel. Keep all outgoing routes.
 cover=(1836,395,1904,412);prev,_=art.frag.audit(m.s,cover,wet=art.wet_mask(m,h,s));cur,_=art.frag.audit(m.s,cover,wet=art.wet_mask(m,new,s))
 diff=art.frag.regression(cur['flags'],prev['flags'])
 log['fragment']={'new':diff['new'],'worse':diff['worse']};print('FRAG',len(diff['new']),len(diff['worse']),flush=True)
 if diff['new'] or diff['worse']:print(diff);raise ValueError('fragment')
 sl=art.coast.crop(LOCAL);np.save(Z/'height_delta.npy',new[sl].astype('f4')-h[sl])
 art.BASE=engine.BASE=B6;art.ROIS=engine.ROIS=REGIONS
 z=Z/'scratch';z.mkdir(exist_ok=True);geom,checks=engine.derived_patch(p,h,new,isl,z,Z);write_json(Z/'derived.json',{'geometry':geom,'preconditions':checks})
 write_json(Z/'measure.json',log);merge(Z/'from_package',Z,LOCAL,Z/'merged_members',B6)
def tile(src,dst):
 buf=src.read_bytes();p,lib,defs,h,s=art.coast.inputs(B6);names,en,r,Y,X,W,H=inventory(buf,defs);rs=r.copy()
 nraw=get(VAN+r'\terrain.tile_list')[1];ns,_,original=parse_tile_list(nraw)
 beds={int(original['pos'][i]):original[i] for i in np.flatnonzero(original['a']==3)}
 ask=json.loads((D/'stock_placements.json').read_text())['chosen'];idxs={};q3=names.index(r'terrain\tiles\campaign\sea\1x1\aa')
 for i in np.flatnonzero(np.isin(rs['a'],[3,7])&(X>=1838*2)&(X<1903*2)&(Y>=2*(880-410))&(Y<2*(880-396))):
  row=rs[i];idxs[int(row['pos']),int(row['a']),int(row['s'])]=int(i)
 for k in ask:
  x,y=k['target_halfcell'];ox,oy=k['original_halfcell'];n=k['asset'];o=original[k['original_record']];lst=[(idxs[y<<16|x,7,names.index(n)],o)]
  for a in (0,1):
   for b in (0,1):
    lst.append((idxs[(y+a)<<16|(x+b),3,q3],beds[(oy+a)<<16|(ox+b)]))
  for i,old in lst:rs[i]['hmin']=old['hmin'];rs[i]['hmax']=old['hmax']
 curr=np.memmap(Z/'merged_members/lf_height_map.dds','<u2','r',128,shape=h.shape)
 changed=np.load(Z/'height_delta.npy')!=0
 y0,y1,x0,x1=art.coast.pixels(LOCAL);mask=nd.maximum_filter(changed.astype('u1'),size=19)
 up=np.isin(rs['a'],[1,6])&(Y*4<y1)&((Y+H)*4>y0)&(X*4<x1)&((X+W)*4>x0);n_patched=0
 for i in np.flatnonzero(up):
  y,x,w,hh=map(int,(Y[i],X[i],W[i],H[i]));s0=mask[max(0,y*4-y0):max(0,(y+hh)*4-y0),max(0,x*4-x0):max(0,(x+w)*4-x0)]
  if not s0.any():continue
  pre=rs[i].tobytes();art.tiles.cull(rs[i],curr,y,x,w,hh);n_patched+=pre!=rs[i].tobytes()
 if dst.exists():raise FileExistsError(dst)
 dst.write_bytes(make_tile_list(buf,en,len(names),[],rs));print('27 original shore and 108 original seabed placements with original native bounds; adjusted outer ordinary terrain culls',n_patched)
if __name__=='__main__':
 if sys.argv[1]=='create':create()
 elif sys.argv[1]=='apply':tile(Path(sys.argv[2]),Path(sys.argv[3]))
