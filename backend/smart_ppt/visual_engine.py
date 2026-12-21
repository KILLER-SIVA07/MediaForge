"""Safe SVG output for the same vector primitives used by the CPU frame canvas."""

import base64
import io
import math
from xml.etree.ElementTree import Element, SubElement, tostring


def number(value):
    return f'{value:.3f}'.rstrip('0').rstrip('.')


def point_list(points):
    return ' '.join(f'{number(x)},{number(y)}' for x, y in points)


class SVG:
    def __init__(self, size, background):
        self.root = Element('svg', {'xmlns': 'http://www.w3.org/2000/svg',
                                    'viewBox': f'0 0 {size[0]} {size[1]}', 'role': 'img'})
        self.rectangle((0, 0, *size), fill=background)

    def shape(self, tag, attributes, fill=None, outline=None, width=1):
        attributes['fill'] = fill or 'none'
        if outline:
            attributes.update({'stroke': outline, 'stroke-width': number(width)})
        return SubElement(self.root, tag, attributes)

    def rounded_rectangle(self, box, radius=0, fill=None, outline=None, width=1):
        x, y, r, b = box
        self.shape('rect', {'x': number(x), 'y': number(y), 'width': number(r-x), 'height': number(b-y),
                            'rx': number(radius)}, fill, outline, width)

    def rectangle(self, box, fill=None, outline=None, width=1):
        self.rounded_rectangle(box, fill=fill, outline=outline, width=width)

    def ellipse(self, box, fill=None, outline=None, width=1):
        x, y, r, b = box
        self.shape('ellipse', {'cx': number((x+r)/2), 'cy': number((y+b)/2),
                              'rx': number((r-x)/2), 'ry': number((b-y)/2)}, fill, outline, width)

    def line(self, points, fill=None, width=1, joint=None):
        if isinstance(points[0], (float, int)):
            points = list(zip(points[::2], points[1::2]))
        self.shape('polyline', {'points': point_list(points), 'stroke-linecap': 'round',
                                'stroke-linejoin': 'round'}, outline=fill, width=width)

    def polygon(self, points, fill=None, outline=None, width=1):
        self.shape('polygon', {'points': point_list(points), 'stroke-linejoin': 'round'}, fill, outline, width)

    def pieslice(self, box, start, end, fill=None, outline=None, width=1):
        x, y, r, b = box
        if end-start >= 359.99:
            return self.ellipse(box, fill, outline, width)
        cx, cy, rx, ry = (x+r)/2, (y+b)/2, (r-x)/2, (b-y)/2
        a, z = math.radians(start), math.radians(end)
        location = f'M {number(cx)} {number(cy)} L {number(cx+rx*math.cos(a))} {number(cy+ry*math.sin(a))}'
        arc = f'A {number(rx)} {number(ry)} 0 {int(end-start>180)} 1 {number(cx+rx*math.cos(z))} {number(cy+ry*math.sin(z))}'
        self.shape('path', {'d': f'{location} {arc} Z'}, fill, outline, width)

    def text(self, position, text, font, fill, anchor):
        x, y = position
        item = self.shape('text', {'x': number(x), 'y': number(y), 'font-family': 'Nirmala UI,system-ui,sans-serif',
                                   'font-size': number(font.size), 'dominant-baseline': 'central',
                                   'text-anchor': 'middle' if anchor=='mm' else 'start'}, fill)
        item.text = text

    def picture(self, image, x, y):
        memory = io.BytesIO()
        image.save(memory, 'PNG')
        SubElement(self.root, 'image', {'x': number(x), 'y': number(y), 'width': str(image.width),
                                       'height': str(image.height), 'href': 'data:image/png;base64,'
                                       + base64.b64encode(memory.getvalue()).decode('ascii')})

    def save(self, path, title):
        element = Element('title')
        element.text = title
        self.root.insert(0, element)
        path.write_bytes(tostring(self.root, encoding='utf-8', xml_declaration=True))
