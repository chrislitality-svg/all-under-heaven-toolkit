# Vendored 11-25 into tools/map11lib from out/codex_tasks/f21_shallow_water/out/preview.py
"""Create comparable map-space previews and depth profiles from the real assets."""
import csv
from math import cos, radians, sin
from PIL import Image, ImageDraw, ImageFont

from measure import BASE, EASTERN, HERE, RETAIL, Retail, SEA_PLANE, Terrain, data_at, ndi, np

INK=(25,37,43)
SECONDARY=(73,91,95)
PAPER=(242,246,244)
FONT='/System/Library/Fonts/Supplemental/Arial.ttf'
BOLD='/System/Library/Fonts/Supplemental/Arial Bold.ttf'
VIEWS={
    'Yangtze estuary':((1688,1742,376,414),EASTERN['yangtze'][1]),
    'Yellow River estuary':((1663,1717,455,493),EASTERN['yellow'][1]),
    'Nile delta':((514,568,187,225),RETAIL['nile'][1]),
}


def font(size,bold=False):
    return ImageFont.truetype(BOLD if bold else FONT,size)


def terrain_preview(terrain,box,top,seed):
    height,raw_plane,depth,water,_,sea_rgb=data_at(terrain,box,top,seed)
    # The Nile has a local elevated river surface as well as the open sea.
    surface=np.where(height>=SEA_PLANE,np.maximum(raw_plane,SEA_PLANE),SEA_PLANE) if top==720 else raw_plane
    depth=surface-height.astype(np.float32)
    is_wet=depth>0
    wave_y,wave_x=np.indices(height.shape,dtype=np.float32)
    z=np.where(is_wet,surface,height).astype(np.float32)
    h=height.astype(np.float32)
    slope_y,slope_x=np.gradient(ndi.gaussian_filter(h,1.25))
    shade=np.clip((slope_y-slope_x)/290,-.42,.37)
    if top==720:
        ground=np.stack([np.interp(h,[6500,10000,21000,40000],a) for a in
                        ([174,191,176,151],[156,168,151,137],[107,120,112,125])],axis=-1)
    else:
        ground=np.stack([np.interp(h,[6500,10000,20000,37500],a) for a in
                        ([130,115,124,158],[144,130,132,156],[94,80,94,142])],axis=-1)
    ground*=1+shade[...,None]
    tex=ndi.gaussian_filter(sea_rgb.astype(np.float32),(2.5,2.5,0))
    shallow=np.clip(1-depth/3900,0,1)**1.85
    sea=np.array([12.,27.,35.])+tex*np.array([.84,1.50,1.68])
    sea+=shallow[...,None]*np.array([28.,51.,50.])*(.34+.66*np.minimum(tex[:,:,1],22)[...,None]/22)
    ripples=(np.sin(wave_x*.68+wave_y*.76)*np.cos(wave_x*.14+wave_y*.19) + .7*np.sin(wave_x*.23-wave_y*.21))
    sea+=ripples[...,None]*2.
    scene=np.where(is_wet[...,None],sea,ground)
    return scene.clip(0,255).astype(np.uint8), z, water


def oblique(rgb,z,angle):
    height,width=z.shape
    theta=radians(angle)
    yy=np.arange(height)[:,None]*sin(theta)-(z-SEA_PLANE)*.001431*cos(theta)
    yy=np.rint(yy).astype(np.int32)+36
    img=np.zeros((int(np.ceil(height*sin(theta)))+52,width,3),np.uint8)
    img[:]=[226,234,232]
    xx=np.arange(width)
    prev=yy[0]
    for i,line in enumerate(yy):
        for gap in range(int(np.max(np.maximum(line-prev,1)))):
            y=prev+gap
            use=(y<line)&(y>=0)&(y<img.shape[0])
            img[y[use],xx[use]]=rgb[max(0,i-1),xx[use]]
        use=(line>=0)&(line<img.shape[0])
        img[line[use],xx[use]]=rgb[i,xx[use]]
        prev=line
    return Image.fromarray(img)


def panels(baseline,candidate,retail,angle):
    panels=[]
    for site,(box,seed) in VIEWS.items():
        versions=[('Retail terrain and tint',retail,720)] if site=='Nile delta' else [
            ('look34r',baseline,880),('look34s',candidate,880)]
        for version,terrain,top in versions:
            if angle:
                x0,x1,y0,y1=box
                pad=7
                wider=(x0,x1,y0-pad,y1+pad)
                rgb,z,_=terrain_preview(terrain,wider,top,seed)
                panel=oblique(rgb,z,angle)
                scale=sin(radians(angle))*8
                first=36+round(pad*scale)
                panel=panel.crop((0,first,panel.width,first+round((y1-y0)*scale)))
            else:
                rgb,_,_=terrain_preview(terrain,box,top,seed)
                panel=Image.fromarray(rgb)
            panels.append((site,version,panel))
    return panels


