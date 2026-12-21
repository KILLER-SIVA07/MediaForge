import math
import os
import re
from functools import cache

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..storyboard import scene_font
from .analyzer import numeric_value
from .visual_engine import SVG
from .typography import length, paint


PALETTES = {
    'midnight': ('#101927', '#192639', '#eef4fc', '#a5b7cd', '#62e4cc', '#4b6380'),
    'paper': ('#f3eee4', '#fff9ee', '#25232e', '#514c5b', '#155e68', '#a8b2aa'),
    'forest': ('#102821', '#1b392d', '#f3f3e8', '#abc7b5', '#b0e985', '#45745e'),
}
SERIES = ('#4dd8b0', '#499ed3', '#f4bc53', '#ed8798', '#a393ea', '#e59562')
WORDS = {
    'en': ('Slide','Illustrative example','Top','Front','Rear','Client','Server','Earth','Sun','Illustration not to scale'),
    'ta': ('பக்கம்','விளக்க எடுத்துக்காட்டு','மேல்','முனை','பின்','கிளையகம்','சேவையகம்','பூமி','சூரியன்','அளவுக்கு ஏற்ப வரையப்படவில்லை'),
    'hi': ('स्लाइड','उदाहरण','शीर्ष','आगे','पीछे','क्लाइंट','सर्वर','पृथ्वी','सूर्य','चित्र वास्तविक अनुपात में नहीं है'),
}
WORD_KEYS = ('slide','example','top','front','rear','client','server','earth','sun','scale')


@cache
def font(size, bold, writing):
    custom = os.getenv('SMART_FONT_BOLD' if bold else 'SMART_FONT') or os.getenv('SMART_FONT')
    fonts = [(custom, 0)] if custom else []
    if writing:
        fonts.append(('Nirmala.ttc', 1 if bold else 0))
        family = 'NotoSansTamil' if writing=='tamil' else 'NotoSansDevanagari'
        for weight in (('Bold','Regular') if bold else ('Regular',)):
            candidate = f'{family}-{weight}.ttf'
            fonts.extend(((candidate,0),(f'/usr/share/fonts/truetype/noto/{candidate}',0)))
    for path, index in fonts:
        try:
            return ImageFont.truetype(path, size, index=index)
        except OSError:
            continue
    return scene_font(size, bold)


@cache
def layout(text, nominal, width, height, bold):
    writing = 'tamil' if re.search('[\u0b80-\u0bff]',text) else 'hindi' if re.search('[\u0900-\u097f]',text) else ''
    for size in range(nominal, 7, -2):
        face = font(size, bold, writing)
        lines, line = [], ''
        for word in text.split():
            next_line = f'{line} {word}'.strip()
            if line and length(face,next_line) > width:
                lines.append(line)
                line = word
            else:
                line = next_line
        if line:
            lines.append(line)
        step = round(size * 1.24)
        if step * len(lines) <= height and all(length(face,value) <= width for value in lines):
            return face, lines, step
    smallest = font(8, bold, writing)
    cropped = text
    while len(cropped) > 1 and length(smallest,cropped+'…') > width:
        cropped = cropped[:-1]
    return smallest, [cropped+'…' if cropped!=text else text], 10


def smooth(x):
    x = min(1, max(0, x))
    return x * x * (3 - 2 * x)


@cache
def picture_crop(path, width, height):
    with Image.open(path) as picture:
        image = picture.convert('RGBA')
        image.thumbnail((width, height), Image.Resampling.LANCZOS)
    return image


