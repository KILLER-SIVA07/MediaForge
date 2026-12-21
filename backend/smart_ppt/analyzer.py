from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import io
from pathlib import Path, PurePosixPath
import re
import zipfile

from lxml import etree
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


SLIDE_LIMIT = 35
MAX_EXPANDED = 250 * 1024 * 1024
MAX_ENTRIES = 6000
MAX_RECORD_CHARS = 420_000
MAX_VISUAL_ASSETS = 250
C = '{http://schemas.openxmlformats.org/drawingml/2006/chart}'
REL = '{http://schemas.openxmlformats.org/package/2006/relationships}Relationship'
NUMERIC = re.compile(r'^(?P<currency>[$€£₹])?\s*(?P<number>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(?P<percent>%)?$')


def check_package(path):
    with path.open('rb') as source:
        if source.read(4) != b'PK\x03\x04':
            raise ValueError('This file has no PowerPoint package signature.')
    with zipfile.ZipFile(path) as package:
        entries = package.infolist()
        if len(entries) > MAX_ENTRIES or sum(f.file_size for f in entries) > MAX_EXPANDED:
            raise ValueError('The expanded PowerPoint package exceeds the supported size.')
        names = set()
        nested_size = 0
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        for entry in entries:
            name = entry.filename
            if (name in names or entry.flag_bits & 1 or '\\' in name or name.startswith('/')
                    or '..' in PurePosixPath(name).parts or re.match(r'^[a-zA-Z]:', name)):
                raise ValueError('The PowerPoint package has an encrypted or unsafe entry.')
            names.add(name)
            lower = name.lower()
            if ('vbaproject' in lower or lower.startswith(('ppt/activex/', 'ppt/embeddings/'))
                    and not lower.endswith('.xlsx')):
                raise ValueError('Remove macros, ActiveX, or embedded objects and save a new PPTX.')
            if lower.startswith('ppt/embeddings/') and lower.endswith('.xlsx'):
                with zipfile.ZipFile(io.BytesIO(package.read(entry))) as workbook:
                    members = workbook.infolist()
                    nested_size += sum(item.file_size for item in members)
                    if (len(members) > MAX_ENTRIES or nested_size > MAX_EXPANDED or any(
                            item.flag_bits & 1 or item.filename.lower().startswith(('xl/externallinks/', 'xl/activex/'))
                            or 'vbaproject' in item.filename.lower() for item in members)):
                        raise ValueError('An embedded chart workbook is oversized or contains external links or active content.')
            if lower.endswith('.rels'):
                if entry.file_size > 2 * 1024 * 1024:
                    raise ValueError('A relationship file exceeds the supported size.')
                root = etree.fromstring(package.read(entry), parser)
                for link in root.iter(REL):
                    if (link.get('TargetMode', '').lower() == 'external'
                            and not link.get('Type', '').endswith('/hyperlink')):
                        raise ValueError('Embed externally linked media or workbook data before uploading.')
        if 'ppt/presentation.xml' not in names or '[Content_Types].xml' not in names:
            raise ValueError('This file is missing its PowerPoint presentation data.')


@dataclass(frozen=True)
class Dataset:
    title: str
    labels: tuple[str, ...]
    values: tuple[str, ...]
    pie: bool = False


@dataclass
class Slide:
    number: int
    title: str
    records: list[dict] = field(default_factory=list)
    datasets: list[Dataset] = field(default_factory=list)
    pictures: list[Path] = field(default_factory=list)


def numeric_value(text):
    cleaned = str(text).strip()
    match = NUMERIC.fullmatch(cleaned)
    if not match or len(cleaned) > 45:
        return None
    try:
        number = Decimal(match['number'].replace(',', ''))
    except InvalidOperation:
        return None
    return number if number.is_finite() and (not number or -30 <= number.adjusted() <= 30) else None


def table_datasets(rows):
    if len(rows) < 2 or len(rows[0]) < 2:
        return
    for column, title in enumerate(rows[0][1:], 1):
        pairs = [(row[0], row[column].strip()) for row in rows[1:] if len(row) > column and row[0]]
        if pairs and all(numeric_value(value) is not None for _, value in pairs) and len({
                (NUMERIC.fullmatch(value)['currency'], NUMERIC.fullmatch(value)['percent']) for _,value in pairs}) == 1:
            yield Dataset(title or f'Column {column + 1}', *map(tuple, zip(*pairs)))


def chart_points(element):
    if element is None:
        return {}
    return {int(point.get('idx')): point.findtext(f'{C}v', '') for point in element.iter(f'{C}pt')
            if (point.get('idx') or '').isdigit()}


def chart_records(chart):
    title = chart.chart_title.text_frame.text if chart.has_title and chart.chart_title.has_text_frame else ''
    for series in chart._element.iter(f'{C}ser'):
        plot = etree.QName(series.getparent()).localname
        name_el = series.find(f'{C}tx')
        name = next(iter(chart_points(name_el).values()), '')
        if not name and name_el is not None:
            name = name_el.findtext(f'{C}v', '')
        category = series.find(f'{C}cat')
        value = series.find(f'{C}val')
        labels = chart_points(category if category is not None else series.find(f'{C}xVal'))
        values = chart_points(value if value is not None else series.find(f'{C}yVal'))
        ordered = [(labels.get(index) or str(index + 1), raw) for index, raw in sorted(values.items())]
        yield {'kind': 'chart', 'title': title, 'series': name, 'plot': plot, 'points': ordered}


