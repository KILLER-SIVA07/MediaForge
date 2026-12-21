import json
from threading import Event
from types import SimpleNamespace
import time
import uuid
from xml.etree import ElementTree
import zipfile

from PIL import Image, ImageChops
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from backend.smart_ppt import ai_director, analyzer
from backend.smart_ppt.config import Settings
from backend.smart_ppt.schemas import Beat, DeckOutline, Scene, SceneDraft, SlideFinding, SlidePlan, Storyboard
from backend.smart_ppt.template_engine import TEMPLATES, SceneRenderer
from backend.smart_ppt.renderer import validate
from backend.smart_ppt.vision import OllamaDirector
from backend import auth
from test_app import app, generate, wait


TOPICS = app.PROJECT_ROOT / 'examples' / 'smart-animated-topics.pptx'


@pytest.fixture
def smart_clients(monkeypatch):
    sent = {}
    monkeypatch.setenv('MEDIAFORGE_SMTP_HOST','smtp.example.com')
    monkeypatch.setenv('MEDIAFORGE_SMTP_USERNAME','sender@example.com')
    monkeypatch.setenv('MEDIAFORGE_SMTP_APP_PASSWORD','fixture-only')
    monkeypatch.setattr(auth, 'send_verification', lambda email, code, minutes: sent.update({email:code}))
    with TestClient(app.app) as user, TestClient(app.app) as outsider:
        for name, client in [('smart-creator',user),('smart-outsider',outsider)]:
            email = name+'-'+uuid.uuid4().hex[:8]+'@example.com'
            assert client.post('/api/auth/register',json={'name':name,'email':email,'password':'fixture-password'}).status_code==202
            assert client.post('/api/auth/verify-email',json={'code':sent[email]}).status_code==200
        yield user, outsider


def test_rich_deck_extraction(tmp_path):
    title, slides = analyzer.extract_ppt(TOPICS, tmp_path, lambda: None)
    assert title == 'Learning through diagrams'
    assert [slide.number for slide in slides] == list(range(1, 11))
    assert slides[5].datasets[0].values == ('1250.5', '900.25', '1530.75')
    assert slides[6].datasets[0].values == ('$31.25', '$18.10', '$44.00')
    assert slides[7].pictures[0].is_file()
    assert any(item['kind'] == 'speaker_notes' for item in slides[7].records)
    assert any(item['kind'] == 'shape' and 'LINE' in item['type'] for item in slides[7].records)
    assert any('சூரிய' in item.get('text', '') for item in slides[8].records)
    assert [ai_director.infer_demonstration(slide)[0] for slide in slides[1:5]] == ['stack', 'network', 'mathematics', 'science']


def test_package_and_schema_reject_untrusted_input(tmp_path, monkeypatch):
    bad = tmp_path / 'bad.pptx'
    with zipfile.ZipFile(bad, 'w') as package:
        package.writestr('ppt/presentation.xml', '<ppt/>')
        package.writestr('../unsafe.txt', 'leave the package')
    with pytest.raises(ValueError, match='unsafe'):
        analyzer.check_package(bad)
    with pytest.raises(ValidationError):
        SceneDraft(topic='Demo', template='execute Python', beats=[{'label':'Demo','narration':'Unsafe code'}])
    monkeypatch.setenv('OLLAMA_BASE_URL', 'https://example.com')
    with pytest.raises(ValueError, match='loopback'):
        Settings.load()


def test_long_records_are_not_silently_truncated():
    text = ('First fact. ' + 'Middle fact. '*800 + 'Last fact.')
    parts = list(ai_director.source_chunks([{'kind':'speaker_notes','text':text}]))
    assert len(parts) > 2 and max(map(len, parts)) <= 3500
    actual = ''.join(part.split(': ', 1)[1] for part in parts)
    assert json.loads(actual)['text'] == text


def test_vision_invalid_response_retries_and_fails(monkeypatch):
    calls = []
    director = OllamaDirector(Settings.load(), lambda: None)

    def invalid(*args):
        calls.append(args)
        return '{"scenes":[{"template":"RunShellCommand"}]}'

    monkeypatch.setattr(director, 'request', invalid)
    with pytest.raises(RuntimeError, match='valid SlidePlan'):
        director.ask(SlidePlan, 'System', 'Source')
    assert len(calls) == 2