class Frame:
    def __init__(self, renderer, beat, elapsed, seconds):
        self.renderer = renderer
        self.scene = renderer.scene
        self.beat, self.p = beat, smooth(elapsed / max(.25, min(seconds * .75, 1.25)))
        self.t = min(1, elapsed / max(.1, seconds))
        self.image = renderer.background.copy()
        self.draw = ImageDraw.Draw(self.image)
        self.width, self.height = self.image.size
        self.unit = min(self.width, self.height) / 480
        self.bg, self.surface, self.ink, self.muted, self.accent, self.rule = renderer.colors
        self.labels = [segment.visual_action.label for segment in self.scene.segments]
        self.action = self.scene.segments[beat].visual_action
        self.words = renderer.words
        self.body = (.06, .25, .94, .79)

    def point(self, x, y):
        return x * self.width, y * self.height

    def rect(self, box, fill=None, outline=None, radius=10):
        x, y, r, b = box
        if r <= x or b <= y:
            return
        self.draw.rounded_rectangle((*self.point(x, y), *self.point(r, b)), radius=radius * self.unit,
                                    fill=fill, outline=outline, width=max(1, round(1.3 * self.unit)))

    def text(self, content, box, nominal=21, *, color=None, bold=False, center=False):
        x, y, right, bottom = box
        available = max(1, int((right - x) * self.width))
        face, lines, step = layout(content, round(nominal * self.unit), available,
                                   max(1, int((bottom - y) * self.height)), bold)
        top = (y + bottom) * self.height / 2 - (len(lines) - 1) * step / 2
        for i, line in enumerate(lines):
            position = ((x + right) * self.width / 2 if center else x * self.width, top+i*step)
            if isinstance(self.draw, SVG):
                self.draw.text(position,line,face,color or self.ink,'mm' if center else 'lm')
            else:
                paint(self.draw,self.image,position,line,face,color or self.ink,center)

    def line(self, *points, fill=None, width=2):
        self.draw.line([self.point(*point) for point in points], fill=fill or self.rule,
                       width=max(1, round(self.unit * width)), joint='curve')

    def circle(self, x, y, radius, fill, outline=None):
        px, py = self.point(x, y)
        r = radius * self.unit
        self.draw.ellipse((px-r, py-r, px+r, py+r), fill=fill, outline=outline,
                          width=max(1, round(2 * self.unit)))

    def arrow(self, a, b, progress=1, color=None):
        if progress <= .001:
            return
        end = tuple(start + (target - start) * progress for start, target in zip(a, b))
        self.line(a, end, fill=color, width=2.5)
        x, y = self.point(*end)
        ax, ay = self.point(*a)
        angle = math.atan2(y - ay, x - ax)
        size = 8 * self.unit
        points = [(x, y), *( (x - size * math.cos(angle + spread), y - size * math.sin(angle + spread))
                               for spread in (-.46, .46))]
        self.draw.polygon(points, fill=color or self.rule)

    def card(self, label, box, active=False, nominal=20):
        self.rect(box, self.surface, self.accent if active else self.rule)
        x, y, r, b = box
        self.text(label, (x + .014, y, r - .014, b), nominal, bold=active, center=True)

    def picture(self, box):
        if not self.renderer.picture:
            return False
        x, y, right, bottom = box
        inset = .013
        self.rect(box, self.surface, self.rule)
        width, height = round((right-x-inset*2)*self.width), round((bottom-y-inset*2)*self.height)
        zoom = 1 + round(self.p * 5)*.017 if isinstance(self.draw, ImageDraw.ImageDraw) else 1
        picture = picture_crop(self.renderer.picture, width, height)
        if zoom > 1:
            picture = ImageOps.fit(picture, picture.size, centering=(.48+.04*self.p, .5),
                                   bleed=(1-1/zoom)/2, method=Image.Resampling.BICUBIC)
        dx = round((right+x)*self.width/2-picture.width/2)
        dy = round((bottom+y)*self.height/2-picture.height/2)
        if isinstance(self.draw, SVG):
            self.draw.picture(picture, dx, dy)
        else:
            self.image.paste(picture, (dx, dy), picture)
        return True


def cinematic(f):
    x, y, r, b = f.body
    has_picture = f.picture((.57, y, r, b))
    f.rect((x, y + .03, x + .017, b - .03), f.accent, radius=3)
    end = .54 if has_picture else r - .03
    f.text(f.scene.topic, (x+.045, y+.05, end, b-.15), 51, bold=True)
    f.text(f.action.label, (x+.045, b-.15, end, b-.01), 21, color=f.accent)


def introduction(f):
    has_picture = f.picture((.53, .29, .94, .78))
    end = .51 if has_picture else .94
    f.text(f.action.label, (.09, .27+.06*(1-f.p), end, .51), 34, bold=True)
    f.line((.09, .52), (.09+(end-.09)*f.p, .52), fill=f.accent, width=3)
    if len(f.labels) > 1:
        f.text('  ·  '.join(f.labels[:f.beat+1]), (.09, .55, end, .75), 20, color=f.muted)


