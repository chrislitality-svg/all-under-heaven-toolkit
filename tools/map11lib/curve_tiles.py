# Vendored 11-25 into tools/map11lib from out/codex_tasks/f24_lake_curve/out/curve_tiles.py
"""One-lake pilot: native alpha masks over the existing sea ground."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[1])  # repo root
import argparse
import csv
import io
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np
from PIL import Image,ImageDraw,ImageFont
from scipy.interpolate import PchipInterpolator

HERE=Path(_AUH_ROOT + '/out/codex_tasks/f24_lake_curve/out')
LIB = Path(__file__).resolve().parent
ROOT=HERE.parents[3]
F24=HERE.parents[1]/"f24_shore_aa/out"
M3=HERE.parents[1]/"m3_lake_alpha_decal/out"
sys.path[:0]=[str(LIB),str(ROOT/"out/build/east_geo_r6/normals")]
from shoreline import BASE,BASE_SHA,TILE as LIST, Terrain,X,digest,protect,tree_guard,trees_xy
from terrain_34u import cover,native_water
from verify_pack import road_payload,sha_payload
from finish_pack import write_pack
from build_alpha_lakes import ALPHA,DB_NAME,FLAGS,GAME,Pack,TILE,make_tile_list,parse_database,parse_tile_list,pstr,u32
from pack import build_pack
from bc3 import encode_image

Y="zz_xiyu_y_lakes09.pack"
CONTENT=HERE/"v12_look34u_lake_curve1"
BOTH_CONTENT=HERE/"v12_look34u_lake_curve2"
FAMILY="sbank24"
BOX=(1706,1718,373,386)
NORTH=(381.0,380.5,380.0,379.5,379.0)
SOUTH=(378.5,378.0,377.5)
K=64
RECEIPT=HERE/"curve.csv"
GLM=ROOT/"out/glm_stage/f24_cj_lake_curve_1119/out/curve.csv"
FONT="/System/Library/Fonts/Supplemental/Arial Unicode.ttf"


def load_profile(path):
    with path.open(newline="",encoding="utf-8-sig") as f:
        reader=csv.DictReader(f)
        assert reader.fieldnames==["row","water_width"]
        rows=list(reader)
    assert tuple(float(row["row"]) for row in rows)==NORTH
    width=np.array([float(row["water_width"]) for row in rows])
    assert width[0]==width[-1]==0
    assert np.all((.45<=width[1:4])&(width[1:4]<=.95))
    assert width[2]>max(width[1],width[3])
    return PchipInterpolator(NORTH[::-1],1713.0+width[::-1]/2)


def shore_cells(t, base_layer):
    lower,upper=(cover(t,BOX,k) for k in (1,6))
    wet,_=native_water(t,BOX)
    take=protect(t,BOX)|tree_guard(t,BOX,trees_xy(t,HERE))
    lookup={}
    for r in NORTH[:-1]+SOUTH:
        gy=round((BOX[3]-r)*2)
        seas=(upper[gy]>=0)&(t.family[np.maximum(upper[gy],0)]=="sea")
        gx=int(np.flatnonzero(seas)[-1])
        assert t.family[lower[gy,gx]]=="sea"
        assert t.size[lower[gy,gx]]==t.size[upper[gy,gx]]==1
        c=BOX[0]+gx/2
        assert c==1713.0 if r in NORTH else c==1712.0-(378.5-r)
        x,y=4*gx,4*gy
        assert not take[y:y+4,x:x+4].any()
        assert wet[y-4:y+8,x-4:x+8].all()
        indices=np.flatnonzero((t.cols==round(2*c))&(t.rows==round((880-r)*2))&
                               (t.records["a"]==6)&(t.family=="sea")&(t.size==1))
        assert len(indices)==2 and int(upper[gy,gx]) in indices
        slot=upper[gy,gx+1]
        assert slot>=0 and t.family[slot]!="sea"
        family=t.family[slot]
        layers=[(indices,str(family),6)]
        if base_layer:
            base_index=int(lower[gy,gx])
            neighbor=int(lower[gy,gx+1])
            x2,y2=round(2*c),round((880-r)*2)
            base=np.flatnonzero((t.cols==x2)&(t.rows==y2)&(t.records["a"]==1)&
                               (t.family=="sea")&(t.size==1))
            assert tuple(base)==(base_index,) and neighbor>=0 and t.family[neighbor]!="sea"
            layers.append((base,str(t.family[neighbor]),1))
        lookup[(c,r)]=layers
    return lookup


def shore_line(r,profile):
    """Match the unedited east edge at each end of the two test segments."""
    north=profile(np.clip(r,379,381))
    south=1712.5-(378.5-np.clip(r,377,378.5))
    between=np.where(r>378.5,1713.,south)
    return np.where(r>=379,north,between)


def mask_for(c,r,profile):
    axis=(np.arange(3*K)+.5)/K-1.
    x=c+axis/2
    y=r-axis/2
    east=shore_line(y,profile)
    # 0.045 hex of feathering inside the native mask texture.
    return np.rint(np.clip(.5+(x[None,:]-east[:,None])/.045,0,1)*255).astype("u1")


def mask_dds(world,rotation,header):
    shape=struct.unpack_from("<II",header,12)
    assert header[84:88]==b"DXT5" and shape==(K*3,K*3)
    data=np.rot90(world,FLAGS[rotation])[::-1]
    blocks=[]
    for _ in range(u32(header,28)):
        blocks.append(encode_image(np.repeat(data[:,:,None],4,axis=2)).tobytes())
        h,w=data.shape
        data=np.asarray(Image.fromarray(data).resize((max(1,w//2),max(1,h//2)),Image.Resampling.BOX))
    return header+b"".join(blocks)


def alpha_mask(raw):
    h,w=struct.unpack_from("<II",raw,12)
    end=128
    for _ in range(u32(raw,28)):
        end+=((w+3)//4)*((h+3)//4)*16
        w,h=max(1,w//2),max(1,h//2)
    assert len(raw)==end
    with Image.open(io.BytesIO(raw)) as im:
        return np.array(im.convert("RGBA"))[:,:,3]


def new_def(donor,asset,alpha):
    return (donor.raw[:2]+pstr(asset)+pstr(FAMILY)+pstr(donor.mask)+
            donor.raw[donor.mask_end:donor.mask_end+22]+pstr(alpha)+donor.raw[donor.alpha_end:])


def build(t,profile,cells,destination,base_layer):
    retail=Pack(GAME/"tiles.pack")
    textures=Pack(GAME/"terrain2.pack")
    lakes=Pack(BASE/Y)
    raw_db=lakes.read(lakes.get(DB_NAME))
    count,materials,defs=parse_database(raw_db)
    alpha_head=textures.read(textures.get(ALPHA+"1x1_frizzle.dds"))[:128]
    original=t.payload(LIST)
    names,end,records=parse_tile_list(original)
    assert names==t.names and np.array_equal(t.records,records)
    records=records.copy()
    extra_paths=[]
    new_defs=[]
    assets={}
    proof=[]
    for (c,r),layers in cells.items():
        world_mask=mask_for(c,r,profile)
        portion=int((world_mask[K:2*K,K:2*K]>=128).sum())
        assert 0<portion<K*K
        for indices,family,layer in layers:
            source=TILE+family+"\\1x1"
            donor=defs[source]
            assert (donor.width,donor.height)==(1,1)
            for rot in sorted(set(int(records["f"][ix]) for ix in indices)):
                tag=f"1x1_c{round(c*2)}_r{round((880-r)*2)}_f{rot}"
                if base_layer:
                    tag+=f"_a{layer}"
                key=TILE+FAMILY+"\\"+tag
                alpha=ALPHA+FAMILY+"_"+tag+".dds"
                new_defs.append(new_def(donor,key,alpha))
                raw_mask=mask_dds(world_mask,rot,alpha_head)
                decoded=np.rot90(alpha_mask(raw_mask)[::-1],-FLAGS[rot])
                assert np.mean((decoded>=128)==(world_mask>=128))>.995
                assets[alpha]=raw_mask
                for leaf in ("hf_height_map.data","mesh.rigid_model_v2"):
                    entry=retail.get(source+"\\aa\\"+leaf)
                    assert entry and entry["size"]>0
                    assets[key+"\\aa\\"+leaf]=retail.read(entry)
                keep=indices[records["f"][indices]==rot]
                assert len(keep)>0
                records["s"][keep]=len(names)+len(extra_paths)
                extra_paths.append(key+"\\aa")
                proof.append((c,r,layer,family,rot,tuple(int(i) for i in keep),portion))
    updated=bytearray(raw_db)
    struct.pack_into("<I",updated,count,len(defs)+len(new_defs))
    updated.extend(b"".join(new_defs))
    destination.mkdir()
    write_pack(t.pack,destination/X,{LIST:make_tile_list(original,end,len(names),extra_paths,records)})
    y_entries=[(e["name"],bytes(updated) if e["name"]==DB_NAME else lakes.read(e),e["ts"])
               for e in lakes.entries]
    y_entries.extend((name,data,0) for name,data in assets.items())
    assert len(y_entries)==len({e[0] for e in y_entries})
    build_pack(destination/Y,y_entries,bitmask=lakes.bitmask,timestamp=lakes.ts)
    for pack in sorted(BASE.glob("*.pack")):
        if pack.name not in (X,Y):
            subprocess.run(["cp","-c","-p",str(pack),str(destination/pack.name)],check=True)
    return proof


def verify(t,cells,destination,base_layer):
    after=Terrain(destination)
    a,b=t.pack,after.pack
    assert a.coherent and b.coherent
    assert [(e["name"],e["ts"]) for e in a.entries]==[(e["name"],e["ts"]) for e in b.entries]
    assert (a.bitmask,a.unk_a,a.unk_b,a.ts)==(b.bitmask,b.unk_a,b.unk_b,b.ts)
    changed=[x["name"] for x,y in zip(a.entries,b.entries) if sha_payload(a,x)!=sha_payload(b,y)]
    assert changed==[LIST]
    indices=np.sort(np.concatenate([member[0] for layers in cells.values() for member in layers]))
    assert np.array_equal(np.flatnonzero(t.records!=after.records),indices)
    fields=["pos","f","a","b","hmin","hmax"]
    assert np.array_equal(t.records[fields],after.records[fields])
    assert all(after.family[i]==FAMILY for i in indices)
    assert len(indices)==(21 if base_layer else 14)
    assert t.names==after.names[:len(t.names)]
    assert sorted(p.name for p in BASE.glob("*.pack"))==sorted(p.name for p in destination.glob("*.pack"))
    assert all(digest(BASE/p.name)==digest(p) for p in destination.glob("*.pack") if p.name not in (X,Y))

    old,new=(Pack(d/Y) for d in (BASE,destination))
    assert old.coherent and new.coherent
    assert (old.bitmask,old.unk_a,old.unk_b,old.ts)==(new.bitmask,new.unk_a,new.unk_b,new.ts)
    assert [(e["name"],e["ts"]) for e in old.entries]==[(e["name"],e["ts"]) for e in new.entries[:len(old.entries)]]
    changed_y=[x["name"] for x,y in zip(old.entries,new.entries) if sha_payload(old,x)!=sha_payload(new,y)]
    assert changed_y==[DB_NAME]
    old_db=old.read(old.get(DB_NAME))
    new_db=new.read(new.get(DB_NAME))
    n_old,m_old,d_old=parse_database(old_db)
    n_new,m_new,d_new=parse_database(new_db)
    assert n_old==n_new and m_old==m_new
    assert old_db[:n_old]==new_db[:n_new]
    assert old_db[n_old+4:]==new_db[n_new+4:len(old_db)]
    assert all(d_old[k].raw==d_new[k].raw for k in d_old)
    extras=set(d_new)-set(d_old)
    assets=set()
    for key in extras:
        tile=d_new[key]
        assert tile.family==FAMILY and (tile.width,tile.height)==(1,1)
        alpha=tile.alpha
        # Confirm coverage, all mips and both native mesh dependencies from the shipped pack.
        pixels=alpha_mask(new.read(new.get(alpha)))
        assert pixels.min()==0 and pixels.max()==255
        for leaf in ("hf_height_map.data","mesh.rigid_model_v2"):
            assets.add(key+"\\aa\\"+leaf)
        assets.add(alpha)
    assert assets=={e["name"] for e in new.entries[len(old.entries):]}
    assert {after.names[after.records["s"][i]][:-3] for i in indices}==extras
    road_payload(t,after)
    print("MASK_ASSET_PASS",len(extras),"definitions",len(assets),"asset entries")
    print("CURVE_PACK_SCOPE_PASS",len(indices),"scoped ground records","original lake definitions intact", len(d_old))
    print("LAKE_CURVE_PAYLOAD_PASS",digest(destination/X),digest(destination/Y))


def preview(cells,profile,path):
    top,bottom,left,right=381.35,377.05,1709.75,1714.00
    shape=(340,344)
    y=np.linspace(top,bottom,shape[0])
    x=np.linspace(left,right,shape[1])
    right_edges=np.where(y>=379.00,1713.5,1712.5-.5*np.floor((378.5-y)/.5))
    right_edges[(y>378.5)&(y<379)]=1713.
    right_edges[y>381]=1713.
    changed_mask=np.zeros(shape,bool)
    for c,r in cells:
        changed_mask|=((y<=r)&(y>r-.5))[:,None]&((x>=c)&(x<c+.5))[None,:]
    old=x[None,:]<right_edges[:,None]
    new=np.where(changed_mask,x[None,:]<shore_line(y,profile)[:,None],old)
    im=Image.new("RGB",(730,448),"#17282d")
    d=ImageDraw.Draw(im)
    d.text((16,12),"長江口前景湖東岸｜地表遮罩示意",font=ImageFont.truetype(FONT,24),fill="#ebe6d9")
    d.text((16,45),"藍色保留水面。兩段試片沿同一條原岸線收圓。",font=ImageFont.truetype(FONT,16),fill="#ebe6d9")
    for i,(show,label) in enumerate(((old,"現有地表方格"),(new,"半格內曲線"))):
        xx=16+i*356
        d.text((xx,75),label,font=ImageFont.truetype(FONT,17),fill="#ebe6d9")
        pal=np.where(show[...,None],[28,107,134],[167,157,101]).astype("u1")
        im.paste(Image.fromarray(pal),(xx,98))
    im.save(path)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--preview",required=True,type=Path)
    p.add_argument("--base-layer",action="store_true")
    args=p.parse_args()
    destination=BOTH_CONTENT if args.base_layer else CONTENT
    assert not destination.exists()
    if not args.base_layer:
        assert not RECEIPT.exists()
        RECEIPT.write_bytes(GLM.read_bytes())
    t=Terrain(BASE)
    assert digest(t.path)==BASE_SHA
    profile=load_profile(RECEIPT)
    cells=shore_cells(t,args.base_layer)
    proof=build(t,profile,cells,destination,args.base_layer)
    verify(t,cells,destination,args.base_layer)
    for row in proof:
        print("CURVE_TILE",row)
    # Accounting from the horizontal contour: whole retaining sea cells are unchanged.
    sample=np.array([mask_for(c,r,profile)[K:2*K,K:2*K] for c,r in cells])
    changed=float(np.count_nonzero(sample>=128)/K**2)
    assert 2.0<changed<5.0
    component=3152/16
    print("VISIBLE_WATER_BUDGET",round(changed,3),"half-hex area trimmed",round(changed/component*100,2),"percent of lake ground")
    preview(cells,profile,args.preview)


if __name__=="__main__":
    main()
