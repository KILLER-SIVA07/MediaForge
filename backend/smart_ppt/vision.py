import base64
import io
import json
import time

from PIL import Image
from pydantic import ValidationError
import requests


def slide_image(path):
    with Image.open(path) as source:
        source.thumbnail((704, 704))
        output = io.BytesIO()
        source.convert('RGB').save(output, 'JPEG', quality=80)
    return base64.b64encode(output.getvalue()).decode('ascii')


class OllamaDirector:
    def __init__(self, settings, check):
        self.settings = settings
        self.check = check

    def ask(self, schema, system, prompt, image=None, tokens=900):
        for attempt in range(2):
            self.check()
            try:
                hint = '\nReturn a compact JSON object with short strings and exact enum names.' if attempt else ''
                reply = self.request(schema, system, prompt + hint, image, tokens + (560 if attempt else 0))
                return schema.model_validate_json(reply)
            except (ValidationError, json.JSONDecodeError, KeyError, TypeError):
                if attempt:
                    break
        raise RuntimeError(f'Ollama could not return a valid {schema.__name__}. Try brief narration or a larger local model.')

    def request(self, schema, system, prompt, image, tokens):
        user = {'role': 'user', 'content': prompt}
        if image:
            user['images'] = [image]
        model = self.settings.model.lower()
        # The Qwen3-VL thinking renderer closes its reasoning block when the assistant
        # turn is prefilled with content. This leaves the generation budget for JSON.
        prefill = model.startswith('qwen3-vl:') and ('thinking' in model or model in {
            'qwen3-vl:2b', 'qwen3-vl:4b', 'qwen3-vl:8b'})
        messages = [{'role': 'system', 'content': system}, user]
        if prefill:
            messages.append({'role': 'assistant', 'thinking': ' ', 'content': '\n'})
        payload = {'model': self.settings.model, 'messages': messages,
                   'format': schema.model_json_schema(), 'think': prefill, 'stream': True,
                   'options': {'temperature': .15, 'num_ctx': 8192, 'num_predict': tokens}}
        deadline = time.monotonic() + 300
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.post(self.settings.base_url + '/api/chat', json=payload, stream=True,
                                  allow_redirects=False, timeout=(5, 150)) as response:
                    if response.status_code == 404:
                        raise RuntimeError(f'Install the local vision model with ollama pull {self.settings.model}.')
                    if response.status_code != 200:
                        raise RuntimeError('Ollama could not run the vision model. Check its version and available memory.')
                    result = []
                    size = 0
                    for line in response.iter_lines(chunk_size=1024):
                        self.check()
                        if time.monotonic() > deadline:
                            raise RuntimeError('Local analysis exceeded its time limit. Try a shorter deck.')
                        if not line:
                            continue
                        part = json.loads(line)
                        if 'error' in part:
                            raise RuntimeError('Ollama interrupted analysis. Check local model memory and try again.')
                        piece = part.get('message', {}).get('content', '')
                        size += len(piece)
                        if size > 80_000:
                            raise RuntimeError('Ollama returned an oversized response.')
                        result.append(piece)
                        if part.get('done'):
                            return ''.join(result)
        except (requests.RequestException, TimeoutError) as exc:
            raise RuntimeError('Could not finish local Ollama analysis. Verify Ollama is running and try again.') from exc
        raise RuntimeError('Ollama closed the connection before sending a complete response.')
