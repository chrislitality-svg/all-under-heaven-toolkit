"""Projection controls and visual comparison from the existing same-camera captures."""
import json
import csv
from collections import Counter
import numpy as np
from scipy import ndimage as ndi
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from PIL import Image, ImageDraw
from jiangnan_data import *

VIEWS = OUT/'views'
COLOURS = {'height':(255,232,46), 'sea':(30,240,255), 'land':(104,236,109),
           'shore':(255,158,60), 'lakes':(171,133,245),'decal':(254,85,191),'logic':(243,245,247)}

def terrain(box,h,s):
    yy,xx,a,line = region(h,s,box)
    return yy,xx,a.astype('f4')-line, a, line

def ground(t,defs,box):
    c0,c1,r0,r1=box
    y0,x0=2*(880-r1),2*c0
    shape=(2*(r1-r0),2*(c1-c0))
    names,end,rec,fy,fx,ww,hh,fam,path=t
    layers={l:np.full(shape,-1,np.int32) for l in GROUND}
    fullsea={l:np.full(shape,-1,np.int32) for l in GROUND}
    shore={l:np.full(shape,-1,np.int32) for l in GROUND}
    for i in overlap(t,box):
        l=rec['a'][i]
        if l not in layers:
            continue
        y,x,w,h=fy[i]-y0,fx[i]-x0,ww[i],hh[i]
        ya,xa=max(0,y),max(0,x)
        yb,xb=min(shape[0],y+h),min(shape[1],x+w)
        if fam[i]=='sea':
            fullsea[l][ya:yb,xa:xb]=i
            continue
        d=defs.get(path[i])
        assert d, path[i]
        m=np.array(list(d.mask or '1'*(d.width*d.height))) == '1'
        m=m.reshape(d.height,d.width)
        if rec['f'][i]&4:
            m=m[:,::-1]
        m=np.rot90(m,-{16:0,32:1,64:2,128:3}.get(int(rec['f'][i])&~4,0))
        sy,sx=slice(ya-y,yb-y),slice(xa-x,xb-x)
        if not m[sy,sx].any():
            continue
        dest=shore[l] if fam[i].startswith(('sbank','water','lakalp','lake')) else layers[l]
        v=dest[ya:yb,xa:xb]
        v[m[sy,sx]]=i
    return layers, fullsea, shore

def xy_world(x,y,h):
    return np.c_[x/8*SX,(880-y/8)*SY,h*.00014056-.427]

def boundary(m):
    return m & ~ndi.binary_erosion(m, border_value=1)

def contour(mask,yy,xx,height):
    # Midpoint of each horizontal / vertical crossing, in raster pixels.
    iy,ix=np.nonzero(mask[1:,:]!=mask[:-1,:])
    a=xy_world(xx[ix],yy[iy]+.5,(height[iy,ix]+height[iy+1,ix])*.5)
    iy,ix=np.nonzero(mask[:,1:]!=mask[:,:-1])
    b=xy_world(xx[ix]+.5,yy[iy],(height[iy,ix]+height[iy,ix+1])*.5)
    return np.r_[a,b]

def camera0(scene,h):
    c,r=TARGETS[scene]
    z=world([(c-.5,r)],h)[0,2]
    return np.array([622,.75,c*SX+.75,r*SY-19.7,z+19.08,-.05])

def pix(q,cam):
    p,d=project(q,cam)
    return p[(d>1)&np.isfinite(p).all(axis=1)]

def mark(image,q,cam,col,s=1):
    d=ImageDraw.Draw(image,'RGBA')
    for x,y in pix(q,cam):
        if 0<=x<image.width and 0<=y<image.height:
            d.ellipse((x-s,y-s,x+s,y+s),fill=col)

def title(im, caption):
    dr=ImageDraw.Draw(im)
    dr.text((10,9),caption,fill='white',stroke_width=3,stroke_fill='#101721',font_size=17)
    return im

def top(box,src,rs,t,defs,types,version):
    yy,xx,depth,h,line=src
    layers,sea,shore=rs
    sc={l:np.repeat(np.repeat((sea[l]>=0)&(layers[l]<0)&(shore[l]<0),4,0),4,1) for l in GROUND}
    bare={l:np.repeat(np.repeat((layers[l]<0)&(shore[l]<0)&(sea[l]<0),4,0),4,1) for l in GROUND}
    mode=np.where(depth>=0,1,0)
    rgb=np.array([(12,45,74),(206,193,146)],'u1')[mode]
    img=Image.fromarray(rgb).resize((len(xx)*4,len(yy)*4),Image.Resampling.NEAREST)
    rgb2=rgb.copy()
    rgb2[sc[1]&sc[6]&(depth>=0)]=(34,198,220)
    rgb2[(sc[1]^sc[6])&(depth>=0)]=(83,135,215)
    rgb2[bare[1]&bare[6]&(depth>=0)]=(185,116,210)
    for lay in GROUND:
        sh=np.repeat(np.repeat(shore[lay]>=0,4,0),4,1)
        rgb2[sh] = (177,99,43)
    unit=4
    img2=Image.fromarray(rgb2).resize(img.size,Image.Resampling.NEAREST)
    for im in [img,img2]:
        dr=ImageDraw.Draw(im,'RGBA')
        for xx0 in range(box[0]+1,box[1]):
            x=(xx0-box[0])*8*unit
            dr.line((x,0,x,im.height), fill=(20,20,20,55))
            if xx0%2==0:
                dr.text((x+3,1),str(xx0),fill='white',stroke_width=2,stroke_fill='black',font_size=11)
        for rr in range(box[2]+1,box[3]):
            y=(box[3]-rr)*8*unit
            dr.line((0,y,im.width,y),fill=(20,20,20,55))
            if rr%2==0:
                dr.text((1,y+2),str(rr),fill='white',stroke_width=2,stroke_fill='black',font_size=11)
    img3=Image.new('RGB',(2*img.width+6,img.height+34),'#171b20')
    img3.paste(img,(0,34));img3.paste(img2,(img.width+6,34))
    d=ImageDraw.Draw(img3)
    d.text((8,10),f'{version}  |  Height vs water level',fill='white', font_size=14)
    d.text((img.width+14,10),'Cyan = dry sea tile  |  Purple = missing both  |  Brown = custom tile',fill='white',font_size=13)
    return img3

def main():
    p,y=dataset('r9')
    d=parse_database(y.read(y.get(DB_NAME)))[2]
    t=tile_inventory(p,d)
    h,s=[raster(p,n) for n in ('lf_height_map.dds','lf_sea_height_map.dds')]
    types,_,_=logic(p)
    for key in ('pond','mouth','coast'):
        box=BOXES[key]
        src=terrain(box,h,s)
        top(box,src,ground(t,d,box),t,d,types,'r9').save(OUT/f'{key}_top.png')
    box=(1680,1777,308,450)
    yy,xx,depth,a,line=terrain(box,h,s)
    q=contour(depth<0,yy,xx,line)
    for scene in ('kuaiji','wujun','jingkou','mouth'):
        im=frame(scene)
        cam=camera0(scene,h)
        print(scene,cam.tolist())
        mark(im,q,cam,(*COLOURS['height'],205))
        im.save(OUT/f'{scene}_prior.png')

if __name__=='__main__':
    main()
