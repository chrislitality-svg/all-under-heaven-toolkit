"""Fit local stock-family tile masks and serialize position/layer keyed edits."""
from functools import lru_cache
from strait import *
from evidence import cover

SEA = GROUND_PATH+'sea\\1x1'


def name_of(t, i):
    return t[0][t[2]['s'][i]]


def tile_allowance(t, fixed):
    return np.logical_or.reduce([enclosed_records(t, b) for b in ROIS.values()]) & ~contains(t,fixed)


def cull(row, height, y, x, w, h):
    # The stock derive uses 9 px of padding and square culling extents.
    k=max(w,h)
    block=height[4*y-9:4*(y+k)+9,4*x-9:4*(x+k)+9]
    row['hmin']=min(row['hmin'], np.float32(block.min()/65535))
    row['hmax']=max(row['hmax'], np.float32(block.max()/65535))


def split(name, row, consumed, y, x, k, defs):
    region={(r,c) for r,c in consumed if y<=r<y+k and x<=c<x+k}
    if not region:
        family=name.rsplit('\\',2)[0]
        variant=name.rsplit('\\',1)[1]
        base=family+f'\\{k}x{k}'
        if base in defs:
            q=row.copy()
            q['pos'] = (y<<16) | x
            return [(base+'\\'+variant,q,y,x,k,k)]
    if k==1:
        require(bool(region),f'Cannot preserve a split child of {name}')
        return []
    step=k//2
    return [child for a in (0,step) for b in (0,step)
            for child in split(name,row,region,y+a,x+b,step,defs)]