def math_tree(node):
    kind = etree.QName(node).localname
    return (kind, node.text or '') if kind == 't' else (
        kind, [math_tree(child) for child in node if isinstance(child.tag,str)
               and not etree.QName(child).localname.endswith('Pr')])


def extract_ppt(path, work, check):
    check_package(path)
    deck = Presentation(path)
    if not 1 <= len(deck.slides) <= SLIDE_LIMIT:
        raise ValueError(f'Use a presentation with 1–{SLIDE_LIMIT} slides.')
    assets = work / 'assets'
    assets.mkdir()
    asset_count = 0

    def walk(shapes, output):
        nonlocal asset_count
        for shape in shapes:
            check()
            kind = str(shape.shape_type)
            info = {'kind': 'shape', 'type': kind, 'name': shape.name, 'id': shape.shape_id,
                    'bounds': [round(value / axis, 4) for value, axis in zip(
                        (shape.left, shape.top, shape.width, shape.height),
                        (deck.slide_width, deck.slide_height, deck.slide_width, deck.slide_height))]}
            for node in shape._element.iter():
                if etree.QName(node).localname == 'cNvPr' and (node.get('descr') or node.get('title')):
                    info['description'] = (node.get('descr') or node.get('title'))
                if etree.QName(node).localname in {'stCxn', 'endCxn'}:
                    info[etree.QName(node).localname] = node.get('id')
            output.records.append(info)
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(shape.shapes, output)
            if shape.has_text_frame:
                output.records.extend({'kind': 'paragraph', 'bullet_level': p.level, 'text': p.text}
                                      for p in shape.text_frame.paragraphs if p.text.strip())
            if shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                output.records.extend({'kind': 'table_row', 'table': shape.name, 'row': i + 1, 'cells': row}
                                      for i, row in enumerate(rows))
                output.datasets.extend(table_datasets(rows))
            if shape.has_chart:
                for chart in chart_records(shape.chart):
                    points = chart.pop('points')
                    output.records.append(chart)
                    output.records.extend({'kind': 'chart_value', 'series': chart['series'], 'label': label, 'value': value}
                                          for label, value in points)
                    pairs = [(label, value) for label, value in points if numeric_value(value) is not None]
                    if pairs:
                        output.datasets.append(Dataset(chart['series'] or chart['title'] or 'Chart',
                            *map(tuple, zip(*pairs)), pie=chart['plot'] in {'pieChart', 'pie3DChart', 'doughnutChart'}))
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                asset_count += 1
                if asset_count > MAX_VISUAL_ASSETS:
                    raise ValueError('Use a presentation with at most 250 embedded images.')
                try:
                    with Image.open(io.BytesIO(shape.image.blob)) as im:
                        im = ImageOps.exif_transpose(im)
                        im.thumbnail((1200, 1200))
                        saved = assets / f'picture-{asset_count:04}.png'
                        im.convert('RGBA').save(saved)
                    output.pictures.append(saved)
                    info['picture'] = len(output.pictures)
                except (OSError, ValueError, Image.DecompressionBombError):
                    info['picture'] = 'visible in slide render only'

    slides = []
    for number, slide in enumerate(deck.slides, 1):
        check()
        title = slide.shapes.title
        out = Slide(number, title.text.strip() if title is not None else '')
        walk(slide.shapes, out)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                out.records.append({'kind': 'speaker_notes', 'text': notes})
        for relation in slide.part.rels.values():
            if relation.reltype.endswith('/diagramData') and not relation.is_external:
                diagram = etree.fromstring(relation.target_part.blob, etree.XMLParser(resolve_entities=False, no_network=True))
                for node in diagram.iter():
                    local = etree.QName(node).localname
                    if local == 'pt':
                        labels = [t.text for t in node.iter() if etree.QName(t).localname == 't' and t.text]
                        if labels:
                            out.records.append({'kind': 'diagram_node', 'id': node.get('modelId'), 'labels': labels})
                    elif local == 'cxn':
                        out.records.append({'kind': 'diagram_connection', 'from': node.get('srcId'), 'to': node.get('destId')})
        for node in slide._element.iter():
            if etree.QName(node).localname == 'oMath':
                tokens = [t.text or '' for t in node.iter() if etree.QName(t).localname == 't']
                out.records.append({'kind': 'equation', 'tokens': tokens, 'structure': math_tree(node)})
        if not out.title:
            out.title = next((item['text'] for item in out.records if item['kind'] == 'paragraph'), f'Slide {number}')
        slides.append(out)
    title = deck.core_properties.title or slides[0].title
    slides[0].records.insert(0, {'kind':'presentation_title','text':title})
    return title, slides