def comparison(baseline,candidate,retail,angle,output):
    images=panels(baseline,candidate,retail,angle)
    view='52° oblique' if angle else 'Overhead'
    width,height=images[0][2].size
    gap,margin=20,28
    img=Image.new('RGB',(margin*2+width*3+gap*2,136+(height+48)*2),PAPER)
    d=ImageDraw.Draw(img)
    d.text((margin,20),f'Coastal shallows · {view}',font=font(30,True),fill=INK)
    d.text((margin,62),'Same 54 × 38 hex window and horizontal scale in all panels. The colours model source tint and depth.',
           font=font(15),fill=SECONDARY)
    for idx,(site,label,im) in zip((0,3,1,4,2),images):
        x=margin+(idx%3)*(width+gap)
        y=101+(idx//3)*(height+48)
        d.text((x,y),site,font=font(17,True),fill=INK)
        d.text((x,y+23),label,font=font(13),fill=SECONDARY)
        img.paste(im,(x,y+42))
        h=8 if angle else 0
        d.line((x+width-96,y+height+29-h,x+width-16,y+height+29-h),fill='white',width=2)
        d.text((x+width-96,y+height+11-h),'10 hex',font=font(12,True),fill='white',stroke_width=1,stroke_fill=INK)
    x=margin+2*(width+gap)
    y=113+height+48
    d.text((x,y),'Retail Nile at the same scale',font=font(17,True),fill=INK)
    text=(('Camera is 52° above the horizon in the oblique view.' if angle else
           'Rows run east–west. The top edge is north.'),
          'The preview models the bed, surface and tint.',
          'The game adds its own light, reflections and waves.')
    for i,line in enumerate(text):
        d.text((x,y+34+i*26),line,font=font(15),fill=SECONDARY)
    img.save(output)


def profiles(output):
    with (HERE/'depth_profiles.csv').open() as f:
        records=list(csv.DictReader(f))
    titles={'nile':'Nile delta','danube':'Danube delta','venice':'Venice Lagoon','yangtze':'Yangtze estuary',
            'yellow':'Yellow River estuary','bohai':'Bohai Bay','hangzhou':'Hangzhou Bay','korea':'West coast of Korea'}
    shades={'retail':(86,98,107),'look34r':(144,97,51),'look34s':(22,113,126)}
    img=Image.new('RGB',(1320,700),PAPER)
    d=ImageDraw.Draw(img)
    d.text((30,22),'Depth below the sea surface',font=font(30,True),fill=INK)
    d.text((30,60),'Median depth by distance to the shore. Dotted line marks the 2,000-unit shallow-water threshold.',font=font(16),fill=SECONDARY)
    for i,(key,name) in enumerate(titles.items()):
        ox,oy=45+(i%4)*321,137+(i//4)*254
        w,h=251,170
        d.text((ox,oy-31),name,font=font(17,True),fill=INK)
        for dep in (0,2000,4000,6000):
            y=oy+h-(dep/6700)*h
            if dep==2000:
                for x in range(ox,ox+w,7):
                    d.line((x,y,x+3,y),fill=(147,161,161),width=1)
            else:
                d.line((ox,y,ox+w,y),fill=(213,225,223),width=1)
            d.text((ox-34,y-8),str(dep),font=font(11),fill=SECONDARY)
        for dist in (0,2,4,6,8,10):
            d.text((ox+w*dist/10,oy+h+5),str(dist),font=font(11),fill=SECONDARY)
        for version,color in shades.items():
            data=[]
            for r in records:
                if r['version']==version and r['site']==key and int(float(r['d1_hex']))<=10 and r['depth_p50']!='nan':
                    x=(float(r['d0_hex'])+float(r['d1_hex']))/2
                    y=float(r['depth_p50'])
                    data.append((ox+w*x/10,oy+h-h*y/6700))
            if data:
                d.line(data,fill=color,width=3)
                for x,y in data:
                    d.ellipse((x-2,y-2,x+2,y+2),fill=color)
        d.text((ox,oy+h+25),'Distance from waterline (hex)',font=font(12),fill=SECONDARY)
    for i,(label,color) in enumerate(shades.items()):
        x=35+i*140
        d.line((x,673,x+24,673),fill=color,width=4)
        d.text((x+31,663),label,font=font(13,True),fill=INK)
    img.save(output)


if __name__=='__main__':
    b,a,r=Terrain(BASE),Terrain(HERE/'v12_look34s'),Retail()
    comparison(b,a,r,0,HERE/'coastal_overhead.png')
    comparison(b,a,r,52,HERE/'coastal_52deg.png')
    profiles(HERE/'depth_profiles.png')
