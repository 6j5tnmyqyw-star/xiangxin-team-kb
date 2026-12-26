"""Place three supplied artworks onto the registered 95028 flat template."""
from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps
import pymupdf

SKILL = Path(__file__).resolve().parents[1]


def read_art(path):
    if path.suffix.lower() == ".pdf":
        with pymupdf.open(path) as doc:
            if len(doc) != 1:
                raise ValueError(f"Artwork PDF must contain one page: {path}")
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2.2, 2.2), alpha=False)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    with Image.open(path) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def sample(image, u, v):
    """Bilinear texture sampling, including reversed strip direction."""
    tx = np.clip(u, 0, 1)*(image.shape[1]-1)
    ty = np.clip(v, 0, 1)*(image.shape[0]-1)
    ix, iy = tx.astype(int), ty.astype(int)
    jx, jy = np.minimum(ix+1, image.shape[1]-1), np.minimum(iy+1, image.shape[0]-1)
    fx, fy = (tx-ix)[:,None], (ty-iy)[:,None]
    top = image[iy,ix]*(1-fx) + image[iy,jx]*fx
    bottom = image[jy,ix]*(1-fx) + image[jy,jx]*fx
    return top*(1-fy) + bottom*fy


def cylinder_front(texture, u, row, zone, u_span, v_span, width, v_limit):
    """Fit the focal grouping uniformly and extend the cylinder's ends."""
    y = zone
    top, bottom = v_span
    scale = width/((u_span[1]-u_span[0])*texture.shape[1])
    mid = (y[1]+y[2])/2 + .08*(y[-1]-y[0])
    max_half = min(mid-y[0]-5,y[-1]-mid-5)
    core_h = min((bottom-top)*texture.shape[0]*scale, 2*max_half)
    lo, hi = mid-core_h/2,mid+core_h/2
    v = np.clip(top + (row-lo)*(bottom-top)/core_h, top, bottom)
    core = sample(texture,u,v)

    above = row < lo
    if above.any():
        # Continue the warm field above the original artwork. Fade into the
        # untouched top edge over the last few pixels, rather than stretching it.
        weight = np.clip((row[above]-(lo-9))/9,0,1)[:,None]
        columns = np.linspace(0,.14,50)
        reds = sample(texture,columns,np.full(50,.035))
        dark = reds[reds[:,0]-reds[:,2]>80]
        red = np.median(dark if len(dark) else reds,axis=0)
        shade = (0.80+.2*np.clip((row[above]-y[0])/(lo-y[0]),0,1))[:,None]
        core[above] = red*shade*(1-weight)+core[above]*weight

    below = row > hi-7
    if below.any():
        # Continue the gold-wave region with overlapping crops at the source
        # scale. Each crop advances horizontally and keeps the original direction.
        wave_start = min(bottom,.83*v_limit)
        wave_end = v_limit
        wave_h = max(12,(wave_end-wave_start)*texture.shape[0]*scale)
        overlap = min(8,wave_h*.30)
        step = wave_h-overlap
        index = np.floor(np.maximum(0,row[below]-(hi-7))/step)
        offset = row[below]-(hi-7)-index*step
        shift = np.mod(index*.183+.07,.39)-.18
        wave_u = np.clip(u[below]+shift,.01,.99)
        wave_v = wave_start+(wave_end-wave_start)*offset/wave_h
        wave = sample(texture,wave_u,wave_v)
        fade = (index>0)&(offset<overlap)
        if fade.any():
            prev_u=np.clip(u[below][fade]+np.mod((index[fade]-1)*.183+.07,.39)-.18,.01,.99)
            prev_v=wave_start+(wave_end-wave_start)*(offset[fade]+step)/wave_h
            prev=sample(texture,prev_u,prev_v)
            a=(offset[fade]/overlap)[:,None]
            wave[fade]=prev*(1-a)+wave[fade]*a
        weight = np.clip((row[below]-(hi-7))/14,0,1)[:,None]
        core[below] = core[below]*(1-weight)+wave*weight
    return core

def rear_grade(image, strength):
    if strength == 0:
        return image
    hsv = np.asarray(image.convert("HSV")).astype(np.float32)
    h,s,v = hsv.transpose(2,0,1)
    red = np.clip((25-h)/14,0,1)*np.clip((s-100)/75,0,1)
    gold = np.clip((h-8)/9,0,1)*np.clip((45-h)/10,0,1)*np.clip((s-45)/70,0,1)
    jade = np.clip((h-37)/13,0,1)*np.clip((150-h)/35,0,1)*np.clip((s-26)/38,0,1)
    graded = np.stack(((h+strength*(-2*red+1.2*gold+2*jade))%256,
                       np.clip(s+strength*(27*red+25*gold+24*jade),0,255),
                       np.clip(v+strength*(7*red+23*gold+19*jade),0,255)),axis=-1)
    return Image.fromarray(np.round(graded).astype(np.uint8),mode="HSV").convert("RGB")


