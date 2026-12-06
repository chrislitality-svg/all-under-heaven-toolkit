"""Round the new coast from signed distances and refit existing shoreline tiles."""
import copy
import csv
import json
from pathlib import Path
import sys

from coast_common import *
import frag_gate as frag
from hlp_amphib3 import HlpFile
from plan import base_map, protected, work_list
from logic import read_flips
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
import strait as e31
import terrain_polish as polish

LOOK = (1780, 1922, 385, 467)
GAZE = e31.crop(LOOK)
E22 = TASKS/'e22_terrain_polish/out'


def signed(mask):
    return (ndi.distance_transform_edt(mask).astype('f4') -
            ndi.distance_transform_edt(~mask).astype('f4'))


def plane(q,r):
    # Calibrated centre of the campaign's straight-column height grid.
    return np.stack((q*8+4,(880-r)*8),axis=-1)


def openings(mask, pixels):
    return ndi.gaussian_filter(np.clip(signed(mask),-18,18),pixels,mode='nearest')>0


def paint_box():
    y0,y1,x0,x1=e31.pixels(LOOK)
    y,x = np.mgrid[y0:y1,x0:x1]
    return y,x,np.stack((x,y),axis=-1)


def visual_mask(flags, shape, y0, x0):
    masks = {True:np.zeros(shape,bool),False:np.zeros(shape,bool)}
    for flag in flags:
        if flag['layer']!='visible':
            continue
        water = flag['kind'] in ('islet','peninsula')
        for r,c0,c1 in flag['sample_runs']:
            y=(ROWS*4+1-r)*2-y0
            x=2*c0-x0
            masks[water][y-1:y+1,x-1:x+2*(c1-c0)-1]=True
    return masks


def target_water(m, wet, flips, flags, xy, allowed):
    q0,q1,r0,r1=LOOK
    y0,_,x0,_=e31.pixels(LOOK)
    r,q=np.mgrid[r0:r1,q0:q1]
    centers = plane(q,r)
    before = m.logic[r,q]
    after = before.copy()
    for (q,r),row in flips.items():
        after[r-r0,q-q0]=row['new_class']=='sea'

    # Compare distances to revised sea and dry centres at continuous pixel
    # positions. Blend only within the neighbourhood of actual flipped cells.
    distances=[cKDTree(centers[after==value]).query(xy)[0].astype('f4') for value in (False,True)]
    shore = ndi.gaussian_filter(np.clip(distances[0]-distances[1],-20,20),1.7,mode='nearest')
    desired = wet.copy()
    for value in (False,True):
        points = np.asarray([c for c,row in flips.items() if (row['new_class']=='sea')==value])
        near = cKDTree(plane(*points.T)).query(xy)[0].astype('f4')
        # The original Gaya waterline extends well beyond the painted
        # gameplay coast. Reconcile the seaward side of those cuts across
        # the adjacent water, or the old coastline leaves stranded slivers.
        radius=np.where(xy[...,0]<1827*8,np.float32(54),np.float32(11)) if value else np.float32(11)
        desired[(near<radius) & ((shore>0)==value) & allowed]=value
    for value,mask in visual_mask(flags,wet.shape,y0,x0).items():
        expanded=ndi.distance_transform_edt(~mask) <= 3.0
        desired[expanded & allowed]=value
    # Round corners before driving elevations through the target shoreline.
    rounded=openings(desired,1.7)
    boundary=ndi.distance_transform_edt(~(desired!=wet))<4.0
    return np.where(boundary & allowed,rounded,desired)


def visible_flags(m, height, surface):
    new=copy.copy(m)
    wet = height[4::2,::2][::-1] < np.maximum(surface[2:][::-1].astype('i4')*4,frag.FLOOR)
    # Mirror SurveyMap.waterline's southern indexing.
    require(wet.shape==(ROWS*4,WIDTH*4),f'visible shape {wet.shape}')
    flags=[]
    for water in (False,True):
        phase = wet if water else ~wet
        lab,n,k,_,found,_=frag.phase_components(new,phase,water,'visible',4,FRAG_BOX,False)
        found.extend(frag.small_parts(new,phase,lab,n,k,'visible',4,FRAG_BOX,water))
        flags.extend(f for f in found if frag.rule(f,frag.THRESHOLDS['visible']))
    return [f for f in flags if any(in_rois(q,r) for q,r in f['cells'])]


def fixed_terrain(a, h, islands):
    keep=e31.island_mask(h.shape,islands)
    y0,y1,x0,x1=e31.pixels(LOOK)
    for site in a.sites:
        box=a.bounds(site,5)
        sy,ey,sx,ex=box
        if sy<y1 and ey>y0 and sx<x1 and ex>x0:
            shape,_=e31.site_footprint(a,site,box)
            keep[sy:ey,sx:ex] |= ndi.binary_dilation(shape,iterations=2)
    _,_,models,yy,xx=e31.marker_coordinates(a.read('terrain','prop_marker.markers'))
    leaves={int(i) for _,name,ids in models if name.lower().endswith('/fallen_leaves_medium.rigid_model_v2') for i in ids}
    for i in np.flatnonzero((yy>=y0)&(yy<y1)&(xx>=x0)&(xx<x1)):
        if i not in leaves:
            y,x=int(yy[i]),int(xx[i])
            keep[y-3:y+5,x-3:x+5]=True
    return keep


