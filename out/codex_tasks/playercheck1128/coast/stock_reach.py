"""Move an intact original-game cape section with its height, bathymetry and actual sparse material rows."""
from cape_native_heights import *
from intact_stock_sections import fetch
from scipy import ndimage as nd
import struct
R7=WORK.parent/'control/candidate7'
F=WORK/'contiguous_reaches';F.mkdir(exist_ok=True)
B=(1838,1903,395,411)
ALLOWED=('sea','grass_','sand_','mud_','sbank','farmland','scrub','burnt_ground')
def source_boxes():
 v=json.loads((WORK/'diagnostics/stock_headland_sites.json').read_text());rows={}
 for n,k in v.items():
  # Selection excludes original physical settlement/port centres and road objects, and
  # requires genuine dry ground records and open sea records flanking the selected geometry.
  v0=k['candidates'][0];q0,q1,r0,r1=k['east'];x,y=v0['half_origin'];rot=v0['quarter_turns_ccw_target_to_source']
  w,h=(q1-q0)*2,(r1-r0)*2
  rows[n]=(x,y,(h if rot%2 else w),(w if rot%2 else h),q0*2,(880-r1)*2,rot)
 return rows
def oriented(col,row,w,h,source_w,source_h,k):
 for i in range(k):
  col,row,w,h,source_w,source_h=source_h-row-h,col,h,w,source_h,source_w
 return col,row,w,h
def original_rows():
 _,b=get(VAN+'\\terrain.tile_list');_,data=get(DB);defs=parse_database(data)[2];return (*inventory(b,defs),defs)
def prep():
 h=fetch('lf_height_map.dds');lq=fetch('lf_height_map_lq.dds');sea=fetch('lf_sea_height_map.dds');names,_,src,ys,xs,ws,hs,defs=original_rows()
 real={};stored={};dl=3
 for nm,(sx,sy,sw,sh,tx,ty,rot) in source_boxes().items():
  rows=np.flatnonzero((xs+ws>sx)&(xs<sx+sw)&(ys+hs>sy)&(ys<sy+sh));manifest=[]
  for j in rows:
   xx,yy,ww,hh=map(int,(xs[j],ys[j],ws[j],hs[j]));i,k,w1,h1=oriented(xx-sx,yy-sy,ww,hh,sw,sh,rot);res=src[j].copy();ori=int(res['f']);n=names[int(res['s'])];fam=n.split('\\')[3]
   if not fam.startswith(ALLOWED) or (int(res['a']) not in (1,3,6) and not (int(res['a'])==7 and fam=='sea_coast')):raise ValueError((nm,xx,yy,n,int(res['a'])))
   flag=[16,32,64,128][([16,32,64,128].index(ori&~4)+rot)%4]|(ori&4)
   z=(tx+i,ty+k);manifest.append({'source_record':int(j),'name':n,'stock':(xx,yy),'target':z,'original_flag':ori,'target_flag':flag,'target_wh':[w1,h1],'layer':int(res['a']),'bounds':[float(res['hmin']),float(res['hmax'])]})
  c={'target_origin':[tx,ty],'target_wh':list((sh,sw) if rot%2 else (sw,sh)),'source_rect':[sx,sy,sw,sh],'clockwise_quarters':rot,'halfcell_halo':dl,'source_records':manifest}
  for leaf,buf,s in [('heights',h,4),('low',lq,2),('sea',sea,2)]:
   source=buf[s*(sy-dl):s*(sy+sh+dl),s*(sx-dl):s*(sx+sw+dl)];stored[nm+'_'+leaf]=np.rot90(source,-rot)
  real[nm]=c
 (F/'placement.json').write_text(json.dumps(real,indent=2)+'\n');np.savez_compressed(F/'unaltered_retail_rasters.npz',**stored)
 print('Two continuous stock reaches:',[(k,len(v['source_records'])) for k,v in real.items()])
def sea_member(p,updates):
 key=art.coast.TX+'lf_sea_height_map.dds';b=bytearray(engine.READ(p,key));hh,ww=struct.unpack_from('<II',b,12);mips,=struct.unpack_from('<I',b,28);pos=128
 current=None;mask=None
 for mip in range(mips):
  native=np.frombuffer(b,'<u2',hh*ww,pos).reshape(hh,ww);pos+=2*hh*ww
  if mip==0:
   nextmap=native.copy()
   for ys,xs,a in updates:
    nextmap[ys,xs]=a
   mask=nextmap!=native
  else:
   py,px=hh*2,ww*2
   sub=current[:py,:px].reshape(hh,2,ww,2);nextmap=np.rint(sub.mean(axis=(1,3))).astype('<u2')
   mask=mask[:py,:px].reshape(hh,2,ww,2).any(axis=(1,3))
  native[mask]=nextmap[mask];current=native.copy();hh,ww=max(1,hh//2),max(1,ww//2)
 assert pos==len(b);return bytes(b)
if __name__=='__main__':prep()
