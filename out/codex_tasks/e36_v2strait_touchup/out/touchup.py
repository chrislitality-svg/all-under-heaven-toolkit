"""Prepare feathered terrain and tile edits for the registered 101V2 views."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

from register_v2 import (BASE, OUT, R, SCENE, TASKS, W, SurveyMap, coast, cover,
                         ndi, np, setup)
import terrain_polish as polish
import tile_delta as tiles
from coast_common import CM, TX, ring
from plan import protected
from hlp_amphib3 import HlpFile
from PIL import Image
from scipy.spatial import cKDTree

ROIS = {'tsukushi_bay': (1842,1867,393,410),
        'box3_and_west_bay': (1857,1888,410,431),
        'east_bay_inlets': (1888,1919,410,438),
        'east_bay_far_shore': (1919,1937,409,429)}
LOOK = (1841,1938,392,439)
X, Y = coast.X, coast.Y
LIST = TX+'terrain.tile_list'
HLP = CM+'hlp_data.esf'
TREES = CM+'display\\trees\\trees.campaign_tree_list'
LOGIC = {HLP, CM+'map_data.esf', CM+'pathfinding.ppd', 'campaigns\\main_attila\\startpos.esf'}
# Only these two camera-confirmed, entirely submerged decals are removed.
FLOATING_DECALS = (623529, 623601)
# The rest of each ROI supplies sampling context and room for whole tile footprints.
HEIGHT_ZONES = {'tsukushi_bay': [(1846.9,400.54,1.55,1.25),(1850.1,402.85,3.25,2.05)],
                'box3_and_west_bay': [(1872.0,421.15,10.5,3.0),(1864.8,417.7,4.8,4.2)],
                'east_bay_inlets': [(1900.8,421,5.8,4.2),(1911.0,428.7,4.4,3.2)],
                'east_bay_far_shore': [(1928,418.6,7.5,5.9)]}
# Remaining whole-cell issues must go through a logic review.
LEFTOVERS = [
    ('第4框北岸道路貼花的水側邊','strait_eastbay',438,392,1871,420,'1','與 8×3 道路貼花外緣重疊，屬海格。若要讓全幅道路落在陸上，需重訂岸線格或改道路線。'),
    ('第4框北岸道路貼花的水側邊','strait_eastbay',438,392,1872,420,'1','同一段道路貼花的水側。'),
    ('第4框北岸道路貼花的水側邊','strait_eastbay',438,392,1873,420,'1','同一段道路貼花的水側。'),
    ('第4框北岸道路貼花的水側邊','strait_eastbay',438,392,1874,420,'1','同一段道路貼花的水側。'),
    ('筑紫灣東側方島片','strait_tsukushi',779,551,1858,400,'2','兩格是不可通行的陸地，現有方島片下方大半已淹水。'),
    ('筑紫灣東側方島片','strait_tsukushi',779,551,1859,400,'2','同一塊陸地。確認是否保留島形，若要整塊退為水面需先改陸格。'),
]
ROAD = ('roads_climate', 'river_crossing')
COAST_ROAD = {(3750,914),(3742,916),(3740,917),(3738,917),(3736,917),(3734,916),
              (3732,916),(3730,917),(3728,918),(3725,924),(3738,919),(3754,915)}

def apron_roads(t):
    selected = {int(i) for i in coast.overlap(t,ROIS['box3_and_west_bay'])
                if t[2]['a'][i]==7 and t[7][i]=='roads_climate'
                and (int(t[4][i]),int(t[3][i])) in COAST_ROAD}
    coast.require(len(selected)==len(COAST_ROAD),'Coastal road placement differs')
    return selected

def guard(path=OUT):
    import shutil
    for branch in ('east_geo','east_geo_r6'):
        main = R/'out/build'/branch/'w23'
        coast.require(not any((main/name).exists() for name in ('USER_HOLD','HOLD_GAME')),
                      f'STOP: HOLD in {main}')
    coast.require(shutil.disk_usage(path).free >= 40*1024**3, 'STOP: less than 40 GiB free')

def protection(base, work, p, h, t, model):
    coast.LOOK = LOOK
    a = coast.audit(base,work)
    groups = json.loads((TASKS/'e31_strait_coasts/out/island_cells.json').read_text())
    for key in ('att_reg_tsushima','att_reg_iki','att_reg_india_anuradhapura'):
        groups.setdefault(key,{'core': [],'guard': []})
        rr,qq = np.nonzero(model.region==model.keys.index(key))
        core = set(zip(qq.tolist(),rr.tolist()))
        groups[key]['core'] += list(core)
        groups[key]['guard'] += list(ring(core))
    hk = work/'hlp_data.esf'
    hk.write_bytes(p.read(p.get(HLP)))
    cells, _ = protected(model,HlpFile(hk))
    hk.unlink()
    # Keep a native one-cell ring around all berths, in addition to the e31 island guard.
    berths = {cell for site in a.sites if site.kind=='berth' for cell in (*site.area,*site.positions)}
    groups['settlements_and_berths'] = {'core':list(cells | berths),'guard':list(ring(berths))}
    islands = coast.island_mask(h.shape,groups)
    protected_tiles = islands.copy()
    y0,y1,x0,x1 = coast.pixels(LOOK)
    for site in a.sites:
        sy,ey,sx,ex = a.bounds(site,5)
        if sy<y1 and ey>y0 and sx<x1 and ex>x0:
            footprint,_ = coast.site_footprint(a,site,(sy,ey,sx,ex))
            protected_tiles[sy:ey,sx:ex] |= ndi.binary_dilation(footprint,iterations=2)
    protected_height = protected_tiles | coast.settlement_mask(a)
    apron = apron_roads(t)
    for i in coast.overlap(t,LOOK):
        if i not in apron and t[2]['a'][i]==7 and t[7][i].startswith(ROAD):
            region = coast.tile_rect(t,i)
            protected_height[region] = True
    sys.path.insert(0,str(R/'out/build/east_geo/w21/trees'))
    import parse as tree
    sample = work/'trees.bin'
    sample.write_bytes(p.read(p.get(TREES)))
    head, models = tree.read(sample)
    sample.unlink()
    y0,y1,x0,x1 = coast.pixels(LOOK)
    trees = np.zeros((y1-y0,x1-x0),bool)
    for _, records in models:
        x = (records['x']/head[2]*h.shape[1]).astype(int)
        y = ((1-records['z']/head[3])*h.shape[0]).astype(int)
        sel = (y>=y0)&(y<y1)&(x>=x0)&(x<x1)
        trees[y[sel]-y0,x[sel]-x0] = True
    protected_height[coast.crop(LOOK)] |= ndi.binary_dilation(trees,iterations=2)
    return protected_tiles,protected_height,groups

def envelope(yy,xx,zones):
    rr,qq = 880-yy[:,None].astype('f4')/8,xx[None,:].astype('f4')/8
    weight = np.zeros((len(yy),len(xx)),dtype='f4')
    for q,r,rx,ry in zones:
        dist = np.sqrt(((qq-q)/rx)**2+((rr-r)/ry)**2)
        weight = np.maximum(weight,polish.smoothstep((1-dist)*np.float32(3.5)))
    return weight

def road_apron(t, box, model, raw, line, old_dry, yy, xx, protected):
    """Round a dry backing for paint stamps where the movement map has land."""
    y0,x0=yy[0],xx[0]
    stamp = np.zeros(raw.shape,bool)
    for i in apron_roads(t):
        stamp[coast.tile_rect(t,i,y0,x0)] = True
    q0,q1,r0,r1=box
    rs,qs=np.mgrid[r0-1:r1+2,q0-1:q1+2]
    points=np.stack(((880-rs)*8,qs*8+4),axis=-1)
    samples=np.stack(np.meshgrid(yy,xx,indexing='ij'),axis=-1)
    water=model.logic[rs,qs]
    land_dist,water_dist=[cKDTree(points[water==w]).query(samples)[0].astype('f4')
                          for w in (False,True)]
    logic_field=water_dist-land_dist
    dist=ndi.distance_transform_edt(~stamp).astype('f4')
    bank=(dist<=2.5)&(logic_field>1.5)
    shape=old_dry|bank
    field=(ndi.distance_transform_edt(shape)-ndi.distance_transform_edt(~shape)).astype('f4')
    rounded=ndi.gaussian_filter(np.clip(field,-15,15),2.3,mode='nearest')
    weight=coast.smooth(6-dist,5)*coast.smooth(logic_field-1,3)
    weight*=coast.smooth(ndi.distance_transform_edt(~protected)-1,3)
    # Start below the shore to taper into the shoal; dry bank follows the
    # rounded outline wherever the interior is safely on the logic land side.
    delta=np.clip(rounded*75,-520,380)
    target=line+delta
    proposed=raw+np.maximum(target-raw,0)*weight
    lower_bank=(rounded>=0)&(weight>=.65)
    proposed[lower_bank]=np.maximum(proposed[lower_bank],line[lower_bank]+8)
    return proposed

def height_proposal(p, t, h, s, model, protected):
    proposal = np.array(h)
    keep = np.ones(h.shape,bool)
    surface = polish.full_water_level(s)
    for tag,box in ROIS.items():
        guard()
        sl = coast.crop(box)
        yy,xx,_,raw,_ = coast.terrain(box,h,s)
        full, half = polish.water_levels(s,surface,coast.pixels(box))
        line = full.copy()
        line[::2,::2] = half
        depth = raw.astype('f4')-line
        dry = depth>=0
        # Work from the continuous height shoreline. Protect logic-cell centres
        # around the shore so rounding does not erase a playable headland.
        signed = (ndi.distance_transform_edt(dry)-ndi.distance_transform_edt(~dry)).astype('f4')
        field = ndi.gaussian_filter(np.clip(signed,-18,18),2.45,mode='nearest')
        phase = field>=0
        near = np.abs(signed) <= 8
        weight = envelope(yy,xx,HEIGHT_ZONES[tag])*near
        rim = ndi.distance_transform_edt(np.pad(np.ones(raw.shape,bool),1))[1:-1,1:-1]
        weight *= coast.smooth(rim-2,5)*coast.smooth(ndi.distance_transform_edt(~protected[sl])-1,5)
        centres = np.zeros(raw.shape,bool)
        # Bin centres from the same mapping used by the packed height surveys.
        centres[8::8,4::8] = True
        centres[0,4::8] = True
        weight *= coast.smooth(ndi.distance_transform_edt(~(centres & dry))-.5,3)
        ramp = np.clip(field*80,-620,700)
        proposed = depth+(ramp-depth)*weight*np.float32(.86)
        phase_eligible = (weight>=.64)&(phase!=dry)
        # Only smooth an existing contour. Avoid opening or closing marginal
        # slices at the edge of a feather and guard already-wet grid centres.
        desired = np.where(phase_eligible,phase,dry)
        proposed = np.where(desired,np.maximum(proposed,3),np.minimum(proposed,-3))
        proposed = np.where(weight>0,proposed+line,raw)
        if tag=='box3_and_west_bay':
            proposed = road_apron(t,box,model,proposed,line,dry,yy,xx,protected[sl])
        if tag=='tsukushi_bay':
            # Isolated three-pixel dry fleck and its shallow shoulder in sea logic.
            yy0,xx0=7040-400.54*8,1846.92*8
            distance = np.hypot(yy[:,None]-yy0,xx[None,:]-xx0).astype('f4')
            blend = coast.smooth(8-distance,5)*(~protected[sl])
            lower = np.minimum(proposed,line-np.float32(115))
            proposed += (lower-proposed)*blend
        values = np.clip(np.rint(proposed),0,65535).astype('<u2')
        local = ~protected[sl] & (values!=raw)
        proposal[sl][local]=values[local]
        keep[sl] = ~local
        print('HEIGHT_PROPOSAL',tag,int(local.sum()),'visible phase changes',int(((proposal[sl]>=line)!=dry).sum()),flush=True)
    # Apply e22 after the local height proposal, using the unchanged 101V2 PPD.
    boxes = polish.pixel_boxes(h,proposal,[(r0,r1,q0,q1) for q0,q1,r0,r1 in ROIS.values()])
    types, cliffs = polish.protected_geometry(p)
    pads = polish.prop_pads(p,None)
    final = proposal.copy()
    for core,box in polish.blocks(boxes):
        guard()
        y0,y1,x0,x1=core
        sub=np.s_[y0-box[0]:y1-box[0],x0-box[2]:x1-box[2]]
        new,_=polish.edit_block(proposal,box,polish.roi_weights(box,boxes),s,surface,types,cliffs,
                               keep,pads,12,np.float32(88))
        final[y0:y1,x0:x1]=new[sub]
    coast.require(polish.verify_geometry(h,proposal,final,boxes),'e22 geometry gate failed')
    coast.require(np.array_equal(h[keep],final[keep]),'e22 crossed the edit/protection mask')
    print('TERRAIN_POLISH_LAST PASS',int(np.count_nonzero(final!=proposal)),flush=True)
    return final

def tiles_for(p, lakes, definitions, t, h, new, s, fixed):
    coast.ROIS = tiles.ROIS = ROIS
    coast.LOOK = tiles.LOOK = LOOK
    allowed = tiles.tile_allowance(t,fixed)
    donors = defaultdict(list)
    alpha = tiles.clip_for(lakes)
    for d in definitions.values():
        if d.family=='sbank31' and tiles.SHORE_VARIANT.search(d.path):
            donor=d.path.rsplit('\\',1)[-1].split('_1x1_s')[0].removeprefix('1x1_')
            donors[donor].append(d)
    from functools import lru_cache
    @lru_cache(maxsize=None)
    def options(donor):
        names=[tiles.SEA,coast.GROUND_PATH+donor+'\\1x1']
        masks=[np.zeros((4,4),bool),np.ones((4,4),bool)]
        for definition in donors[donor]:
            a=alpha(definition.alpha)
            dy,dx=np.array(a.shape)//3
            mask=np.asarray(Image.fromarray(a[dy:2*dy,dx:2*dx]).resize((4,4),Image.Resampling.BILINEAR))>=128
            names.append(definition.path)
            masks.append(mask)
        return names,np.stack(masks)

    consumed = defaultdict(set)
    insert = defaultdict(list)
    findings = {}
    for tag,box in ROIS.items():
        guard()
        yy,xx,dep,_,line = coast.terrain(box,h,s)
        y0,x0=yy[0],xx[0]
        dep_after = new[coast.crop(box)].astype('f4')-line
        land, water, indices=cover(t,definitions,lakes,box,pitch=1)
        focus=envelope(yy,xx,HEIGHT_ZONES[tag])>0
        focus &= ~fixed[coast.crop(box)]
        candidate = focus.reshape(len(yy)//4,4,len(xx)//4,4).any((1,3))
        counts = {layer:Counter() for layer in coast.GROUND}
        for layer in coast.GROUND:
            owners = defaultdict(list)
            local=indices[t[2]['a'][indices]==layer]
            for i in local:
                y,x,w,ht = (int(a[i]) for a in t[3:7])
                for a in range(max(y,y0//4),min(y+ht,(yy[-1]+1)//4)):
                    for b in range(max(x,x0//4),min(x+w,(xx[-1]+1)//4)):
                        owners[a,b].append(int(i))
            for j,k in zip(*np.nonzero(candidate)):
                sl=np.s_[j*4:j*4+4,k*4:k*4+4]
                want=dep_after[sl]>=0
                prev=land[layer][sl]>=0
                if np.array_equal(prev,want) or fixed[coast.crop(box)][sl].any():
                    continue
                y,x=y0//4+j,x0//4+k
                group=owners[y,x]
                if any(not allowed[i] or t[5][i]!=t[6][i] or
                       (t[5][i]>1 and set(definitions[t[8][i]].mask)-{'1'}) for i in group):
                    counts[layer]['locked'] += 1
                    continue
                if not group and not want.any():
                    continue
                if not group and not (want & (dep[sl]<0)).any():
                    continue
                # For existing bare dry art below roads avoid creating new fill.
                if not group and not (prev.any() or (dep[sl]<0).all()):
                    continue
                donor='grass_01'
                if layer==6:
                    pool=land[layer][max(0,j*4-12):j*4+16,max(0,k*4-12):k*4+16]
                    candidates=Counter(t[7][pool[pool>=0]])
                    donor=next((str(name) for name,_ in candidates.most_common()
                                if name.startswith(('grass','mud','sand')) and donors[name]),'grass_04')
                names,masks=options(donor)
                scores=1.25*(~masks&want).sum((1,2))+1.75*(masks&~want).sum((1,2))
                best=int(np.argmin(scores))
                old=1.25*(~prev&want).sum()+1.75*(prev&~want).sum()
                if scores[best]>=old:
                    continue
                pick=max(group) if group else int(local[np.argmin((t[3][local]-y)**2+(t[4][local]-x)**2)])
                row=t[2][pick].copy()
                row['pos']=(y<<16)|x
                row['f']=16
                tiles.cull(row,new,y,x,1,1)
                for i in group:
                    consumed[i].add((y,x))
                insert[pick if group else None].append((names[best]+'\\aa',row))
                counts[layer]['water_overdraw_removed']+=int((prev&~want).sum()-(masks[best]&~want).sum())
                counts[layer]['cells_refit']+=1
        print('TILE_LAYER_DIAGNOSIS',tag,counts,flush=True)
        findings[tag]={str(layer):dict(v) for layer,v in counts.items()}

    repl = {}
    for i,cells in consumed.items():
        y,x,w,_ = (int(a[i]) for a in t[3:7])
        original = tiles.name_of(t,i)
        parts = [] if w==1 else tiles.split(original,t[2][i],cells,y,x,w,definitions)
        saved=[]
        for asset,row,py,px,wt,ht in parts:
            tiles.cull(row,new,py,px,wt,ht)
            saved.append((asset,row))
        repl[i]=saved+insert[i]
    for i in FLOATING_DECALS:
        coast.require(allowed[i] and t[2]['a'][i]==7 and t[7][i]=='sea_coast','L7 match is unsafe')
        rect=coast.tile_rect(t,i)
        y,x=rect[0],rect[1]
        surface=np.maximum(s[y.start//2:y.stop//2,x.start//2:x.stop//2].astype('f4')*4,3522)
        coast.require((h[y.start:y.stop:2,x.start:x.stop:2]<surface).all(),'L7 decal touches dry land')
        print('L7_REMOVE',tiles.key_of(t[2][i]),tiles.name_of(t,i),flush=True)
        repl[i]=[]
    near = np.zeros(h.shape,bool)
    near[coast.crop(LOOK)] = ndi.maximum_filter(new[coast.crop(LOOK)]!=h[coast.crop(LOOK)],size=19)
    for i in np.flatnonzero(allowed & coast.contains(t,near)):
        if i in repl or t[2]['a'][i] not in coast.GROUND:
            continue
        row=t[2][i].copy()
        y,x,w,ht=(int(a[i]) for a in t[3:7])
        tiles.cull(row,new,y,x,w,ht)
        if row.tobytes()!=t[2][i].tobytes():
            repl[i]=[(tiles.name_of(t,i),row)]
    def serialized(items):
        return [{'key':tiles.key_of(row),'record':tiles.signature_row(row,name)} for name,row in items]
    edits={'replace_or_remove':[{'key':tiles.key_of(t[2][i]),
                                 'before':tiles.signature_row(t[2][i],tiles.name_of(t,i)),
                                 'after':serialized(items)} for i,items in sorted(repl.items())],
           'add':serialized(insert[None])}
    print('TILE_DELTA',len(repl),'replacements/removals,',len(edits['add']),'additions',flush=True)
    return edits, findings

def plan_edits(base,work):
    guard()
    p,l,d,h,s=coast.inputs(base)
    t=coast.tile_inventory(p,d)
    root,game=setup(str(R))
    survey=SurveyMap(root,str(base),game)
    fixed, height_fixed, groups=protection(base,work,p,h,t,survey)
    new=height_proposal(p,t,h,s,survey,height_fixed)
    edits,stats=tiles_for(p,l,d,t,h,new,s,fixed)
    return p,l,d,t,h,s,new,fixed,edits,stats

def leftovers(path):
    with path.open('w',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(('spot','frame','screen_x','screen_y','q','r','ppd_type','finding'))
        writer.writerows(LEFTOVERS)
