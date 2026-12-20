import os,tempfile,time,sys,shutil,json
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
BASE=Path(__file__).resolve().parents[1];sys.path.insert(0,str(BASE))
SAMPLE = BASE / 'examples' / 'sample.pptx'
TEMP=tempfile.TemporaryDirectory();os.environ['MEDIAFORGE_DATA']=TEMP.name
from backend import app
from backend import auth as auth_module
from PIL import Image
@pytest.fixture(scope='module')
def clients():
 with pytest.MonkeyPatch.context() as patch:
  patch.setenv('MEDIAFORGE_SMTP_HOST', 'smtp.example.com')
  patch.setenv('MEDIAFORGE_SMTP_USERNAME', 'sender@example.com')
  patch.setenv('MEDIAFORGE_SMTP_APP_PASSWORD', 'test-only')
  sent = {}
  patch.setattr(auth_module, 'send_verification', lambda email, code, minutes: sent.update({email: code}))
  with TestClient(app.app) as a, TestClient(app.app) as b:
   for client, name, role in [(a, 'a', 'admin'), (b, 'b', 'user')]:
    email = f'{name}@example.com'
    response = client.post('/api/auth/register', json={'name': name, 'email': email, 'password': 'test-password'})
    assert response.status_code == 202
    assert client.get('/api/auth/profile').status_code == 401
    response = client.post('/api/auth/verify-email', json={'code': sent[email]})
    assert response.status_code == 200
    assert response.json()['role'] == role
   yield a, b
def wait(a,id):
 deadline = time.monotonic() + 180
 while time.monotonic() < deadline:
  j=a.get('/api/jobs/'+id).json()
  if j['status'] not in ('queued','running'):return j
  time.sleep(.3)
 pytest.fail(f'Job timed out: {j}')
def generate(a,mode,p=None,**kw):
 r=a.post('/api/jobs',data={'mode':mode,**kw},files={'file':(p.name,p.read_bytes())} if p else None);assert r.status_code==200,r.text;return r.json()['id']
def test_auth(clients):
 a,b=clients;assert TestClient(app.app).get('/api/projects').status_code==401;assert a.get('/api/admin/stats').status_code==200;assert b.get('/api/admin/stats').status_code==403;assert a.post('/api/auth/login',json={'email':'a@example.com','password':'bad'}).status_code==401;assert a.post('/api/auth/login',json={'email':'a@example.com','password':'test-password'}).status_code==200;assert a.post('/api/auth/logout',headers={'Origin':'https://other.example'}).status_code==403
def test_invalid(clients):
 a,_=clients;assert a.post('/api/jobs',data={'mode':'ppt-video'},files={'file':('bad.pptx',b'bad')}).status_code==400;assert a.post('/api/jobs',data={'mode':'text-video','prompt':''}).status_code==400

def test_separate_frontend_is_served(clients):
 a, _ = clients
 assert 'MediaForge Studio' in a.get('/').text
 for name in ('app.js', 'style.css', 'icons.svg', 'studio-workspace.jpg'):
  assert a.get('/static/' + name).status_code == 200
 assert a.get('/static/studio.sqlite3').status_code == 404

def test_removed_tools_are_rejected(clients):
 a,_=clients
 before = a.get('/api/projects').json()
 for mode in ('ppt-audio', 'audio-video', 'text-image', 'image-image', 'image-video'):
  response = a.post('/api/jobs', data={'mode': mode, 'prompt': 'A sample prompt'})
  assert response.status_code == 400
  assert response.json()['detail'] == 'Choose a valid tool.'
 assert a.get('/api/projects').json() == before