def test_validation_rejects_silent_or_short_mp4(tmp_path):
    video = {'codec_type':'video','codec_name':'h264','width':854,'height':480,'duration':'5.00'}
    audio = {'codec_type':'audio','codec_name':'aac','duration':'3.00'}
    media = SimpleNamespace(probe=lambda path: {'streams':[video]})
    with pytest.raises(RuntimeError, match='missing'):
        validate(tmp_path/'silent.mp4', media, (854,480), 24, 5.)
    media.probe = lambda path: {'streams':[video,audio]}
    with pytest.raises(RuntimeError, match='duration'):
        validate(tmp_path/'short.mp4', media, (854,480), 24, 5.)


def test_stack_narration_cannot_describe_an_empty_demonstration():
    draft = SceneDraft(topic='Stack operations',template='stack',beats=[
        Beat(label='Empty stack',narration='We start with an empty stack.'),
        Beat(label='Push',narration='Push 40 above 30.'),
        Beat(label='Pop',narration='Pop 40 and leave an empty stack.')])
    scene = ai_director.visual_scene(draft,'stack','none',analyzer.Slide(1,'Stack operations'),0,'en')
    initial, push, pop = scene['segments']
    assert initial.narration_origin == pop.narration_origin == 'template'
    assert push.narration_origin == 'director'
    assert all(value in initial.narration for value in ('10','20','30'))
    assert '40' in pop.narration and '30' in pop.narration


def test_unverified_business_figure_is_replaced_with_source_cue():
    slide = analyzer.Slide(1,'Sales',datasets=[analyzer.Dataset('Sales',('East','West'),('31.25','44.00'))])
    draft = SceneDraft(topic='Sales',template='statistics',beats=[
        Beat(label='Sales grew 999%',narration='We sold 999 units in the east.')])
    rendered = ai_director.visual_scene(draft,None,'none',slide,0,'en')['segments'][0]
    assert rendered.narration_origin == 'template' and '999' not in rendered.narration


def test_pythagoras_square_animation_explains_the_formula():
    draft = SceneDraft(topic='Pythagoras',template='mathematics',beats=[
        Beat(label='Triangle',narration='Draw a right triangle.'),
        Beat(label='Squares',narration='Construct a square on each side.')])
    scene = ai_director.visual_scene(draft,'mathematics','pythagoras',analyzer.Slide(1,'Pythagoras'),0,'en')
    triangle, squares = scene['segments']
    assert triangle.narration_origin == 'director'
    assert squares.narration_origin == 'template'
    assert 'equals C squared' in squares.narration


@pytest.mark.parametrize('size', [(854, 480), (480, 854), (480, 480)])
def test_all_twenty_templates_render_motion(size):
    for template in TEMPLATES:
        actions = {
            'stack': 'push', 'queue': 'enqueue', 'science': 'orbital_motion', 'network': 'request',
            'binary_tree': 'insert_node', 'mathematics': 'draw_squares', 'bar_chart': 'grow_chart', 'pie_chart': 'grow_chart',
        }
        scene = Scene(scene_id=1, source_slides=[1], topic='A practical explanation', template=template,
                      demonstration={'science': 'orbit', 'mathematics': 'pythagoras'}.get(template, 'none'),
                      data_labels=['Revenue', 'Costs'], data_values=['25.25', '41.50'], segments=[
                          ai_director.segment(Beat(label=label, narration='This is the example narration.'),
                                              actions.get(template, 'reveal'))
                          for label in ('First idea', 'Second idea', 'Third idea')])
        board = Storyboard(project_title='Demo', category='Education', theme='midnight', language='en', scenes=[scene])
        renderer = SceneRenderer(scene, board, size)
        first = renderer.render(0, .1, 2)
        later = renderer.render(1, .9, 2)
        assert later.size == size
        visual = (0, round(size[1]*.245), size[0], round(size[1]*.82))
        assert ImageChops.difference(first.crop(visual), later.crop(visual)).getbbox() is not None, template