def ground_plans(t, definitions, lakes, old, new, sea, fixed, editable):
    read_alpha=clip_for(lakes)
    donors=defaultdict(list)
    for d in definitions.values():
        if d.family=='sbank31' and SHORE_VARIANT.search(d.path):
            donor=d.path.rsplit('\\',1)[-1].split('_1x1_s')[0].removeprefix('1x1_')
            donors[donor].append(d)

    @lru_cache(maxsize=None)
    def choices(donor):
        names=[SEA, GROUND_PATH+donor+'\\1x1']
        masks=[np.zeros((4,4),bool), np.ones((4,4),bool)]
        for d in donors[donor]:
            mask=read_alpha(d.alpha)
            h,w=mask.shape
            aa=mask[h//3:2*h//3,w//3:2*w//3]
            masks.append(np.asarray(Image.fromarray(aa).resize((4,4),Image.Resampling.BILINEAR))>=128)
            names.append(d.path)
        return names,np.stack(masks)

    edits={}
    evidence=[]
    for name,box in ROIS.items():
        y0,y1,x0,x1=pixels(box)
        yy,xx,d,raw,line=terrain(box,old,sea)
        after=new[crop(box)].astype('f4')-line
        wet=d<0
        covers, floor, ids=cover(t,definitions,lakes,box,pitch=1)
        changed=(new[crop(box)]!=raw)
        zone=ndi.binary_dilation(changed,iterations=2)
        shore=np.minimum(ndi.distance_transform_edt(wet),24)+np.minimum(ndi.distance_transform_edt(~wet),24)
        old_floor=~wet
        overlap_ground={}
        for layer in GROUND:
            owners=defaultdict(list)
            for i in ids[t[2]['a'][ids]==layer]:
                r,c,w,h=map(int,(t[3][i],t[4][i],t[5][i],t[6][i]))
                for y in range(max(r,y0//4),min(r+h,y1//4)):
                    for x in range(max(c,x0//4),min(c+w,x1//4)):
                        owners[y,x].append(int(i))
            overlap_ground[layer]=owners
        candidates=(zone & (shore <= 12) & ~fixed[crop(box)]).reshape((y1-y0)//4,4,(x1-x0)//4,4).any((1,3))
        # The measured alpha samples, independently tested in layers 1 and 6.
        for j,k in zip(*np.nonzero(candidates)):
            sl=np.s_[4*j:4*j+4,4*k:4*k+4]
            want=after[sl]>=0
            if fixed[crop(box)][sl].any():
                continue
            r,c=y0//4+j,x0//4+k
            fits_by_layer=[]
            for layer in GROUND:
                owners=overlap_ground[layer][r,c]
                prev=covers[layer][sl]>=0
                if ((want==prev).all() and (want.any() or (floor[layer][sl]>=0).all())):
                    continue
                if any(not editable[i] or t[5][i]!=t[6][i] or
                       (t[5][i]>1 and set(definitions[t[8][i]].mask)-{'1'}) for i in owners):
                    continue
                near=covers[layer][max(0,4*j-16):4*j+20,max(0,4*k-16):4*k+20]
                pool=near[near>=0]
                if layer==1:
                    donor='grass_01'
                else:
                    histogram=Counter(t[7][pool])
                    donor=next((str(f) for f,_ in histogram.most_common()
                                if f.startswith(('grass','mud','sand')) and donors[f]),
                               'grass_04')
                options,masks=choices(donor)
                # Keep bare land from exposing seabed, and avoid painting
                # bright grass beyond the new shoal line.
                scores=1.3*(~masks&want).sum((1,2)) + 1.5*(masks&~want).sum((1,2))
                best=int(np.argmin(scores))
                oldscore=1.3*(~prev&want).sum() + 1.5*(prev&~want).sum()
                missing=(floor[layer][sl]<0).all() and not want.any() and not prev.any()
                if not missing and scores[best]>=oldscore:
                    continue
                if not owners:
                    ids_l=ids[t[2]['a'][ids]==layer]
                    pick=int(ids_l[np.argmin((t[3][ids_l]-r)**2 + (t[4][ids_l]-c)**2)])
                else:
                    pick=max(owners)
                asset=options[best]+'\\aa'
                row=t[2][pick].copy()
                row['pos']=(r<<16)|c
                if asset.startswith(GROUND_PATH+'sbank31') or asset.startswith(GROUND_PATH+'sea'):
                    row['f']=16
                cull(row,new,r,c,1,1)
                edits[layer,r,c]=(owners, (asset,row), pick if owners else None)
                evidence.append([name,layer,c,r,float(oldscore),float(scores[best]),asset])
        print('TILE_LAYER_DIAGNOSIS',name,'L1/L6 dry sea/blank pixels',
              [(l,int((old_floor & (covers[l]<0)).sum())) for l in GROUND],
              'shore fits',sum(row[0]==name for row in evidence),flush=True)
    return edits,evidence


def signature_row(row, name):
    return [name,row.tobytes()[4:].hex()]


def key_of(row):
    pos=int(row['pos'])
    return (pos&65535,pos>>16,int(row['a']))


def build_edits(p,t,definitions,lakes,h,new,sea,fixed,cliffs):
    editable=tile_allowance(t,fixed)
    plans,evidence=ground_plans(t,definitions,lakes,h,new,sea,fixed,editable)
    consumed=defaultdict(set)
    insert=defaultdict(list)
    for (_,r,c),(owners,(asset,row),idx) in plans.items():
        insert[idx].append((asset,row))
        for i in owners:
            consumed[i].add((r,c))
    replacement={}
    for i, cells in consumed.items():
        require(editable[i], 'Tile crosses a protected or outside footprint')
        y,x,w,k=map(int,(t[3][i],t[4][i],t[5][i],t[6][i]))
        names=[]
        if w==1:
            require((y,x) in cells, 'Missing ground cell')
        else:
            names=split(name_of(t,i), t[2][i], cells, y,x,w,definitions)
        r=[]
        for asset,q,yi,xi,w,k in names:
            cull(q,new,yi,xi,w,k)
            r.append((asset,q))
        replacement[i]=r+insert[i]
    for i in cliffs:
        require(editable[i], f'Cliff selected outside permitted area: {i}')
        replacement[i]=[]
    # Widen culling only for records whose full draw footprint is in-bounds
    # and clear of the island protect and city pads. It is part of the delta.
    near=np.zeros(h.shape,bool)
    yy0,yy1,xx0,xx1=pixels(LOOK)
    look=crop(LOOK)
    near[look]=ndi.maximum_filter(new[look]!=h[look],size=21)
    for i in np.flatnonzero(editable & contains(t,near)):
        if i in replacement:
            continue
        q=t[2][i].copy()
        y,x,w,k=map(int,(t[3][i],t[4][i],t[5][i],t[6][i]))
        cull(q,new,y,x,w,k)
        if q.tobytes()!=t[2][i].tobytes():
            replacement[int(i)]=[(name_of(t,i),q)]

    rows=[]
    for i, result in sorted(replacement.items()):
        q=t[2][i]
        rows.append({'key':key_of(q),'before':signature_row(q,name_of(t,i)),
                     'after':[{'key':key_of(new),'record':signature_row(new,name)} for name,new in result]})
    additions=[{'key':key_of(row),'record':signature_row(row,name)} for name,row in insert[None]]
    print('TILE_DELTA',len(rows),'position/layer keyed edits',len(additions),'tail additions',
          len(plans),'shore fits',len(cliffs),'L7 removals',flush=True)
    return {'replace_or_remove':rows,'add':additions},evidence


def apply_tiles(raw, edits, definitions):
    names,end,records=parse_tile_list(raw)
    known={n:i for i,n in enumerate(names)}
    extra=[]
    wanted=defaultdict(list)
    for edit in edits['replace_or_remove']:
        wanted[tuple(edit['key'])].append(edit)
    positions=np.array([(y<<16)|x for x,y,l in wanted.keys()],dtype='<u4')
    indices=np.flatnonzero(np.isin(records['pos'],positions))
    applied={}
    for i in indices:
        q=records[i]
        key=key_of(q)
        if key not in wanted:
            continue
        sig=signature_row(q,names[q['s']])
        for j,edit in enumerate(wanted[key]):
            if edit['before']==sig:
                applied[int(i)]=edit['after']
                wanted[key].pop(j)
                break
    require(not any(wanted.values()), 'The base tile records no longer match the keyed edits')

    def pack_changes(items):
        buf=bytearray()
        for item in items:
            asset, payload=item['record']
            if asset not in known:
                require(asset.rsplit('\\',1)[0] in definitions, f'Tile definition unavailable: {asset}')
                known[asset]=len(names)+len(extra)
                extra.append(asset)
            bits=struct.pack('<i',known[asset])+bytes.fromhex(payload)
            require(key_of(np.frombuffer(bits,records.dtype)[0])==tuple(item['key']), 'Tile key mismatch')
            buf.extend(bits)
        return np.frombuffer(buf,records.dtype)

    arrays=[]
    start=0
    for i,items in sorted(applied.items()):
        arrays += [records[start:i],pack_changes(items)]
        start=i+1
    arrays += [records[start:],pack_changes(edits['add'])]
    return make_tile_list(raw,end,len(names),extra,np.concatenate(arrays))
