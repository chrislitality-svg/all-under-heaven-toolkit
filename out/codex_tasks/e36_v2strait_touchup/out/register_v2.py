"""Register the three existing 101V2 captures against the packed coastline."""
import json
import os
from pathlib import Path
import sys

R = Path(os.environ['R']).resolve()
OUT = Path(__file__).resolve().parent
TASKS = R/'out/codex_tasks'
W = R/'out/build/east_geo_r6/w23'
BASE = W/'content/p11_101V2'
for path in (R/'pytools', R/'tools', R/'tools/map11lib',
             *(TASKS/t/'out' for t in ('e33b_strait_user_marks','e31_strait_coasts','e32_frag_audit'))):
    sys.path.append(str(path))

import numpy as np
from scipy import ndimage as ndi
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from PIL import Image, ImageDraw
import strait as coast
from evidence import cover
from frag_gate import SurveyMap, setup

SCENE = (1800, 1948, 356, 475)
CAPS = W.parent/'w21/caps'
TARGETS = {'isl_tsushima_town': (1228.7795410156,329.19921875),
           'strait_tsukushi': (1235.4576416016,316.09292602539),
           'strait_eastbay': (1262.1702880859,323.80252075195)}
TRACES = {
    'isl_tsushima_town': [
        [(601,710),(598,694),(611,675),(626,666),(641,651),(665,640),(693,641),(716,645),(742,656),(771,659),(810,650),(829,632),(846,610),(849,598),(873,593)],
        [(1026,322),(1044,318),(1076,315),(1097,296),(1117,291),(1119,280),(1150,273),(1173,279)],
        [(1013,459),(1002,449),(994,438),(997,429),(1010,421),(1025,423),(1030,415),(1021,408),(1047,404),(1058,392),(1063,376),(1058,359),(1048,345),(1033,333)],
        [(88,405),(118,383),(143,367),(163,358),(191,350),(219,340),(235,339),(204,331),(187,323),(184,306),(202,289),(229,278),(254,266),(287,258),(316,252),(333,238)],
        [(993,482),(1007,506),(1019,529),(1030,556),(1057,581),(1074,600),(1103,619),(1148,631),(1188,628),(1224,640)],
    ],
    'strait_tsukushi': [
        [(331,513),(345,486),(368,462),(408,434),(421,431),(441,414),(453,411),(461,425),(480,431),(488,456),(501,479),(472,502),(443,511),(411,526),(375,549),(348,538)],
        [(553,680),(543,646),(551,608),(574,583),(590,592),(607,598),(626,578),(633,595),(645,618),(674,608),(690,582),(720,614),(727,637),(707,675)],
        [(815,609),(806,630),(814,651),(806,681),(798,646),(793,602),(786,575)],
        [(649,445),(650,434),(672,427),(700,416),(721,420),(739,434),(748,452),(768,466),(793,487),(808,516),(819,543)],
        [(853,234),(849,226),(870,223),(890,225),(913,214),(936,203),(963,200),(994,203),(1028,194),(1052,182)],
        [(839,307),(811,305),(786,311),(781,306),(791,298),(797,286),(819,280),(837,267),(853,262),(861,248)],
    ],
    'strait_eastbay': [
        [(324,392),(340,379),(366,367),(389,352),(413,350),(436,338),(468,330),(493,316),(512,296),(519,277),(548,271),(572,267),(600,255),(626,259),(650,244),(681,238)],
        [(299,426),(285,452),(300,463),(284,477),(292,489),(318,495),(354,490),(380,479),(392,467),(412,495),(440,524),(460,554),(482,574),(501,592),(518,616),(546,625),(565,594),(573,570)],
        [(837,558),(854,553),(872,538),(890,547),(919,556),(939,570),(969,602),(991,618),(1007,634),(1042,653),(1085,658),(1110,652),(1118,638),(1106,616),(1091,591),(1076,571),(1062,554)],
        [(1040,365),(1047,375),(1064,393),(1090,412),(1115,419),(1151,432),(1170,452),(1201,466),(1230,475),(1260,481)],
        [(711,364),(727,350),(760,339),(792,335),(818,350),(822,377),(809,398),(799,419),(774,422),(745,417),(714,398)],
    ],
}
POINTS = {
    'isl_tsushima_town': [(959,414),(995,478),(1029,520),(1050,487),(1084,497),(1113,490),(1135,484),(1190,487)],
    'strait_tsukushi': [(740,466),(779,551),(591,540),(640,511),(775,274)],
    'strait_eastbay': [(367,344),(376,400),(410,394),(438,392),(480,398),(774,398),(785,390),(872,330),(1050,380),(1141,430),(1198,465)],
}

