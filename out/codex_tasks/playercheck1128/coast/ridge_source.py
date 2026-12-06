"""Read the installed original game's mountain placements, height samples and renderable resources."""
from repair_coast import *
from build_alpha_lakes import parse_tile_list,parse_database
from pathlib import Path
import struct,hashlib
GAME=Path.home()/'Library/Application Support/Steam/steamapps/common/Total War Attila/TotalWarAttilaData/data'
VAN=r'terrain\campaigns\main_attila_map'
DB=r'terrain\tiles\campaign\tile_database.bin'
PACKS=['terrain.pack','tiles.pack','terrain2.pack','tiles2.pack','tiles3.pack','tiles4.pack','terrain3.pack']
def get(key):
    for k in PACKS:
        if not (GAME/k).is_file():continue
        p=art.coast.Pack(GAME/k);e=p.get(key)
        if e:
            out=p.read(e);p.fh.close(); return k,out
        p.fh.close()
    raise ValueError(key)
def map_files():
    keys=(VAN+r'\terrain.tile_list',VAN+r'\lf_height_map.dds',DB)
    return [get(k) for k in keys]
def inventory():
    (pn,raw),(ph,hq),(pd,db)=map_files()
    names,end,rows=parse_tile_list(raw); dims=struct.unpack_from('<2I',hq,12); h=np.frombuffer(hq,'<u2',offset=128).reshape(dims)
    defs=parse_database(db)[2]; flags=(rows['f']&(128|32))!=0;x=rows['pos']&65535;y=rows['pos']>>16
    cand=[]
    for i in np.flatnonzero(np.array([('_mountains' in n) and not ('desert' in n or 'snow' in n) for n in names])[rows['s']]):
        n=names[rows[i]['s']]; d=defs[n.rsplit('\\',1)[0]];w,h0=d.width,d.height
        if flags[i]:w,h0=h0,w
        if not(16<=max(w,h0)<=32 and 8<=min(w,h0)<=24):continue
        yy,xx=int(y[i]),int(x[i]);z=h[yy*4:(yy+h0)*4,xx*4:(xx+w)*4].astype('f4')
        if z.shape!=(h0*4,w*4):continue
        mi,q10,q90,mx=np.percentile(z,[0,10,90,100]); rel=mx-q10
        if not (3000<rel<11300) or mi<6800:continue
        p=np.unravel_index(np.argmax(z),z.shape)
        # Prefer small native wooded Mediterranean ridges, wide enough to show irregular crowns.
        if 'mediterranean' not in n:continue
        cand.append(dict(row=int(i),name=n,x=xx,y=yy,w=w,h=h0,f=int(rows[i]['f']),top=[int(p[1]),int(p[0])],pct=[mi,q10,q90,mx]))
    return {k:n for k,n in zip(('placements','height','assets'),(pn,ph,pd))},cand
if __name__=='__main__':
    ns,c=inventory();print(ns,'eligible',len(c))
    by=sorted(c,key=lambda d:(abs(d['pct'][3]-d['pct'][1]-6200)+100*abs(d['w']-18)+50*abs(d['h']-24)))
    print(*by[:15],sep='\n')
