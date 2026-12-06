# Vendored 11-25 into tools/map11lib from out/codex_tasks/f21_shallow_water/out/measure.py
"""Map-space bathymetry and tint measurements from the retail and shipped assets."""
import csv
from pathlib import Path

from probe import BASE, HERE, VAN, Terrain, TX, level0, ndi, np

PIXELS = 8
SEA_PLANE = 6732
SHALLOW = 2000
EDGES = np.array([0,.25,.5,1,1.5,2,3,4,5,6,8,10,12,16])
# Rows for each source are its own south-origin rows. The retail camera rows
# become +160 in the expanded map. The offshore seeds exclude inland water.
RETAIL = {
    'nile': ((518,567,199,235),(550,232)),
    'danube': ((511,553,423,460),(548,444)),
    'venice': ((312,350,413,454),(335,433)),
}
EASTERN = {
    'yangtze': ((1705,1748,381,409),(1735,399)),
    'yellow': ((1672,1710,463,489),(1700,478)),
    'bohai': ((1655,1714,485,520),(1690,499)),
    'hangzhou': ((1710,1750,365,391),(1745,382)),
    'korea': ((1762,1820,434,488),(1777,455)),
}


def ceil_div(a,b):
    return -(-a//b)


def image_box(box, top):
    x0,x1,y0,y1 = box
    return (top-y1)*PIXELS,(top-y0)*PIXELS,x0*PIXELS,x1*PIXELS


def plane(level, pixel_box, scale=2):
    a,b,c,d = pixel_box
    sy = (np.arange(a,b)+.5)/scale-.5
    sx = (np.arange(c,d)+.5)/scale-.5
    iy = max(0,int(np.floor(sy[0])))
    ix = max(0,int(np.floor(sx[0])))
    data = level[iy:int(np.ceil(sy[-1]))+1,ix:int(np.ceil(sx[-1]))+1].astype(np.float32)
    return ndi.map_coordinates(data,(sy[:,None]-iy+np.zeros_like(sx),sx[None,:]-ix+np.zeros_like(sy[:,None])),
                               order=1,mode='nearest')*4


class Retail:
    def __init__(self):
        self.height = level0(VAN/'lf_height_map.dds')
        self.surface = [level0(VAN/'lf_sea_height_map.dds')]
        self.colour = level0(VAN/'lf_sea_colour.dds','<u4')
        _,_,self.names,self.records = read_retail_tiles()


def read_retail_tiles():
    from water_grid import T
    return T.read_tile_list(VAN/'terrain.tile_list')


def colour_for(terrain):
    if isinstance(terrain,Retail):
        return terrain.colour
    member = terrain.pack.get(TX+'lf_sea_colour.dds')
    return level0(terrain.path,'<u4',member['offset'])


def data_at(terrain,box,top,seed,halo=18):
    x0,x1,y0,y1 = box
    expanded = x0-halo,x1+halo,y0-halo,y1+halo
    pix = image_box(expanded,top)
    a,b,c,d = pix
    height = terrain.height[a:b,c:d]
    local_plane = plane(terrain.surface[0],pix)
    water_plane = SEA_PLANE if top == 720 else local_plane
    depth = water_plane-height.astype(np.float32)
    wet = depth>0
    labs,_ = ndi.label(wet)
    row,col = (top-seed[1])*8-a-4,seed[0]*8-c+4
    if not wet[row,col]:
        iy,ix = np.nonzero(wet[max(0,row-48):row+49,max(0,col-48):col+49])
        iy += max(0,row-48)
        ix += max(0,col-48)
        k = np.argmin((iy-row)**2+(ix-col)**2)
        row,col = iy[k],ix[k]
        print('seed snapped',box,seed, ((ix[k]+c)/8,top-(iy[k]+a)/8))
    ocean = labs==labs[row,col]
    # All dry boundaries are counted. Inland pools do not become sample water.
    distance = (ndi.distance_transform_edt(wet)-.5)/8
    distance[~ocean] = 0
    interior = slice(halo*8,-halo*8)
    rgb = colour_for(terrain).view('u1').reshape(*colour_for(terrain).shape,4)
    rgb = rgb[a//8:b//8,c//8:d//8,2::-1].repeat(8,0).repeat(8,1)
    return tuple(ar[interior,interior] for ar in (height,local_plane,depth,ocean,distance,rgb))


def footprints(terrain,box,top):
    from water_grid import T
    py0,py1,px0,px1 = image_box(box,top)
    rows,cols = T.rc(terrain.records)
    y0,y1,x0,x1 = py0//4,py1//4,px0//4,px1//4
    family = np.array([T.folder(name) for name in terrain.names])[terrain.records['s']]
    k = np.array([T.tile_size(name) or 1 for name in terrain.names])[terrain.records['s']]
    overlap = (cols<x1)&(rows<y1)&(cols+k>x0)&(rows+k>y0)
    masks=[]
    for keep in ((family=='sea_coast')&(terrain.records['a']==7),
                 (family=='sea')&(terrain.records['a']==3),
                 (family=='sea')&np.isin(terrain.records['a'],[1,6]),
                 (family=='river_mouth')&(terrain.records['a']==7)):
        mask = np.zeros((y1-y0,x1-x0),bool)
        idx=np.flatnonzero(keep&overlap)
        for i in idx:
            y,x=rows[i]-y0,cols[i]-x0
            mask[max(0,y):y+k[i],max(0,x):x+k[i]]=True
        masks.append((len(idx),mask.repeat(4,0).repeat(4,1)))
    return masks


def measure(terrain,label,sites,main,summary):
    top = 720 if label == 'retail' else 880
    for name,(box,seed) in sites.items():
        _,water_plane,depth,ocean,dist,rgb = data_at(terrain,box,top,seed)
        medians=[]
        rows=[]
        for lo,hi in zip(EDGES[:-1],EDGES[1:]):
            mask=ocean&(dist>=lo)&(dist<hi)
            values=depth[mask]
            pct=np.percentile(values,[25,50,75]) if len(values) else np.full(3,np.nan)
            medians.append(pct[1])
            colors=rgb[mask].mean(0) if len(values) else np.full(3,np.nan)
            rows.append([label,name,lo,hi,len(values),*pct.round(1),*colors.round(2),
                         round(float((values<=SHALLOW).mean()),4) if len(values) else ''])
        main.writerows(rows)
        midpoint=(EDGES[1:]+EDGES[:-1])/2
        valid=np.isfinite(medians)
        running=np.maximum.accumulate(np.array(medians)[valid])
        x=midpoint[valid]
        width=float(np.interp(SHALLOW,np.r_[0,running],np.r_[0,x]))
        if SHALLOW>running[-1]:
            marker='>'
        else:
            marker=''
        shore=ocean&(dist<.5)
        rim=ocean&(dist<2)
        cover=[]
        for n, mask in footprints(terrain,box,top):
            cover.extend([n,round(float(mask[rim].mean())*100,2)])
        summary.writerow([label,name,*box,int(shore.sum()),marker+f'{width:.2f}',
                          *[round(v) if np.isfinite(v) else '' for v in medians],
                          round(float((water_plane[ocean]<SEA_PLANE).mean())*100,2),*cover])


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--candidate',type=Path)
    args=parser.parse_args()
    with (HERE/'depth_profiles.csv').open('w',newline='') as p,(HERE/'site_summary.csv').open('w',newline='') as q:
        profiles=csv.writer(p)
        summary=csv.writer(q)
        profiles.writerow(['version','site','d0_hex','d1_hex','water_px','depth_p25','depth_p50','depth_p75','sea_R_mean','sea_G_mean','sea_B_mean','shallow_share'])
        summary.writerow(['version','site','x0','x1','south_row0','south_row1','rim_first_half_hex_px','width_depth_2000_hex',
                          *[f'depth_p50_{a:g}-{b:g}hex' for a,b in zip(EDGES[:-1],EDGES[1:])],
                          'raw_sea_plane_below_6732_pct','coast_decal_count','coast_decal_rim_pct','sea_L3_count',
                          'sea_L3_rim_pct','sea_L1L6_count','sea_L1L6_rim_pct','mouth_decal_count','mouth_decal_rim_pct'])
        measure(Retail(),'retail',RETAIL,profiles,summary)
        measure(Terrain(BASE),'look34r',EASTERN,profiles,summary)
        if args.candidate:
            measure(Terrain(args.candidate),'look34s',EASTERN,profiles,summary)


if __name__=='__main__':
    main()