def compose(source, front_window, front_focus, top_bottom, grade, layout_patch):
    template = Image.open(SKILL/"assets/95028-blank.png").convert("RGB")
    zones = np.asarray(Image.open(SKILL/"assets/95028-print-zones.png"))
    layout = json.loads((SKILL/"assets/95028-layout.json").read_text(encoding="utf-8"))
    if template.size != tuple(layout["size"]) or zones.shape[::-1]!=template.size:
        raise ValueError("Registered template and mask dimensions differ.")

    art = [read_art(p) for p in source]
    art[2] = rear_grade(art[2],grade)
    if any(min(image.size)<240 for image in art):
        raise ValueError("Artwork is too small. Supply at least 240 pixels on its shorter side.")
    textures = [np.asarray(image.filter(ImageFilter.GaussianBlur(max(0.45,min(image.size)/570))),
                           dtype=np.float32) for image in art]
    base = np.asarray(template,dtype=np.float32)
    result = base.copy()
    fmt = layout_patch or {}
    valid_names = {zone["name"] for zone in layout["zones"]}
    if set(fmt)-valid_names:
        raise ValueError(f"Unknown layout zones: {', '.join(sorted(set(fmt)-valid_names))}")
    left,right = front_window
    top,bottom = front_focus
    for zone in layout["zones"]:
        yp,xp = np.nonzero(zones==zone["id"])
        art_id = zone["art"]
        name = zone["name"]
        x,u,y,v = [list(zone[k]) for k in ("x","u","y","v")]
        center_zone = name in ("front-top","cap-front","cap-left-return","cap-right-return")
        if art_id==1:
            u = list(np.interp(u,[0,.19,.81,1],[0,left,right,1]))
            v = [value*top_bottom for value in v]
        if name in fmt:
            x,u,y,v = [fmt[name].get(k,curve) for k,curve in zip(("x","u","y","v"),(x,u,y,v))]
        if len(x)!=len(u) or len(y)!=len(v) or min(np.diff(x))<=0 or min(np.diff(y))<=0:
            raise ValueError(f"Invalid coordinate curves for {name}.")
        columns=np.interp(xp+.5,x,u)
        rows=yp+.5
        if center_zone and name not in fmt:
            width=124 if name=="front-top" else 125
            pixels=cylinder_front(textures[0],columns,rows,y,(left,right),
                                  (top*top_bottom,bottom*top_bottom),width,top_bottom)
        else:
            pixels=sample(textures[art_id-1],columns,np.interp(rows,y,v))
        original = base[yp,xp]
        lum = original.mean(axis=1)
        chroma = original.max(axis=1)-original.min(axis=1)
        alpha = np.clip((lum-65)/105,0,1)*np.clip((48-chroma)/24,0,1)
        # Blend the artwork under the existing shade, stitches and printed logo.
        ink = pixels*np.clip((lum+10)/255,0,1)[:,None]
        result[yp,xp] = original + (ink-original)*alpha[:,None]
    result = np.round(np.clip(result,0,255)).astype(np.uint8)
    if not np.array_equal(result[zones==0],base[zones==0]):
        raise AssertionError("Unexpected change on non-printable template pixels.")
    return Image.fromarray(result)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--top", required=True, type=Path, help="Artwork 1, top cylinder and soft cap.")
    parser.add_argument("--body", required=True, type=Path, help="Artwork 2, left / front / right.")
    parser.add_argument("--back", required=True, type=Path, help="Artwork 3, back and shoulder strap.")
    parser.add_argument("--out", required=True, type=Path, help="Output PNG; creates a matching review PDF.")
    parser.add_argument("--front-window", nargs=2, type=float, default=(.235,.735), metavar=("LEFT","RIGHT"))
    parser.add_argument("--front-focus", nargs=2, type=float, default=(0,.83), metavar=("TOP","BOTTOM"))
    parser.add_argument("--top-bottom", type=float, default=1, help="Lower crop limit of artwork 1. Use for an obsolete bottom band.")
    parser.add_argument("--grade-back", type=float, default=0, help="Optional rear saturation and brightness adjustment between 0 and 1.")
    parser.add_argument("--layout-patch", type=Path, help="Optional JSON mapping zone names to x/u/y/v arrays.")
    args=parser.parse_args()
    if not (0<=args.front_window[0]<args.front_window[1]<=1 and
            0<=args.front_focus[0]<args.front_focus[1]<=1 and
            0.4<=args.top_bottom<=1 and 0<=args.grade_back<=1):
        parser.error("Invalid normalized artwork window or grade.")
    if args.out.suffix.lower()!=".png":
        parser.error("--out must end in .png")
    pdf = args.out.with_suffix(".pdf")
    if args.out.exists() or pdf.exists():
        parser.error("Output already exists; use a new filename.")
    patch = json.loads(args.layout_patch.read_text(encoding="utf-8-sig")) if args.layout_patch else None
    image = compose([args.top,args.body,args.back],args.front_window,args.front_focus,
                    args.top_bottom,args.grade_back,patch)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    image.save(args.out)
    with pymupdf.open(SKILL/"assets/95028-blank.pdf") as reference, pymupdf.open() as doc:
        rect=reference[0].rect
        page=doc.new_page(width=rect.width,height=rect.height)
        page.insert_image(page.rect,filename=str(args.out))
        doc.save(pdf,deflate=True)
    with pymupdf.open(pdf) as doc:
        if len(doc)!=1 or doc[0].rect != rect:
            raise AssertionError("The review PDF geometry differs from the template.")
    print(args.out.resolve())
    print(pdf.resolve())


if __name__=="__main__":
    main()