def definition(f):
    has_picture = f.picture((.56, .27, .94, .77))
    end = .53 if has_picture else .94
    f.rect((.06, .31, end, .74), f.surface, f.rule)
    f.text('“', (.085, .33, min(.19, end), .49), 52, color=f.accent, bold=True)
    f.text(f.action.label, (.12+.045*(1-f.p), .45, end-.05, .68), 34, bold=True)


def montage(f, style):
    has_picture = f.picture((.58, .25, .94, .79))
    end = .55 if has_picture else .94
    count = len(f.labels)
    spacing = min(.135, .52 / count)
    top = .52 - count * spacing / 2
    for i, item in enumerate(f.labels):
        if i > f.beat:
            break
        y = top + i * spacing
        active = i == f.beat
        left = .06 + (.05*(1-f.p) if active else 0) + (.023*i if style == 'process' else 0)
        f.rect((left, y, end, y + spacing * .77), f.surface, f.accent if active else f.rule)
        f.circle(left + .044, y + .38*spacing, 12, f.accent if active else f.rule)
        sign = '✓' if style == 'summary' else str(i+1) if style == 'process' else '•'
        f.text(sign, (left+.023, y, left+.064, y+spacing*.75), 14, color=f.bg, bold=True, center=True)
        f.text(item, (left+.089, y, end-.021, y+spacing*.75), 23, bold=active)


def flowchart(f):
    count = len(f.labels)
    step = .50 / count
    for i, label in enumerate(f.labels[:f.beat+1]):
        center_x = .39 if i % 2 == 0 else .61
        y = .265 + step * i
        if i:
            previous_x = .39 if i % 2 else .61
            f.arrow((previous_x, y-step*.27), (center_x, y), f.p if i == f.beat else 1, f.accent)
        f.card(label, (center_x-.32, y, center_x+.32, y+step*.69), i == f.beat, 22)


def timeline(f):
    vertical = f.height > f.width
    count = len(f.labels)
    for i, label in enumerate(f.labels):
        x = .12 + .76 * (i+.5)/count if not vertical else .15
        y = .48 if not vertical else .28 + .48 * (i+.5)/count
        if i:
            f.line(previous, (x, y), fill=f.rule, width=3)
            if i <= f.beat:
                end = tuple(a+(b-a)*(f.p if i == f.beat else 1) for a,b in zip(previous, (x,y)))
                f.line(previous, end, fill=f.accent, width=3)
        previous = (x, y)
        f.circle(x, y, 7 if i <= f.beat else 4, f.accent if i <= f.beat else f.rule)
        if i <= f.beat:
            half = .39/count
            box = (.21, y-.06, .91, y+.06) if vertical else (x-half, .54 if i%2==0 else .28, x+half, .73 if i%2==0 else .43)
            f.text(label, box, 18, center=not vertical, bold=i == f.beat)


