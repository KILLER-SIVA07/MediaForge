import os
from dataclasses import dataclass
from urllib.parse import urlsplit


LANGUAGES = {'en': 'English', 'ta': 'Tamil', 'hi': 'Hindi'}
FPS_OPTIONS = {12, 15, 20, 24, 25, 30, 48, 50, 60}


def flag(name, default='false'):
    return os.getenv(name, default).lower() in {'1', 'true', 'yes', 'on'}


def enabled():
    return flag('SMART_PPT_ENABLED', 'true')


@dataclass(frozen=True)
class Settings:
    base_url: str
    model: str
    fps: int
    language: str
    resolution: str
    ratio: str
    tts: str
    allow_cloud: bool

    @classmethod
    def load(cls):
        if os.getenv('AI_PROVIDER', 'ollama') != 'ollama':
            raise ValueError('Smart Animated Video currently supports the local Ollama provider.')
        base_url = os.getenv('OLLAMA_BASE_URL', 'http://127.0.0.1:11434').rstrip('/')
        url = urlsplit(base_url)
        if (url.scheme not in {'http', 'https'} or url.hostname not in {'localhost', '127.0.0.1', '::1'}
                or url.username or url.password or url.path or url.query or url.fragment):
            raise ValueError('OLLAMA_BASE_URL must point to a loopback Ollama server.')
        model = os.getenv('OLLAMA_VISION_MODEL', 'qwen3-vl:4b').strip()
        if not model or ':cloud' in model.lower() or model.lower().endswith('-cloud') or '/' in model or len(model) > 100:
            raise ValueError('OLLAMA_VISION_MODEL must name an installed local model, such as qwen3-vl:4b.')
        language = os.getenv('DEFAULT_LANGUAGE', 'en')
        resolution = os.getenv('DEFAULT_RESOLUTION', '1280x720')
        dimensions = {'854x480': ('480', '16:9'), '1280x720': ('720', '16:9'), '1920x1080': ('1080', '16:9'),
                      '480x854': ('480', '9:16'), '720x1280': ('720', '9:16'), '1080x1920': ('1080', '9:16'),
                      '480x480': ('480', '1:1'), '720x720': ('720', '1:1'), '1080x1080': ('1080', '1:1')}
        tts = os.getenv('TTS_PROVIDER', 'offline')
        try:
            fps = int(os.getenv('DEFAULT_FPS', '24'))
        except ValueError as exc:
            raise ValueError('DEFAULT_FPS must be a supported frame rate, such as 24.') from exc
        if fps not in FPS_OPTIONS or language not in LANGUAGES or resolution not in dimensions or tts not in {'offline', 'edge'}:
            raise ValueError('Check DEFAULT_FPS, DEFAULT_LANGUAGE, DEFAULT_RESOLUTION, and TTS_PROVIDER.')
        quality, ratio = dimensions[resolution]
        return cls(base_url, model, fps, language, quality, ratio, tts, flag('ALLOW_CLOUD_PROCESSING'))
