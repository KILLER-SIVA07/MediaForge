from contextlib import closing
import os
import zipfile

from lxml.etree import XMLSyntaxError

from .ai_director import analyze, plan
from .analyzer import SLIDE_LIMIT, Slide, extract_ppt
from .renderer import Media, render
from .vision import OllamaDirector


def extract_pdf(source, open_pdf, check):
    with source.open('rb') as upload:
        if upload.read(5) != b'%PDF-':
            raise ValueError('This file has no PDF signature.')
    result = []
    with open_pdf(source) as doc:
        if not 1 <= len(doc) <= SLIDE_LIMIT:
            raise ValueError(f'Use a PDF with 1–{SLIDE_LIMIT} pages.')
        for i, page in enumerate(doc, 1):
            check()
            with closing(page), closing(page.get_textpage()) as text:
                lines = [line for line in text.get_text_bounded().splitlines() if line.strip()]
            result.append(Slide(i, lines[0] if lines else f'Page {i}',
                                [{'kind': 'paragraph', 'text': line} for line in lines]))
    return result[0].title, result


def smart_video(job, source, work, dest, opts, studio):
    settings = opts['smart_config']

    def check():
        studio.check_cancelled(job)

    def progress(percent, label):
        studio.update(job, percent, label)

    progress(7, 'Extracting slide text, notes, shapes, pictures, tables, and exact chart data')
    try:
        if source.suffix == '.pdf':
            title, slides = extract_pdf(source, studio.open_pdf, check)
        else:
            title, slides = extract_ppt(source, work, check)
    except (zipfile.BadZipFile, XMLSyntaxError, KeyError) as exc:
        raise ValueError('The presentation could not be read. Export it as a clean PPTX and try again.') from exc
    progress(11, 'Rendering source slides for multimodal analysis')
    images = studio.render_slides(source, work, max_side=1400, expected=len(slides), check=check)
    director = OllamaDirector(settings, check)
    notes = analyze(slides, images, director.ask, progress)
    project = plan(title, slides, notes, opts['language'], opts['detail'], director.ask, progress)
    progress(57, f'Preparing visuals and animation actions for {len(project.scenes)} scenes')
    ffmpeg = os.getenv('FFMPEG_PATH') or studio.media_program('ffmpeg') or 'ffmpeg'
    ffprobe = os.getenv('FFPROBE_PATH') or studio.media_program('ffprobe') or 'ffprobe'
    if ffmpeg == 'ffmpeg':
        ffmpeg = studio.media_program(ffmpeg) or ffmpeg
    if ffprobe == 'ffprobe':
        ffprobe = studio.media_program(ffprobe) or ffprobe
    media = Media(ffmpeg, ffprobe, studio.command, check)
    render(project, slides, work, dest, opts, settings.fps, studio.speak, media, studio.concat_files, progress)