def comparison(f):
    labels = f.labels if len(f.labels) > 1 else [f.action.label]
    for i, label in enumerate(labels):
        x = .06 + .45*(i%2)
        rows = math.ceil(len(labels)/2)
        y = .28 + .50/rows*(i//2)
        if i <= f.beat:
            f.card(label, (x, y+.025*(1-f.p) if i==f.beat else y, x+.43, y+.45/rows), i==f.beat, 23)


def chart(f, pie=False):
    values = [float(numeric_value(v)) for v in f.scene.data_values]
    labels, raw = f.scene.data_labels, f.scene.data_values
    count = len(values)
    if not count:
        return montage(f, 'bullets')
    visible = min(count, (f.beat+1)*2)
    selected = next((i for i, label in enumerate(labels) if label[:87] == f.action.label), None)
    focus = f.action.type == 'highlight'
    if pie:
        x, y = f.point(.31, .53)
        radius = min(f.width*.23, f.height*.24)
        start = -90
        sweep = 360 / sum(values)
        for i, value in enumerate(values):
            end = start + value * sweep
            if i < visible:
                completion = f.p if i//2 == f.beat else 1
                f.draw.pieslice((x-radius, y-radius, x+radius, y+radius), start, start+(end-start)*completion,
                                fill=SERIES[i], outline=f.ink if focus and i==selected else f.bg, width=3)
            start = end
        f.circle(.31, .53, radius / f.unit * .41, f.bg)
        for i, (label, value) in enumerate(zip(labels, raw)):
            y = .28 + i*.48/count
            if i < visible:
                f.circle(.62, y+.035, 6, SERIES[i])
                f.text(f'{label}  {value}', (.65, y, .94, y+.07), 19, bold=focus and selected==i)
        return
    low, high = min(0, *values), max(0, *values)
    span = high-low or 1
    baseline = .70 - .38 * (-low) / span
    f.line((.09, baseline), (.93, baseline), fill=f.rule, width=1.5)
    slot = .82 / count
    for i, (value, label) in enumerate(zip(values, labels)):
        if i >= visible:
            continue
        x = .10 + i*slot
        progress = f.p if i//2 == f.beat and not focus else 1
        extent = baseline - .38*value/span*progress
        fill = SERIES[i] if not focus or i==selected else f.rule
        if extent != baseline:
            f.rect((x+slot*.14, min(extent, baseline), x+slot*.82, max(extent, baseline)), fill, radius=5)
        f.text(raw[i], (x, max(.24, min(extent-.07, .69)), x+slot, max(.29, min(extent-.008, .74))),
               16, bold=True, center=True)
        f.text(label, (x, .735, x+slot, .805), 17, center=True, bold=focus and i==selected)


def statistics(f):
    f.text(f.action.label, (.08, .295, .92, .60), 43, bold=True, center=True)
    f.rect((.18, .63, .18+.64*f.p, .65), f.accent, radius=5)
    f.text(f.scene.topic, (.10, .66, .90, .79), 18, color=f.muted, center=True)


def architecture(f):
    count = len(f.labels)
    for i, label in enumerate(f.labels):
        y = .27 + i * .49 / count
        if i <= f.beat:
            f.card(label, (.18, y, .82, y+.38/count), i==f.beat, 24)
            f.line((.12, y+.19/count), (.18, y+.19/count), fill=f.accent if i==f.beat else f.rule)
            f.line((.82, y+.19/count), (.88, y+.19/count), fill=f.rule)
    f.line((.12, .27+.19/count), (.12, .27+(f.beat+.39)*.49/count), fill=f.accent, width=3)
    f.line((.88, .27+.19/count), (.88, .27+(f.beat+.39)*.49/count), width=3)


def relationship(f):
    has_picture = f.picture((.61, .27, .94, .77))
    center = (.33 if has_picture else .50, .52)
    count = len(f.labels)
    radius = .18 if has_picture else .31
    for i, label in enumerate(f.labels[:f.beat+1]):
        angle = -math.pi*.5 + math.tau*i/max(count, 2)
        x, y = center[0] + radius*math.cos(angle), center[1] + .21*math.sin(angle)
        f.arrow(center, (x, y), f.p if i==f.beat else 1, f.accent)
        width = .115 if has_picture else .133
        f.card(label, (max(.063,x-width),y-.055,min(.59 if has_picture else .937,x+width),y+.055), i==f.beat, 16)
    f.circle(*center, 17, f.accent)


def network(f):
    relation = f.action.type
    for x, name in ((.23, f.words['client']), (.77, f.words['server'])):
        accent = relation == 'process' and x > .5
        f.rect((x-.15, .40, x+.15, .65), f.surface, f.accent if accent else f.rule)
        if x < .5:
            f.rect((x-.055, .43, x+.055, .515), outline=f.accent, radius=4)
            f.line((x, .515), (x, .535), fill=f.accent)
        else:
            for i in range(3):
                f.rect((x-.057, .425+i*.033, x+.057, .449+i*.033), outline=f.accent, radius=3)
        f.text(name, (x-.12, .546, x+.12, .625), 23, bold=True, center=True)
    if relation == 'process':
        for i in range(3):
            f.circle(.72+i*.05, .69, 5+(5 if int(f.t*8)%3==i else 0), f.accent)
    else:
        a, b = ((.38,.52),(.62,.52)) if relation == 'request' else ((.62,.52),(.38,.52))
        f.arrow(a, b, 1, f.accent)
        f.circle(a[0]+(b[0]-a[0])*f.p, .52, 8, f.accent)
    f.text(f.action.label, (.12, .69, .88, .79), 19, bold=True, center=True)


def stack(f):
    verb = f.action.type
    f.line((.34, .33), (.34, .77), (.66,.77), (.66,.33), fill=f.rule, width=3)
    for i, value in enumerate(('10', '20', '30')):
        shown = smooth(f.t*4-i*.65) if verb=='create_stack' else 1
        if shown > 0:
            y = .68 - i*.086 - .026*(1-shown)
            f.card(value, (.365,y,.635,y+.074), i==2 and verb!='push', 24)
    if verb in {'push', 'pop'}:
        ratio = f.p if verb == 'push' else 1-f.p
        y = .25 + .17*ratio
        if verb=='push' or f.p<.94:
            f.card('40', (.365,y,.635,y+.072), True, 23)
        f.arrow((.74,.28 if verb=='push' else .48),(.74,.49 if verb=='push' else .28), f.p, f.accent)
    f.text(f.words['top'], (.105, .37, .31, .51), 20, color=f.accent, bold=True, center=True)


def queue(f):
    verb = f.action.type
    f.line((.10,.43),(.90,.43),fill=f.rule,width=3)
    f.line((.10,.64),(.90,.64),fill=f.rule,width=3)
    for i, value in enumerate(('10','20','30')):
        x = .16+.16*i
        if verb=='dequeue':
            x -= (.16 if i==0 else .10)*f.p
            if i==0 and f.p>.79:
                continue
        elif verb=='create_queue' and f.t*4 < i:
            continue
        f.card(value, (x,.465,x+.12,.605), i==0 and verb!='dequeue', 22)
    if verb in {'enqueue','dequeue'}:
        x = (.79-.15*f.p) if verb=='enqueue' else (.64-.10*f.p)
        f.card('40',(x,.465,x+.12,.605),verb=='enqueue',22)
    f.text(f.words['front'],(.10,.66,.39,.77),17,color=f.accent,bold=True,center=True)
    f.text(f.words['rear'],(.61,.66,.90,.77),17,color=f.accent,bold=True,center=True)


def tree(f):
    points = ((.50,.34,'50'),(.28,.61,'30'),(.72,.61,'70'))
    for i, (x,y,label) in enumerate(points[:f.beat+1]):
        amount = f.p if i==f.beat else 1
        if i:
            f.arrow((.50,.37),(x,y),amount,f.accent if i==f.beat else f.rule)
        f.circle(x,y,26 if i==0 else max(2,23*amount),f.surface,f.accent if i==f.beat else f.rule)
        if amount>.3:
            f.text(label,(x-.06,y-.06,x+.06,y+.06),22,bold=True,center=True)


def science(f):
    if f.scene.demonstration != 'orbit':
        return relationship(f)
    x, y = f.point(.5,.52)
    rx, ry = f.width*.315, f.height*.198
    f.draw.ellipse((x-rx,y-ry,x+rx,y+ry), outline=f.rule, width=max(1,round(2*f.unit)))
    f.circle(.5,.52,33,'#f4bc53')
    f.text(f.words['sun'],(.42,.51,.58,.62),16,color='#593b1d',bold=True,center=True)
    angle = f.t * math.tau - math.pi/2
    ex, ey = .5+.315*math.cos(angle), .52+.198*math.sin(angle)
    f.circle(ex,ey,15,'#4dadf2','#d7edfe')
    f.circle(ex+.004,ey-.004,4,'#82df9c')
    f.text(f.words['earth'],(ex-.08,min(.77,ey+.034),ex+.08,min(.84,ey+.096)),18,bold=True,center=True)
    f.text(f.words['scale'],(.08,.735,.91,.81),16,color=f.muted,center=True)


def mathematics(f):
    demo = f.scene.demonstration
    if demo == 'pythagoras':
        u = min(f.width, f.height)
        a, b, c = (f.width*.43,f.height*.58), (f.width*.43+u*.23,f.height*.58), (f.width*.43,f.height*.58-u*.17)
        segments = ((a,b,'b',SERIES[0]),(c,a,'a',SERIES[1]),(b,c,'c',SERIES[2]))
        for start,end,label,color in segments:
            dx,dy = end[0]-start[0],end[1]-start[1]
            if f.action.type == 'draw_squares':
                rx,ry = -dy*f.p,dx*f.p
                f.draw.polygon([start,end,(end[0]+rx,end[1]+ry),(start[0]+rx,start[1]+ry)], outline=color,
                               width=max(1,round(2*f.unit)))
            step = f.p if f.action.type == 'draw_triangle' else 1
            f.draw.line((start,(start[0]+dx*step,start[1]+dy*step)),fill=color,width=max(1,round(4*f.unit)))
            x,y = (start[0]+dx*.53)/f.width,(start[1]+dy*.53)/f.height
            f.text(label,(x-.023,y-.049,x+.023,y+.011),22,bold=True,center=True)
        f.draw.rectangle((a[0],a[1]-u*.027,a[0]+u*.027,a[1]),outline=f.ink,width=2)
        if f.action.type == 'draw_squares':
            f.text('a² + b² = c²',(.68,.61,.94,.78),28,bold=True,center=True)
    elif demo in {'square','sine','linear'}:
        f.line((.16,.53),(.89,.53),fill=f.rule)
        f.line((.52,.29),(.52,.77),fill=f.rule)
        function = {'square': lambda x: x*x, 'sine': math.sin, 'linear': lambda x: x}[demo]
        samples = (-2.5+i/24 for i in range(1+round(120*f.p)))
        points = [(.52+.10*x,.53-.075*function(x)) for x in samples]
        if len(points)>1:
            f.line(*points,fill=f.accent,width=3)
        f.text({'square':'y = x²','sine':'y = sin(x)','linear':'y = x'}[demo],(.68,.68,.94,.78),23,bold=True,center=True)
    else:
        definition(f)


TEMPLATES = {
    'cinematic_title': cinematic, 'education_intro': introduction, 'definition': definition,
    'bullets': lambda f: montage(f, 'bullets'), 'flowchart': flowchart,
    'process': lambda f: montage(f, 'process'), 'timeline': timeline, 'comparison': comparison,
    'bar_chart': chart, 'pie_chart': lambda f: chart(f, True), 'statistics': statistics,
    'mathematics': mathematics, 'science': science, 'architecture': architecture, 'network': network,
    'stack': stack, 'queue': queue, 'binary_tree': tree, 'relationships': relationship,
    'summary': lambda f: montage(f, 'summary'),
}


class SceneRenderer:
    def __init__(self, scene, project, size, picture=None):
        self.scene, self.picture, self.colors = scene, picture, PALETTES[project.theme]
        self.words = dict(zip(WORD_KEYS,WORDS[project.language],strict=True))
        self.blank = Image.new('RGB', size, self.colors[0])
        self.background = self.blank
        frame = Frame(self, 0, 0, 1)
        frame.line((.06,.085),(.94,.085),fill=frame.rule)
        heading = project.category if project.project_title==scene.topic else project.project_title
        frame.text(heading,(.06,.033,.78,.080),14,color=frame.muted)
        slide = ', '.join(map(str, scene.source_slides))
        frame.text(f'{self.words["slide"]} {slide}',(.80,.033,.94,.080),14,color=frame.muted,center=True)
        if scene.template!='cinematic_title':
            frame.text(scene.topic,(.06,.102,.94,.218),32,bold=True)
        frame.line((.06,.855),(.94,.855),fill=frame.rule)
        self.background = frame.image

    def save_svg(self, path):
        frame = Frame(self, len(self.scene.segments)-1, 1.5, 2)
        frame.draw = SVG(self.background.size, self.colors[0])
        frame.text(self.scene.topic,(.06,.102,.94,.218),32,bold=True)
        TEMPLATES[self.scene.template](frame)
        frame.text(frame.action.label,(.065,.87,.935,.953),19,color=frame.accent,bold=True)
        frame.draw.save(path, self.scene.topic)

    def render(self, beat, elapsed, seconds, first=False, last=False, overlay=None):
        frame = Frame(self, beat, elapsed, seconds)
        if overlay is None:
            TEMPLATES[self.scene.template](frame)
        else:
            frame.image.paste(overlay, ((frame.width-overlay.width)//2, round(frame.height*.245)))
        caption = frame.action.label
        if frame.action.example:
            caption = self.words['example'] + ' · ' + caption
        frame.text(caption,(.065,.87,.935,.953),19,color=frame.accent,bold=True)
        frame.rect((.06,.971,.06+.88*(beat+frame.t)/len(frame.labels),.978),frame.accent,radius=2)
        fade = min(1, elapsed/.24 if first else 1, max(0,seconds-elapsed)/.24 if last else 1)
        return Image.blend(self.blank, frame.image, smooth(fade)) if fade < 1 else frame.image
