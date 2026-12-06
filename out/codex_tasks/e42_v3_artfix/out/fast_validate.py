"""Run the production cliff measurements on the in-memory proposed tile list."""
import sys
from artfix import *
from delta_engine import apply_tile_delta, READ
import stretch_gate as stretch
import map_precheck as precheck
from build_alpha_lakes import DB_NAME


def stretch_check(p,d,t,h,s,new,edits):
    raw,result=apply_tile_delta(t,d,READ(p,LIST),edits)
    _,sources=precheck.resolve_set(BASE)
    payload=precheck.payload
    precheck.payload=lambda src:raw if src==sources['terrain.tile_list'] else payload(src)
    try:
        start=stretch.EAST*2
        names,mats=stretch.materials(sources,h.shape,start)
        flags=stretch.flags(new,s,names,mats,start)
    finally:
        precheck.payload=payload
    additions,worse=stretch.regressions(flags,STRETCH_FLAGS)
    coast.save_json(OUT/'stretch_preflight.json',{'flags':flags,'new':additions,'worse':worse})
    print('STRETCH_PREFLIGHT',len(flags),'new',len(additions),'worse',len(worse),flush=True)
    for entry in additions+worse:
        print(entry['kind'],entry['box'],entry['materials'],entry['peak_u16_2px'],flush=True)
    return not additions and not worse


if __name__=='__main__':
    work=OUT/'.work'
    p,l,d,t,h,s,new,island,ground,protected,edits=plan(work)
    for tag,box in ROIS.items():
        np.save(work/(tag+'.npy'),new[coast.crop(box)])
    coast.save_json(work/'edits.json',edits)
    sys.exit(0 if stretch_check(p,d,t,h,s,new,edits) else 1)
