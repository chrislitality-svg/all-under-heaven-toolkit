from pathlib import Path
import os,sys,collections,json
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[4];os.environ['R']=str(ROOT);sys.path.insert(0,str(ROOT/'out/codex_tasks/e39_v3_audit/out'));import audit_data as ad
BASE=HERE.parents[1]/'control/candidate14';ad.SETS['fourteen']=BASE
if __name__=='__main__':
 m=ad.Map('fourteen');pd=json.loads((ROOT/'out/build/east_geo_r6/w23/map11/coast/ports_m14.json').read_text());print('sources',m.s.sroot if hasattr(m.s,'sroot') else m.s.entries.get('startpos.esf'));print('example',pd['att_reg_yangzhou_wujun']);
 for name,rec in m.records.items():
  k=rec.kids(); city=m.towns.get(name,(-1,-1));
  if city[0]>=1023 and (name in pd or k[15].value or k[18].value!=65535):print(name,city,k[15].value,k[18].value,m.berth(name),[k[i].value for i in [17,21,22]if i<len(k)],name in pd)
 print('sources',m.s.entries.get('campaigns\\main_attila\\startpos.esf'))