def polish_height(stage, p, h, proposal, surface, s, protect):
    # Run the e22 height algorithm on its normal blocks, using the final
    # candidate PPD to protect impassable terrain. The pack-vs-pack fleet
    # and LANDWET checks run once the candidate has both art and logic.
    class GeometryPack:
        def get(self, key):
            return p.get(key)

        def read(self, entry):
            if entry['name'].lower()==CM+'pathfinding.ppd':
                return (stage/'new.regen.ppd').read_bytes()
            return p.read(entry)

    boxes=polish.pixel_boxes(h,proposal,[(r0,r1,q0,q1) for q0,q1,r0,r1 in ROIS.values()])
    types,cliffs=polish.protected_geometry(GeometryPack())
    pads=polish.prop_pads(p,None)
    result=proposal.copy()
    for core,box in polish.blocks(boxes):
        roi=polish.roi_weights(box,boxes)
        y0,y1,x0,x1=core
        sub=np.s_[y0-box[0]:y1-box[0],x0-box[2]:x1-box[2]]
        new,_=polish.edit_block(proposal,box,roi,s,surface,types,cliffs,protect,pads,12,np.float32(88))
        result[y0:y1,x0:x1]=new[sub]
    require(polish.verify_geometry(h,proposal,result,boxes),'e22 geometry gate failed')
    require(np.array_equal(h[protect],result[protect]),'polishing changed protected terrain')
    print('HEIGHT_LAST_STEP TERRAIN_POLISH_PASS',int(np.count_nonzero(result!=proposal)),flush=True)
    return result


def proposal(stage):
    p,lakes,definitions,h,s=e31.inputs(BASE)
    m=base_map()
    graph=HlpFile(stage/'hlp_data.esf')
    _, landing=protected(m,graph)
    a=e31.audit(BASE,stage)
    e31.LOOK=LOOK
    e31.ROIS=ROIS
    keep=fixed_terrain(a,h,e31.island_cells(a,p))
    for q,r in landing:
        y=int((880-r)*8)
        keep[y-5:y+5,8*q:8*q+8]=True
    inside=e31.box_mask(h.shape,ROIS.values())
    y,x,xy=paint_box()
    rim=ndi.distance_transform_edt(inside[GAZE]).astype('f4')
    guard=ndi.distance_transform_edt(~keep[GAZE]).astype('f4')
    allowed=(rim>=6)&(guard>=3)
    surface=polish.full_water_level(s)
    line=surface[GAZE].copy()
    y0,y1,x0,x1=e31.pixels(LOOK)
    line[::2,::2]=np.maximum(s[y0//2:y1//2,x0//2:x1//2].astype('f4')*4,frag.FLOOR)
    raw=h[GAZE].astype('f4')
    wet=raw<line
    flips=read_flips(stage)
    flags = work_list()
    desired=target_water(m,wet,flips,flags,xy,allowed)

    out=h.copy()
    def heights(desired):
        support=ndi.distance_transform_edt(~(wet!=desired)).astype('f4')
        weight=e31.smooth(11-support,8)*e31.smooth(rim,8)*e31.smooth(guard,6)
        shape=signed(~desired)
        ramp=np.clip(shape*70,-720,760)
        result=(raw+weight*(line+ramp-raw)).astype('f4')
        # Once the shore has passed over a pixel, enforce the phase after
        # rounding. The signed target tends to zero approaching the waterline.
        result[desired]=np.minimum(result[desired],line[desired]-2)
        result[~desired]=np.maximum(result[~desired],line[~desired]+2)
        active=(weight>0)&allowed
        out[GAZE]=np.clip(np.rint(np.where(active,result,raw)),0,65535).astype('<u2')
        return active

    for attempt in range(5):
        support=heights(desired)
        remain=visible_flags(m,out,s)
        print('VISIBLE_PROTOTYPE',attempt,len(remain),
              [(f['kind'],f['size_hexes'],f['box']) for f in remain],flush=True)
        if not remain:
            break
        additions=visual_mask(remain,wet.shape,y0,x0)
        old=desired.copy()
        for water,mask in additions.items():
            if mask.any():
                desired[(ndi.distance_transform_edt(~mask)<=2.5)&allowed]=water
        if np.array_equal(old,desired):
            break
    support=heights(desired)
    protect=np.ones(h.shape,bool)
    protect[GAZE]=~support
    protect |= keep
    out[protect]=h[protect]
    print('HEIGHT_PROPOSAL',int((out[GAZE]!=h[GAZE]).sum()),flush=True)
    new=polish_height(stage,p,h,out,surface,s,protect)
    require(np.array_equal(h[~inside],new[~inside]),'height changed outside the ROIs')
    require(np.array_equal(h[keep],new[keep]),'height changed at frozen land or settlement')
    np.save(stage/'height_patch.npy',new[GAZE])
    np.save(stage/'art_keep.npy',keep[GAZE])
    remain=visible_flags(m,new,s)
    for f in remain:
        print('VISIBLE_REMAINING',f['kind'],f['size_hexes'],f['box'],f['cells'],flush=True)
    require(not remain,'visible fragmentation remains in the strait ROIs')
    print('ART_VISIBLE_ROIS PASS zero audit flags')


if __name__=='__main__':
    proposal(Path(sys.argv[1]))
