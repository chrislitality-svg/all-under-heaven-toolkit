"""Inventory and preserve actual land, beach, water depths, seabed and model boundaries for two stock reaches."""
from cape_native_heights import *
from collections import Counter
from scipy import ndimage as nd
J=WORK/'intact_reaches';J.mkdir(exist_ok=True)
def fetch(leaf):
 _,b=get(VAN+'\\'+leaf);H,W=struct.unpack_from('<II',b,12);return np.frombuffer(b,'<u2',H*W,128).reshape(H,W)
def study():
 _,dd=get(DB);df=parse_database(dd)[2];_,tr=get(VAN+'\\terrain.tile_list');names,_,rows,Y,X,W,H=inventory(tr,df)
 native=fetch('lf_height_map.dds');water=fetch('lf_sea_height_map.dds')
 p,l,defs,eh,es=art.coast.inputs(WORK.parent/'control/candidate7');east=art.coast.tile_inventory(p,defs)
 inp=json.loads((WORK/'diagnostics/stock_headland_real.json').read_text());rlog={}
 for k,v in inp.items():
  x,y=v['candidates'][0]['half_origin'];q0,q1,r0,r1=v['east'];sw=(q1-q0)*2;sh=(r1-r0)*2
  # Source and destination share the same half-tile phase. No mirroring/resampling.
  wW=wH=None;g=native[4*y:4*(y+sh),4*x:4*(x+sw)];s=water[2*y:2*(y+sh),2*x:2*(x+sw)]
  wet=g<3522;sy=np.repeat(np.repeat(s,2,axis=0),2,axis=1)
  dry=~wet; qh=art.coast.crop(v['east']);etz=eh[qh];etw=np.repeat(np.repeat(es[qh[0].start//2:qh[0].stop//2,qh[1].start//2:qh[1].stop//2],2,axis=0),2,axis=1)
  mask=(X+W>x)&(X<x+sw)&(Y+H>y)&(Y<y+sh)
  ids=np.flatnonzero(mask);inside=mask&(X>=x)&(X+W<=x+sw)&(Y>=y)&(Y+H<=y+sh)
  detail=[]
  for i in ids:
   record=rows[i];detail.append({'row':int(i),'asset':names[record['s']],'source':[int(X[i]),int(Y[i])],'size':[int(W[i]),int(H[i])],'layer':int(record['a']),'flag':int(record['f']),'bounds':[float(record['hmin']),float(record['hmax'])],'inside':bool(inside[i])})
  scope=art.coast.overlap(east,v['east'])
  protected={str(east[7][i]) for i in scope if not str(east[7][i]).startswith(('grass','sea','sand','mud','sbank'))}
  st={'core':v['east'],'source':v['candidates'][0],'source_rows':len(ids),'inside':int(inside.sum()),'boundary_crossing':int((mask&~inside).sum()),'source_hard_infrastructure':sorted({row['asset'] for row in detail if row['layer'] not in (1,3,6) and '\\sea_coast\\' not in row['asset']}),'destination_materials_to_preserve':sorted(protected),'stock_median_seaDDS_over_true_dry_and_wet':[float(np.median(sy[dry])),float(np.median(sy[wet]))],'stock_native_under_dry_and_wet':[float(np.median(g[dry])),float(np.median(g[wet]))],'east_raw_mean_water_dds':float(np.mean(etw)),'actual_source_materials':dict(Counter(f"{r['layer']} {r['asset'].split(chr(92))[3]}" for r in detail))}
  rlog[k]=st
  np.savez_compressed(J/(k+'.npz'),height=g,sea_height=s,stock_rows=rows[ids],row_ids=ids)
  (J/(k+'_source_records.json')).write_text(json.dumps(detail,indent=2)+'\n')
  print(k,st)
 (J/'source_manifest.json').write_text(json.dumps(rlog,indent=2)+'\n')
if __name__=='__main__':study()