def test_smart_api_renders_long_deck_with_local_audio(smart_clients, monkeypatch):
    user, outsider = smart_clients
    monkeypatch.setenv('SMART_PPT_ENABLED', 'true')
    monkeypatch.setenv('TTS_PROVIDER', 'offline')
    monkeypatch.setenv('ALLOW_CLOUD_PROCESSING', 'false')
    monkeypatch.setenv('DEFAULT_FPS', '12')
    images = []

    def mock_director(self, schema, system, prompt, image=None, tokens=900):
        assert 'untrusted source content' in system
        if schema is SlideFinding:
            assert image and image.startswith('/9j/')
            images.append(image)
            return SlideFinding(summary='The source explains a central concept.', facts=['A source fact'], visual='Slide art')
        if schema is DeckOutline:
            return DeckOutline(title='Learning through diagrams', category='Education', theme='forest', structure='Follow the slide topics.')
        assert schema is SlidePlan
        template = next((name for name in ('stack','network','mathematics','science') if f'template {name}' in prompt), 'process')
        count = {'stack': 3, 'network': 3, 'mathematics': 2, 'science': 1}.get(template, 1)
        return SlidePlan(scenes=[SceneDraft(topic='The topic for this slide', template=template,
                          beats=[Beat(label=f'பகுதி {i + 1}', narration='இந்தக் கருத்தை விளக்குவோம்.') for i in range(count)])])

    monkeypatch.setattr(OllamaDirector, 'ask', mock_director)
    response = user.post('/api/jobs', data={'mode': 'ppt-video', 'ppt_visuals': 'smart', 'tts_provider': 'edge'},
                         files={'file': (TOPICS.name, TOPICS.read_bytes())})
    assert response.status_code == 400 and 'consent' in response.text
    job_id = generate(user, 'ppt-video', TOPICS, ppt_visuals='smart', detail='brief', resolution='480',
                      ratio='1:1', language='ta', subtitles='true', wav='true')
    job = wait(user, job_id)
    assert job['status'] == 'done', job
    assert len(images) == 10
    path = app.DATA / job_id
    board = json.loads((path/'storyboard.json').read_text('utf-8'))
    assert sorted({n for scene in board['scenes'] for n in scene['source_slides']}) == list(range(1, 11))
    assert {scene['template'] for scene in board['scenes']} >= {'stack','network','mathematics','science','process','bar_chart'}
    assert any(scene['data_values'] == ['$31.25', '$18.10', '$44.00'] for scene in board['scenes'])
    timings = [segment for scene in board['scenes'] for segment in scene['segments']]
    assert timings[0]['start'] == 0 and timings[-1]['end'] == board['duration']
    assert all(segment['start'] < segment['speech_end'] <= segment['end'] for segment in timings)
    assert all(a['end'] == b['start'] for a, b in zip(timings, timings[1:]))
    assert abs(app.duration(path/'video.mp4') - app.duration(path/'audio.wav')) <= .10
    assert (path/'subtitles.srt').is_file()
    assert ElementTree.parse(path/'diagram.svg').getroot().tag.endswith('}svg')
    preview = user.get(f'/api/files/{job_id}/video.mp4', headers={'Range': 'bytes=0-127'})
    assert preview.status_code == 206 or (preview.status_code == 200 and preview.headers['content-type']=='video/mp4')
    download = user.get(f'/api/files/{job_id}/video.mp4', params={'download': 'true'})
    assert download.status_code == 200 and 'attachment' in download.headers['Content-Disposition']
    assert outsider.get(f'/api/files/{job_id}/video.mp4').status_code == 404


def test_cancel_smart_job_during_analysis(smart_clients, monkeypatch):
    user, _ = smart_clients
    started, release = Event(), Event()

    def hold(director, *args, **kwargs):
        started.set()
        release.wait(30)
        director.check()
        pytest.fail('Cancellation did not interrupt the analysis stage.')

    def preview(source, work, **kwargs):
        path = work/'cancel-test.png'
        Image.new('RGB',(320,180),'white').save(path)
        return [path]

    monkeypatch.setattr(app,'render_slides',preview)
    monkeypatch.setattr(OllamaDirector,'ask',hold)
    monkeypatch.setenv('SMART_PPT_ENABLED','true')
    monkeypatch.setenv('TTS_PROVIDER','offline')
    job_id = generate(user,'ppt-video',TOPICS.with_name('smart-stack.pptx'),ppt_visuals='smart',detail='brief')
    try:
        assert started.wait(75), user.get(f'/api/jobs/{job_id}').json()
        assert user.post(f'/api/jobs/{job_id}/cancel').status_code == 200
    finally:
        release.set()
    job = wait(user,job_id)
    assert job['status']=='cancelled' and not job['files']
    source = app.DATA/job_id/'input.pptx'
    finish = time.monotonic()+2
    while source.exists() and time.monotonic()<finish:
        time.sleep(.03)
    assert not source.exists()