def test_ppt_video(clients):
 a,b=clients;p=SAMPLE;r=a.post('/api/slides/extract',files={'file':(p.name,p.read_bytes())});assert r.status_code==200
 id=generate(a,'ppt-video',p,scripts=json.dumps(['Slide '+str(i+1)+'.' for i in range(len(r.json()['scripts']))]),resolution='480',subtitles='true',wav='true');assert b.get('/api/jobs/'+id).status_code==404
 with a.websocket_connect('/ws/jobs/'+id) as ws:assert ws.receive_json()['id']==id
 j=wait(a,id);assert j['status']=='done',j;assert set(j['files'])=={'video.mp4','audio.mp3','audio.wav','script.txt','subtitles.srt'};assert a.get(f'/api/files/{id}/video.mp4').status_code==200;assert b.get(f'/api/files/{id}/video.mp4').status_code==404;assert a.patch('/api/projects/'+id,json={'name':'Narrated slides'}).json()['name']=='Narrated slides';assert any(x['id']==id for x in a.get('/api/projects').json())
 if os.getenv('MF_DEMO_DIR'):
  dest=Path(os.environ['MF_DEMO_DIR']);dest.mkdir(exist_ok=True)
  for name in j['files']:shutil.copy(app.DATA/id/name,dest/name)
def test_text_audio(clients):
 a,_=clients;id=generate(a,'text-audio',prompt='Welcome to MediaForge AI.',wav='true');j=wait(a,id);assert j['status']=='done',j;assert 'audio.wav' in j['files'];assert a.delete('/api/projects/'+id).status_code==200;assert a.get('/api/jobs/'+id).status_code==404
def test_text_video_motion(clients, monkeypatch):
 a,_=clients
 def generate_still(prompt, out, seed, opts):
  assert prompt == 'A river'
  Image.new('RGB', (512, 512), '#554299').save(out)
 monkeypatch.setattr(app, 'generate_video_still', generate_still)
 job = wait(a, generate(a, 'text-video', prompt='A river', seconds='2'))
 assert job['status'] == 'done', job
 assert set(job['files']) == {'image.png', 'video.mp4'}
 assert 1.9 <= app.duration(app.DATA / job['id'] / 'video.mp4') <= 2.1
def test_windows_cpu_prefers_openvino(monkeypatch, tmp_path):
 monkeypatch.delenv('IMAGE_MODEL', raising=False)
 monkeypatch.setattr(app.sys, 'platform', 'win32')
 torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
 monkeypatch.setattr(app, 'torch_runtime', lambda: (torch, None))
 monkeypatch.setattr(app.importlib.util, 'find_spec', lambda name: name == 'openvino_genai')
 def still(prompt, path, seed, opts):
  Image.new('RGB', (10, 10), '#426384').save(path)
 monkeypatch.setattr(app, 'generate_openvino_still', still)
 output = tmp_path / 'openvino.png'
 app.generate_video_still('A pond', output, 42, {})
 assert output.is_file()

def test_openvino_omits_negative_prompt_with_guidance_disabled(monkeypatch, tmp_path):
 class Pipeline:
  def generate(self, prompt, **settings):
   assert settings['guidance_scale'] == 1
   assert 'negative_prompt' not in settings
   return SimpleNamespace(data=[Image.new('RGB', (10, 10), '#426384')])
 monkeypatch.setitem(sys.modules, 'openvino_genai', SimpleNamespace(Text2ImagePipeline=Pipeline))
 monkeypatch.setitem(sys.modules, 'huggingface_hub', SimpleNamespace(snapshot_download=None))
 monkeypatch.setattr(app, 'PIPE', {'openvino': (False, Pipeline())})
 monkeypatch.setattr(app.Image, 'fromarray', lambda image: image)
 monkeypatch.setattr(app, 'check_openvino_image', lambda image: None)
 output = tmp_path / 'still.png'
 app.generate_openvino_still('A pond', output, 42, {'guidance': 1, 'negative': 'lettering', 'steps': 5})
 assert output.is_file()

def test_pdf(clients):
 a,_=clients;p=Path(TEMP.name)/'sample.pdf';Image.new('RGB',(640,480),'white').save(p);j=wait(a,generate(a,'ppt-video',p,resolution='480',rewrite='false'));assert j['status']=='done',j

