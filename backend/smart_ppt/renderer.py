from dataclasses import dataclass
import json
import importlib.util
import math
import shutil
import subprocess
import sys
import time

from PIL import Image

from .config import flag
from .template_engine import PALETTES, SceneRenderer, layout, picture_crop


VOICE = {
    'en': {'male': 'en-US-GuyNeural', 'female': 'en-US-JennyNeural'},
    'ta': {'male': 'ta-IN-ValluvarNeural', 'female': 'ta-IN-PallaviNeural'},
    'hi': {'male': 'hi-IN-MadhurNeural', 'female': 'hi-IN-SwaraNeural'},
}
MAX_SECONDS = 3600


@dataclass(frozen=True)
class Timing:
    scene: int
    beat: int
    first_frame: int
    frames: int
    spoken_seconds: float
    text: str


class Media:
    def __init__(self, ffmpeg, ffprobe, command, check):
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.command = command
        self.check = check

    def ff(self, *args, timeout=360):
        self.check()
        return self.command([self.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', *args], timeout=timeout)

    def probe(self, path):
        self.check()
        return json.loads(self.command([self.ffprobe, '-v', 'error', '-show_format', '-show_streams', '-of', 'json', path],
                                       timeout=20))


def synthesize(text, opts, target, speak, media):
    if opts['tts_provider'] == 'offline':
        speak(text, opts['language'], opts['speed'], target, voice=opts['voice'])
        return target
    source = target.with_suffix('.txt')
    source.write_text(text, encoding='utf-8')
    audio = target.with_suffix('.mp3')
    rate = round(100 * (opts['speed'] / 175 - 1))
    voice = VOICE[opts['language']]['male' if opts['voice'] == 'male' else 'female']
    try:
        media.command([sys.executable, '-m', 'edge_tts', '--voice', voice, f'--rate={rate:+d}%',
                       '--file', source, '--write-media', audio], timeout=55)
    except RuntimeError as exc:
        raise RuntimeError('Online narration failed. Check the optional Edge TTS installation or choose Offline.') from exc
    return audio


def audio_timeline(project, work, opts, fps, speak, media, update):
    timings, audio = [], []
    total = sum(len(scene.segments) for scene in project.scenes)
    cursor = 0
    for scene_index, scene in enumerate(project.scenes):
        for beat, segment in enumerate(scene.segments):
            index = len(timings)
            update(58 + int(index/total*19), f'Synthesizing and timing narration {index+1} of {total}')
            source = synthesize(segment.narration, opts, work / f'voice-{index:04}.wav', speak, media)
            normalized = work / f'voice-normal-{index:04}.wav'
            media.ff('-i', source, '-map', '0:a:0', '-af', 'loudnorm=I=-18:TP=-2:LRA=11',
                     '-ar', '48000', '-ac', '1', '-c:a', 'pcm_s16le', normalized)
            probe = media.probe(normalized)
            if not any(stream['codec_type']=='audio' for stream in probe.get('streams', [])):
                raise RuntimeError('Speech synthesis failed to produce an audio stream.')
            spoken = float(probe['format']['duration'])
            if not math.isfinite(spoken) or not .06 <= spoken <= 180:
                raise RuntimeError('Speech synthesis produced an invalid segment duration.')
            frames = math.ceil((spoken + .13) * fps)
            if (cursor + frames) / fps > MAX_SECONDS:
                raise ValueError('The narration exceeds one hour. Split this presentation into smaller projects.')
            padded = work / f'part-{index:04}.wav'
            samples = frames * (48000 // fps)
            media.ff('-i', normalized, '-af', f'apad=whole_len={samples}', '-c:a', 'pcm_s16le', padded)
            timings.append(Timing(scene_index, beat, cursor, frames, spoken, segment.narration))
            audio.append(padded)
            cursor += frames
    return timings, audio


def timestamp(seconds):
    millis = round(seconds*1000)
    return f'{millis//3600000:02}:{millis//60000%60:02}:{millis//1000%60:02},{millis%1000:03}'


def write_captions(timings, fps, path):
    path.write_text('\n\n'.join(
        f'{num}\n{timestamp(item.first_frame/fps)} --> {timestamp(item.first_frame/fps+item.spoken_seconds)}\n{item.text}'
        for num, item in enumerate(timings, 1)) + '\n', encoding='utf-8')


def manim_frames(scene, timings, size, fps, theme, work, media):
    if not flag('SMART_MANIM_ENABLED') or scene.demonstration != 'pythagoras':
        return None
    if importlib.util.find_spec('manim') is None:
        raise RuntimeError('Install the optional Manim package or turn off SMART_MANIM_ENABLED.')
    frames = sum(item.frames for item in timings)
    if frames > 3600:
        raise ValueError('The Manim demonstration exceeds its render limit. Use brief narration or turn off Manim.')
    folder = work/f'math-{scene.scene_id:04}'
    folder.mkdir()
    width, height = (int(n*part)//2*2 for n,part in zip(size,(.88,.58)))
    background, _, ink, *_ = PALETTES[theme]
    spec = folder/'animation.json'
    spec.write_text(json.dumps({'size':[width,height], 'fps':fps, 'background':background, 'ink':ink,
                                'seconds':[item.frames/fps for item in timings]}), encoding='utf-8')
    media.check()
    media.command([sys.executable, '-m', 'backend.smart_ppt.manim_scene', spec], timeout=240)
    clips = [path for path in (folder/'manim').rglob('pythagoras.mp4') if 'partial_movie_files' not in path.parts]
    if len(clips)!=1:
        raise RuntimeError('Manim did not produce the expected geometry animation.')
    media.ff('-i',clips[0],'-vf',f'fps={fps},tpad=stop_mode=clone:stop_duration=2',
             '-start_number','0','-frames:v',frames,'-q:v','4',folder/'frame-%05d.jpg')
    return folder


def encode_video(project, slides, timings, size, fps, wav, destination, work, media, update):
    width, height = size
    ffmpeg = [media.ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'rgb24',
              '-video_size', f'{width}x{height}', '-framerate', str(fps), '-i', 'pipe:0', '-i', wav,
              '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
              '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', destination]
    limit = time.monotonic() + max(300, 6*sum(item.frames for item in timings)/fps)
    overlays = {}
    if flag('SMART_MANIM_ENABLED'):
        for index, scene in enumerate(project.scenes):
            if scene.demonstration=='pythagoras':
                update(79, f'Rendering Manim geometry for scene {index+1}')
                items = [segment for segment in timings if segment.scene==index]
                overlays[index] = (manim_frames(scene,items,size,fps,project.theme,work,media), items[0].first_frame)
    with (work / 'encoder.log').open('w+b') as errors:
        process = subprocess.Popen(list(map(str, ffmpeg)), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=errors, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            current = None
            for index, item in enumerate(timings):
                scene = project.scenes[item.scene]
                if item.scene != current:
                    if current is not None:
                        picture_crop.cache_clear()
                    current = item.scene
                    pictures = slides[scene.source_slides[0]-1].pictures
                    asset = pictures[scene.picture-1] if scene.picture and scene.picture <= len(pictures) else None
                    renderer = SceneRenderer(scene, project, size, asset)
                update(80 + int(index/len(timings)*15),
                       f'Rendering synchronized animation for scene {item.scene+1} of {len(project.scenes)}, segment {item.beat+1}')
                for frame in range(item.frames):
                    if frame % 12 == 0:
                        media.check()
                        if time.monotonic() > limit:
                            raise RuntimeError('Animation rendering exceeded its time limit.')
                    overlay = None
                    if item.scene in overlays:
                        folder, first = overlays[item.scene]
                        with Image.open(folder/f'frame-{item.first_frame-first+frame:05}.jpg') as math_image:
                            overlay = math_image.convert('RGB')
                    image = renderer.render(item.beat, frame/fps, item.frames/fps, item.beat==0,
                                            item.beat==len(scene.segments)-1, overlay=overlay)
                    process.stdin.write(image.tobytes())
            process.stdin.close()
            if process.wait(timeout=45):
                raise RuntimeError('FFmpeg could not compose the animated video.')
        except (BrokenPipeError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError('FFmpeg stopped while rendering the animation. Verify available disk space and codecs.') from exc
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            if not process.stdin.closed:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass
            picture_crop.cache_clear()
            layout.cache_clear()


def validate(path, media, size, fps, seconds):
    probe = media.probe(path)
    video = next((st for st in probe['streams'] if st['codec_type']=='video'), None)
    audio = next((st for st in probe['streams'] if st['codec_type']=='audio'), None)
    if not video or not audio or video['codec_name']!='h264' or audio['codec_name']!='aac':
        raise RuntimeError('The rendered MP4 is missing its H.264 video or AAC narration.')
    if (video['width'],video['height']) != size:
        raise RuntimeError('The rendered video has the wrong dimensions.')
    tolerance = 1/fps + .045
    for stream in (video, audio):
        duration = float(stream.get('duration', 0))
        if not math.isfinite(duration) or abs(duration-seconds) > tolerance:
            raise RuntimeError('The rendered video and narration durations do not match.')
    media.ff('-xerror', '-i', path, '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-', timeout=max(90, seconds*2))


def render(project, slides, work, dest, opts, fps, speak, media, concat, update):
    timings, segments = audio_timeline(project, work, opts, fps, speak, media, update)
    update(78, 'Synchronizing animation frames, audio, and captions')
    audio_list = work / 'smart-audio.txt'
    concat(segments, audio_list)
    wav = (dest if opts['wav'] else work) / 'audio.wav'
    media.ff('-f', 'concat', '-safe', '1', '-i', audio_list, '-c:a', 'pcm_s16le', wav)
    movie = work / 'smart.mp4'
    encode_video(project, slides, timings, opts['dimensions'], fps, wav, movie, work, media, update)
    update(96, 'Validating MP4 streams and narration duration')
    total = timings[-1].first_frame + timings[-1].frames
    validate(movie, media, opts['dimensions'], fps, total/fps)
    data = project.model_dump(mode='json')
    data['fps'], data['duration'] = fps, total/fps
    for entry in timings:
        scene = data['scenes'][entry.scene]
        if entry.beat == 0:
            scene['start'] = entry.first_frame/fps
        beat = scene['segments'][entry.beat]
        beat['start'], beat['end'] = entry.first_frame/fps, (entry.first_frame+entry.frames)/fps
        beat['speech_end'] = entry.first_frame/fps+entry.spoken_seconds
        scene['duration'] = beat['end']-scene['start']
    (dest/'storyboard.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    (dest/'script.txt').write_text('\n\n'.join(f'{scene.topic}\n'+'\n'.join(s.narration for s in scene.segments)
                                              for scene in project.scenes), encoding='utf-8')
    if opts['subtitles']:
        write_captions(timings, fps, dest/'subtitles.srt')
    preview = next((scene for scene in project.scenes if scene.template in {
        'bar_chart', 'pie_chart', 'mathematics', 'network', 'science', 'stack', 'queue', 'flowchart'}), project.scenes[0])
    pictures = slides[preview.source_slides[0]-1].pictures
    picture = pictures[preview.picture-1] if preview.picture and preview.picture <= len(pictures) else None
    SceneRenderer(preview, project, opts['dimensions'], picture).save_svg(dest/'diagram.svg')
    media.ff('-i', wav, '-c:a', 'libmp3lame', '-q:a', '3', dest/'audio.mp3')
    # The job staging directory can be on a different drive from the user’s data.
    shutil.move(movie, dest/'video.mp4')