def capture(name):
    return Image.open(CAPS/f'm8d_v2strait_{name}_c_h0_ours.png').convert('RGB')

def fit(src):
    _, x, depth, _, level = src
    y = src[0]
    world = coast.contour(depth < 0, y, x, level)
    previous = TASKS/'e33b_strait_user_marks/out/camera.json'
    first = np.array(json.loads(previous.read_text())['camera'])
    priors = []
    for name, (x, y) in TARGETS.items():
        prior = first.copy()
        prior[2:4] += (x-TARGETS['isl_tsushima_town'][0], y-TARGETS['isl_tsushima_town'][1])
        priors.append(prior)
    def interpolate(traces):
        return np.concatenate([np.concatenate([
            np.linspace(a,b,max(2,int(np.linalg.norm(np.subtract(b,a))/4)))
            for a,b in zip(trace,trace[1:])]) for trace in traces])
    traces = [interpolate(TRACES[k]) for k in TARGETS]
    def build(delta, prior):
        cam = prior.copy()
        cam += delta
        return cam
    def residual(cam, points):
        screen, dist = coast.project(world,cam)
        screen=screen[(dist>1)&(screen[:,0]>-40)&(screen[:,0]<1320)&(screen[:,1]>140)&(screen[:,1]<750)]
        _, i = cKDTree(screen).query(points)
        return screen[i]-points
    def loss(delta):
        return np.concatenate([*(residual(build(delta,prior),p).ravel() for prior,p in zip(priors,traces)),
                               delta*np.array([.12,220,12,5,9,180])])
    limit = np.array([82,.105,2.8,6,6,.05])
    sol = min((least_squares(loss, init, bounds=(-limit,limit), loss='soft_l1', f_scale=4,
                             max_nfev=100, diff_step=1e-5)
               for init in ([0,0,0,0,0,0], [14,.01,-.1,-.7,.3,0],[-14,-.01,.1,.7,-.3,0])),
              key=lambda sol: sol.cost)
    print('CAMERA correction',sol.x,flush=True)
    cams = {name:build(sol.x,p) for name,p in zip(TARGETS,priors)}
    for name,points in zip(TARGETS,traces):
        print(name,'coast median/p90',np.percentile(np.linalg.norm(residual(cams[name],points),axis=1),[50,90]))
    return cams

def rays(cam, px, py, src, raised=None):
    """Return height-grid coordinates of each screen sample's first intersection."""
    yy,xx,depth,raw,level = src
    ground = np.maximum(raw,level) if raised is None else raised
    ground = ground.astype('f4')*np.float32(.00014056)-np.float32(.427)
    f,pitch,cx,cy,cz,yaw = cam.astype('f4')
    u,v = (px.astype('f4')-640)/f,(360-py.astype('f4'))/f
    cp,sp = np.cos(pitch),np.sin(pitch)
    denom = -sp+v*cp
    forward=cp+v*sp
    dx = ((u*np.cos(yaw)+forward*np.sin(yaw))/denom*(8/coast.SX)).ravel()
    dy = ((u*np.sin(yaw)-forward*np.cos(yaw))/denom*(8/coast.SY)).ravel()
    ox,oy=cx*(8/coast.SX)-xx[0],(880-cy/coast.SY)*8-yy[0]
    far = np.full(dx.size, ground.max()+.1, dtype='f4')
    near = np.full_like(far,np.nan)
    pending=np.arange(dx.size)
    with np.errstate(invalid='ignore'):
        for z in np.linspace(ground.max()+.1,ground.min()-.08,100,dtype='f4'):
            if not len(pending):
                break
            x=ox+(z-cz)*dx[pending]
            y=oy+(z-cz)*dy[pending]
            surface=ndi.map_coordinates(ground,[y,x],order=1,mode='constant',cval=-500)
            hit=surface>=z
            near[pending[hit]]=z
            far[pending[~hit]]=z
            pending=pending[~hit]
        valid=np.isfinite(near)
        for _ in range(7):
            z=(near[valid]+far[valid])*.5
            x=ox+(z-cz)*dx[valid]
            y=oy+(z-cz)*dy[valid]
            hit=ndi.map_coordinates(ground,[y,x],order=1,mode='constant',cval=-500)>=z
            near[valid]=np.where(hit,z,near[valid])
            far[valid]=np.where(hit,far[valid],z)
    return oy+(near-cz)*dy,ox+(near-cz)*dx