@pytest.mark.parametrize('style', ['explainer', 'illustrated'])
def test_original_presentation_video(clients, monkeypatch, style):
 a, _ = clients
 sample = SAMPLE
 slides = app.slide_scripts(sample)
 artwork = []
 def plan(prompt, *, schema, options, progress, keep_alive):
  sections = json.loads(prompt.split('Presentation sections (JSON):\n', 1)[1])
  assert [excerpt['text'] for section in sections for excerpt in section] == [slide[:2000] for slide in slides]
  fields = schema['properties']['scenes']['items']['required']
  assert ('visual_prompt' in fields) == (style == 'illustrated')
  assert keep_alive == (0 if style == 'illustrated' else None)
  progress()
  scenes = [dict(title=f'Original section {i + 1}', points=['Explain the central idea'],
                 narration='This idea is introduced and explained.', visual_prompt=f'Topic artwork {i + 1}')
            for i in range(len(slides))]
  return json.dumps({'scenes': [{key: scene[key] for key in fields} for scene in scenes]})
 def still(prompt, out, seed, opts):
  artwork.append(prompt)
  Image.new('RGB', (512, 512), '#426384').save(out)
 def unexpected_render(*args):
  pytest.fail('Original scenes should not use rendered slides')
 monkeypatch.setattr(app, 'ollama', plan)
 monkeypatch.setattr(app, 'generate_video_still', still)
 monkeypatch.setattr(app, 'render_slides', unexpected_render)
 job = wait(a, generate(a, 'ppt-video', sample, ppt_visuals=style, resolution='480', ratio='9:16',
                        wav='true', subtitles='true'))
 assert job['status'] == 'done', job
 assert set(job['files']) == {'video.mp4', 'audio.mp3', 'audio.wav', 'script.txt', 'subtitles.srt'}
 assert artwork == ([f'Topic artwork {i + 1}' for i in range(len(slides))] if style == 'illustrated' else [])
 out = app.DATA / job['id']
 assert 'Original section 1' in (out / 'script.txt').read_text(encoding='utf-8')
 assert 'This idea is introduced' in (out / 'subtitles.srt').read_text(encoding='utf-8')
 assert abs(app.duration(out / 'video.mp4') - app.duration(out / 'audio.wav')) <= .08
 video_info = app.command([app.media_program('ffprobe') or 'ffprobe', '-v', 'error', '-show_streams',
                           '-of', 'json', out / 'video.mp4'])
 streams = json.loads(video_info)['streams']
 assert {stream['codec_type'] for stream in streams} == {'video', 'audio'}
 video = next(stream for stream in streams if stream['codec_type'] == 'video')
 assert (video['width'], video['height']) == (480, 854)

def test_storyboard_preserves_edited_narration():
 slides = [f'Topic {i}' for i in range(12)]
 edits = [f'Edited narration {i}' for i in range(12)]
 def plan(prompt, *, schema, options, progress, keep_alive):
  assert all(text in prompt for text in slides)
  assert 'narration' not in schema['properties']['scenes']['items']['required']
  return json.dumps({'scenes': [{'title': f'Scene {i}', 'points': ['A point']} for i in range(6)]})
 scenes = app.plan_scenes(slides, edits, 'English', 'brief', True, False, plan, None)
 assert [scene['narration'] for scene in scenes] == ['\n\n'.join(edits[i:i + 2]) for i in range(0, 12, 2)]

def test_disabled_video(clients):
 a,_=clients;j=wait(a,generate(a,'text-video',prompt='A river',engine='generative'));assert j['status']=='error';assert 'ENABLE_VIDEO_AI' in j['message']

def test_ai_explanation_pipeline(clients,monkeypatch):
 a,_=clients; calls=[]
 def fake(text,lang,context,detail):
  calls.append((text,lang,context,detail));return 'This concept is explained in a simple way.'
 monkeypatch.setattr(app,'ai_rewrite',fake)
 sample = SAMPLE
 response = a.post('/api/slides/extract', data={'rewrite': 'true', 'detail': 'detailed'},
                   files={'file': (sample.name, sample.read_bytes())})
 assert response.status_code == 200, response.text
 assert calls and all(x[1]=='English' and x[3]=='detailed' for x in calls)
 assert all('This concept is explained' in script for script in response.json()['scripts'])
