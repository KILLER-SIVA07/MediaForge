"""Shape Indic text when the installed Pillow has no Raqm layout support."""

from functools import lru_cache
from pathlib import Path
import re

from PIL import Image, features


RAQM = features.check('raqm')
INDIC = re.compile('[\u0900-\u097f\u0b80-\u0bff]')
RUNS = re.compile(r'[\u0900-\u097f]+|[\u0b80-\u0bff]+|[^\u0900-\u097f\u0b80-\u0bff]+')


@lru_cache(maxsize=8)
def font_bytes(path):
    return Path(path).read_bytes()


@lru_cache(maxsize=512)
def shaped(path, index, size, text):
    import uharfbuzz as hb

    face = hb.Face(font_bytes(path), index)
    font = hb.Font(face)
    font.scale = (size*64,size*64)
    hb.ot_font_set_funcs(font)
    units = []
    cursor = 0
    for run in RUNS.findall(text):
        buffer = hb.Buffer()
        buffer.add_str(run)
        buffer.guess_segment_properties()
        hb.shape(font, buffer)
        for info, position in zip(buffer.glyph_infos,buffer.glyph_positions,strict=True):
            units.append((info.codepoint,(cursor+position.x_offset)/64,position.y_offset/64))
            cursor += position.x_advance
    return cursor/64, units


@lru_cache(maxsize=512)
def mask(path, index, size, text):
    import freetype

    advance, glyphs = shaped(path,index,size,text)
    face = freetype.Face(path,index=index)
    face.set_pixel_sizes(0,size)
    baseline = size+2
    image = Image.new('L',(max(1,round(advance)+size*2),max(1,round(size*2.35))))
    for glyph, x, y in glyphs:
        face.load_glyph(glyph, freetype.FT_LOAD_RENDER)
        shape = face.glyph
        bitmap = shape.bitmap
        if not bitmap.width or not bitmap.rows:
            continue
        pixels = bytes(bitmap.buffer)
        glyph_image = Image.frombytes('L',(bitmap.width,bitmap.rows),pixels,'raw','L',bitmap.pitch,1)
        image.paste(glyph_image,(round(x)+size+shape.bitmap_left,round(baseline-y)-shape.bitmap_top),glyph_image)
    bbox = image.getbbox()
    if bbox:
        return image.crop(bbox), bbox[0]-size, advance
    return image, 0, advance


def needs_shaping(face, text):
    return not RAQM and isinstance(getattr(face,'path',None), str) and bool(INDIC.search(text))


def length(face, text):
    return shaped(face.path,face.index,face.size,text)[0] if needs_shaping(face,text) else face.getlength(text)


def paint(draw, image, position, text, face, color, centered):
    if not needs_shaping(face,text):
        draw.text(position,text,font=face,fill=color,anchor='mm' if centered else 'lm')
        return
    bitmap, shift, advance = mask(face.path,face.index,face.size,text)
    x,y = position
    image.paste(color,(round(x+shift-(advance/2 if centered else 0)),round(y-bitmap.height/2),
                      round(x+shift-(advance/2 if centered else 0))+bitmap.width,
                      round(y-bitmap.height/2)+bitmap.height),bitmap)