def survey():
    p, lakes, defs, h, s = coast.inputs(BASE)
    root, game = setup(str(R))
    model = SurveyMap(root,str(BASE),game)
    src = coast.terrain(SCENE,h,s)
    cam = fit(src)
    (OUT/'cameras.json').write_text(json.dumps({k:v.tolist() for k,v in cam.items()},indent=2)+'\n')
    t = coast.tile_inventory(p,defs)
    l,water,_ = cover(t,defs,lakes,SCENE,pitch=1)
    y0,_,x0,_ = coast.pixels(SCENE)
    yy,xx,dep,raw,lev=src
    cont=coast.contour(dep<0,yy,xx,lev)
    dry,n=ndi.label(dep>=0,np.ones((3,3)))
    cnt=np.bincount(dry.ravel())
    dec=np.full(dep.shape,-1,dtype='i4')
    for i in coast.overlap(t,SCENE):
        if t[2]['a'][i]==7:
            y,x,width,height=[int(t[j][i])*4 for j in range(3,7)]
            dec[max(0,y-y0):y+height-y0,max(0,x-x0):x+width-x0]=i
    for name, camera in cam.items():
        frame=capture(name)
        out=frame.copy()
        coast.mark(out,cont,camera,(100,240,232,155),.48)
        draw=ImageDraw.Draw(out,'RGBA')
        for i,(sx,sy) in enumerate(POINTS[name]):
            a,b=rays(camera,np.array([sx]),np.array([sy]),src)
            y,x=int(np.rint(a[0])),int(np.rint(b[0]))
            q,r=(x+x0)/8,880-(y+y0)/8
            # Include nearby small dry components and old decal footprints.
            roi=np.s_[y-7:y+8,x-7:x+8]
            ids=np.unique(dry[roi])
            nearby=[]
            for ident in ids[ids>0]:
                coords=np.argwhere(dry==ident) if cnt[ident]<650 else np.empty((0,2))
                if len(coords):
                    cy,cx=coords.mean(0)
                    nearby.append((round((x0+cx)/8,2),round(880-(y0+cy)/8,2),int(cnt[ident])))
            owners=lambda a: sorted(set((int(k),str(t[7][k])) for k in np.unique(a[roi]) if k>=0))
            logic=[]
            for rr in range(round(r)+1,round(r)-2,-1):
                logic.append(''.join('W' if w else 'L' for w in model.logic[rr,int(q)-1:int(q)+2]))
            print(name,i,(sx,sy),'qr',(round(q,3),round(r,3)),'pixel',(x+x0,y+y0),
                  'depth',int(dep[y,x]),'dry-components',nearby,'logic',logic,
                  'L1',owners(l[1]),'L6',owners(l[6]),'L7',owners(dec),flush=True)
            draw.ellipse((sx-4,sy-4,sx+4,sy+4),outline='white')
            draw.text((sx+5,sy+5),str(i),fill='white',font_size=13,stroke_width=1,stroke_fill='black')
        out.save(OUT/f'.{name}_diagnostic.png')

if __name__ == '__main__':
    survey()
