const $ = id => document.getElementById(id);
const SVG = 'http://www.w3.org/2000/svg';

function icon(name) {
  const svg = document.createElementNS(SVG, 'svg');
  const use = document.createElementNS(SVG, 'use');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '/static/icons.svg#' + name);
  svg.append(use);
  return svg;
}

const modes = [
  {id: 'ppt-video', title: 'PPT to video', icon: 'presentation', hint: 'From PPTX or PDF', format: 'MP4', output: 'video',
   description: 'Upload a presentation and choose how to turn it into a narrated video.'},
  {id: 'text-video', title: 'Text to video', icon: 'film', hint: 'From a written prompt', format: 'MP4', output: 'video',
   description: 'Describe the clip you want to create.'},
  {id: 'text-audio', title: 'Text to audio', icon: 'mic', hint: 'Narration from text', format: 'MP3', output: 'audio',
   description: 'Convert written text into a spoken recording.'},
  {id: 'script', title: 'Script writer', icon: 'file-pen-line', hint: 'Draft and export text', format: 'TXT', output: 'script',
   description: 'Start with a topic and choose a script style.'},
];

const pageTitles = {studio: 'Studio', projects: 'Projects', system: 'System & models', admin: 'Administration'};
const presentationNotices = {
  smart: 'Local AI interprets each slide and creates animated explanations with synchronized narration.',
  explainer: 'Ollama builds a storyboard from your presentation. The export includes a narrated video and a separate audio track.',
  illustrated: 'A local image model creates original artwork for each scene. On CPU, this can take several minutes per scene.',
  slides: 'Use the uploaded slides as the visuals. Download the narrated video and the audio track separately.',
};
const statusLabels = {queued: 'Queued', running: 'Running', done: 'Complete', error: 'Failed', cancelled: 'Cancelled'};
const drafts = new Map();
let mode = modes[0];
let selectedFile = null;
let busy = false;
let previewBusy = false;
let activeJob = null;
let authStage = 'login';
let verification = null;
let authBusy = false;
let resendTimer;
let resendAt = 0;
let projects = [];
let epoch = 0;
let smartSettings = null;
let smartDefaultsApplied = false;

async function api(url, options) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => null);
  if (response.status === 401 && !url.startsWith('/api/auth/') && !$('shell').hidden) {
    endSession();
    showAuthError(new Error('Your session ended. Sign in again to continue.'));
  }
  if (!response.ok || !data) {
    throw Error(typeof data?.detail === 'string' ? data.detail : 'The request could not be completed.');
  }
  return data;
}

function json(method, body) {
  return {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
}

function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { $('toast').hidden = true; }, 4500);
}

function showError(message) {
  $('error').textContent = message;
  $('error').hidden = false;
}

function authMode() {
  const register = authStage === 'register';
  const verify = authStage === 'verify';
  $('authTitle').textContent = verify ? 'Verify your email' : register ? 'Create an account' : 'Sign in';
  $('authIntro').textContent = verify ? `Enter the six-digit code sent to ${verification.email}.` :
    register ? 'Enter your email address. We’ll send a code to that inbox to confirm your account.' : 'Open your studio and saved projects.';
  $('authSubmit').textContent = verify ? 'Verify email' : register ? 'Send verification code' : 'Sign in';
  $('authToggle').textContent = verify ? 'Back to sign in' : register ? 'Already have an account? Sign in' : 'Create an account';
  $('nameField').hidden = !register;
  $('name').disabled = !register;
  $('name').required = register;
  $('emailField').hidden = verify;
  $('email').disabled = verify;
  $('passwordField').hidden = verify;
  $('password').disabled = verify;
  $('password').minLength = register ? 8 : 0;
  $('password').autocomplete = register ? 'new-password' : 'current-password';
  $('verificationField').hidden = !verify;
  $('verificationCode').disabled = !verify;
  $('resendCode').hidden = !verify;
  $('authError').hidden = true;
  $('authStatus').hidden = true;
  updateAuthControls();
}

function updateAuthControls() {
  clearTimeout(resendTimer);
  $('authSubmit').disabled = authBusy;
  $('authToggle').disabled = authBusy;
  if (authStage !== 'verify') return;
  const remaining = Math.max(0, Math.ceil((resendAt - Date.now()) / 1000));
  $('resendCode').disabled = authBusy || remaining > 0;
  $('resendCode').textContent = remaining ? `Resend code in ${remaining}s` : 'Resend code';
  if (remaining) resendTimer = setTimeout(updateAuthControls, 1000);
}

function showVerification(data) {
  verification = data;
  authStage = 'verify';
  resendAt = Date.now() + data.resend_after * 1000;
  $('verificationCode').value = '';
  showAuth();
  $('verificationCode').focus();
}

function showAuthError(error) {
  $('authError').textContent = error.message;
  $('authError').hidden = false;
}

function showAuth() {
  $('shell').hidden = true;
  $('auth').hidden = false;
  authMode();
}

function showShell(user) {
  authStage = 'login';
  verification = null;
  clearTimeout(resendTimer);
  $('authForm').reset();
  $('auth').hidden = true;
  $('shell').hidden = false;
  $('userName').textContent = user.name;
  $('avatar').textContent = user.name.slice(0, 1).toUpperCase();
  $('adminNav').hidden = user.role !== 'admin';
  page('studio');
  api('/api/smart-ppt/settings').then(settings => {
    smartSettings = settings;
    const option = $('ppt_visuals').querySelector('[value="smart"]');
    option.disabled = !settings.enabled;
    if (option.disabled && option.selected) $('ppt_visuals').value = 'explainer';
    updateOptions();
  }).catch(() => {});
}

function endSession() {
  epoch++;
  busy = false;
  previewBusy = false;
  activeJob = null;
  projects = [];
  $('projectList').replaceChildren();
  $('results').replaceChildren();
  $('progress').hidden = true;
  $('outputProject').hidden = true;
  $('empty').hidden = false;
  $('form').reset();
  drafts.clear();
  setFile(null);
  select(modes[0]);
  updateButtons();
  authStage = 'login';
  showAuth();
  $('email').focus();
}

function setDrawer(open) {
  $('sidebar').classList.toggle('open', open);
  $('drawerShade').hidden = !open;
  $('menu').setAttribute('aria-expanded', String(open));
  $('menu').setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
}

function closeDrawer() {
  setDrawer(false);
  $('menu').focus();
}

function page(name, scroll = true) {
  for (const id of Object.keys(pageTitles)) $(id).hidden = id !== name;
  $('crumb').textContent = pageTitles[name];
  document.querySelectorAll('.nav[data-page]').forEach(button => {
    const current = button.dataset.page === name;
    button.classList.toggle('active', current);
    if (current) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  setDrawer(false);
  if (scroll) window.scrollTo({top: 0, behavior: 'instant'});
  if (name === 'projects') loadProjects();
  if (name === 'system') loadStats('capabilities', '/api/system/capabilities');
  if (name === 'admin') loadStats('stats', '/api/admin/stats');
}

function setTheme(theme) {
  document.body.dataset.theme = theme;
  const dark = theme === 'dark';
  const label = dark ? 'Switch to light theme' : 'Switch to dark theme';
  $('theme').replaceChildren(icon(dark ? 'sun' : 'moon'));
  $('theme').setAttribute('aria-label', label);
  $('theme').title = label;
}

function makeButtons() {
  for (const tool of modes) {
    for (const parent of ['navTools', 'tools']) {
      const rail = parent === 'navTools';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = rail ? 'nav' : 'tool';
      button.dataset.mode = tool.id;
      if (rail) {
        button.append(icon(tool.icon), tool.title);
      } else {
        const symbol = document.createElement('span');
        symbol.className = 'tool-icon';
        symbol.append(icon(tool.icon));
        const text = document.createElement('span');
        text.className = 'tool-text';
        const title = document.createElement('strong');
        title.textContent = tool.title;
        const hint = document.createElement('small');
        hint.textContent = tool.hint;
        text.append(title, hint);
        button.append(symbol, text);
      }
      button.onclick = () => {
        if (busy) return;
        page('studio', false);
        select(tool);
        $('workspace').scrollIntoView({block: 'start'});
        $('modeTitle').focus({preventScroll: true});
      };
      $(parent).append(button);
    }
    const option = document.createElement('option');
    option.value = tool.id;
    option.textContent = tool.title;
    $('filter').append(option);
  }
}

function updateOptions() {
  const ppt = mode.id === 'ppt-video';
  const video = mode.id === 'text-video';
  const audio = mode.id === 'text-audio';
  const script = mode.id === 'script';
  const generative = video && $('engine').value === 'generative';
  const style = $('ppt_visuals').value;
  const illustrated = ppt && style === 'illustrated';
  const smart = ppt && style === 'smart';
  if (smart && smartSettings?.enabled && !smartDefaultsApplied) {
    $('language').value = smartSettings.language;
    $('resolution').value = smartSettings.resolution;
    $('ratio').value = smartSettings.ratio;
    $('tts_provider').value = smartSettings.tts_provider;
    smartDefaultsApplied = true;
  }

  $('uploadGroup').hidden = !ppt;
  $('promptGroup').hidden = ppt;
  $('promptLabel').textContent = audio ? 'Text to narrate' : script ? 'Script topic' : 'Video prompt';
  $('prompt').placeholder = audio ? 'Paste the text you want to hear…' : script ? 'What is your script about?' : 'Describe the clip you want to create…';
  $('voiceOptions').hidden = !(ppt || audio || script);
  $('languageLabel').textContent = script ? 'Language' : 'Voice language';
  $('speed').parentElement.hidden = script;
  $('pptOptions').hidden = !ppt;
  $('wavGroup').hidden = !(ppt || audio);
  $('engineGroup').hidden = !video;
  $('motionOptions').hidden = !video || generative;
  $('aiOptions').hidden = !(video || illustrated);
  $('negativeGroup').hidden = generative;
  $('scriptGroup').hidden = !script;
  $('extract').hidden = !ppt || !selectedFile || smart;
  $('scripts').hidden = smart;
  $('rewrite').parentElement.hidden = smart;
  $('smartVoice').hidden = !smart;
  $('edgeOption').hidden = $('edgeOption').disabled = !smartSettings?.allow_online_voice;
  $('consentGroup').hidden = !smart || $('tts_provider').value !== 'edge';
  $('clearFile').hidden = !ppt || !selectedFile;

  let notice = presentationNotices[style];
  if (video) {
    notice = generative
      ? 'Generative video requires CUDA and creates a clip of about six seconds.'
      : 'A locally generated image becomes a short camera-motion clip.';
  } else if (audio) {
    notice = 'Available voices depend on the speech engines installed on this computer.';
  } else if (script) {
    notice = 'Script writing requires Ollama.';
  }
  $('notice').textContent = notice;
}

function select(tool) {
  drafts.set(mode.id, {name: $('projectName').value, prompt: $('prompt').value});
  mode = tool;
  const draft = drafts.get(tool.id);
  $('projectName').value = draft?.name ?? '';
  $('prompt').value = draft?.prompt ?? '';
  $('modeTitle').textContent = tool.title;
  $('modeDesc').textContent = tool.description;
  $('format').textContent = tool.format;
  $('generateLabel').textContent = 'Generate ' + tool.output;
  $('emptyText').textContent = {
    video: 'Your video preview will appear here.',
    audio: 'Your audio preview will appear here.',
    script: 'Your draft will appear here.',
  }[tool.output];
  $('empty').querySelector('svg').replaceWith(icon(tool.output === 'video' ? 'play' : tool.icon));
  $('error').hidden = true;
  document.querySelectorAll('[data-mode]').forEach(button => {
    const current = button.dataset.mode === tool.id;
    button.classList.toggle('active', current);
    button.setAttribute('aria-pressed', String(current));
  });
  updateOptions();
}

function setFile(file) {
  if (file && (!/\.(pptx|pdf)$/i.test(file.name) || !file.size || file.size > 40 * 1024 * 1024)) {
    showError('Choose a PPTX or PDF file up to 40 MB.');
    $('file').value = '';
    return;
  }
  selectedFile = file;
  if (!file) $('file').value = '';
  $('drop').classList.toggle('has-file', Boolean(file));
  $('fileTitle').textContent = file ? file.name : 'Browse or drop a presentation';
  $('fileHelp').textContent = file ? (file.size / 1048576).toFixed(2) + ' MB · Click to replace' : 'PPTX or PDF · Up to 40 MB';
  $('drop').querySelector('svg').replaceWith(icon(file ? 'file-text' : 'upload'));
  $('scripts').replaceChildren();
  $('error').hidden = true;
  updateOptions();
}

function updateButtons() {
  $('generate').disabled = busy || previewBusy;
  $('file').disabled = busy;
  $('extract').disabled = busy || previewBusy;
  $('clearFile').disabled = busy;
  document.querySelectorAll('[data-mode]').forEach(button => { button.disabled = busy; });
}

async function extractNarration() {
  if (!selectedFile || busy || previewBusy) return;
  const file = selectedFile;
  const data = new FormData();
  data.set('file', file);
  data.set('rewrite', String($('rewrite').checked));
  data.set('language', $('language').value);
  data.set('detail', $('detail').value);
  previewBusy = true;
  updateButtons();
  $('extract').textContent = 'Reading presentation…';
  try {
    const result = await api('/api/slides/extract', {method: 'POST', body: data});
    if (selectedFile !== file) return;
    $('scripts').replaceChildren();
    result.scripts.forEach((text, index) => {
      const label = document.createElement('label');
      label.textContent = 'Slide ' + (index + 1) + ' narration';
      const input = document.createElement('textarea');
      input.rows = 3;
      input.maxLength = 5000;
      input.value = text;
      label.append(input);
      $('scripts').append(label);
    });
    if (mode.id === 'ppt-video') {
      $('scripts').querySelector('textarea')?.focus();
      toast('Narration ready to edit.');
    }
  } catch (error) {
    if (selectedFile === file && mode.id === 'ppt-video') showError(error.message);
  } finally {
    previewBusy = false;
    $('extract').textContent = 'Edit narration';
    updateButtons();
  }
}

async function showFiles(job) {
  const results = $('results');
  results.replaceChildren();
  $('empty').hidden = true;
  $('outputProject').textContent = job.name;
  $('outputProject').hidden = !job.name;
  const order = ['video.mp4', 'image.png', 'diagram.svg', 'audio.mp3', 'audio.wav', 'script.txt', 'subtitles.srt', 'storyboard.json'];
  const files = [...job.files].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  for (const name of files) {
    const url = '/api/files/' + encodeURIComponent(job.id) + '/' + encodeURIComponent(name);
    const wrap = document.createElement('div');
    wrap.className = 'media';
    const bar = document.createElement('div');
    bar.className = 'media-top';
    const title = document.createElement('strong');
    title.textContent = name;
    const download = document.createElement('a');
    download.href = url + '?download=true';
    download.download = name;
    download.setAttribute('aria-label', 'Download ' + name);
    download.append(icon('download'), 'Download');
    bar.append(title, download);
    const ext = name.split('.').pop();
    if (ext === 'json') {
      wrap.append(bar);
      results.append(wrap);
      continue;
    }
    const player = document.createElement({mp4: 'video', mp3: 'audio', wav: 'audio', png: 'img', svg: 'img'}[ext] ?? 'pre');
    if (player.tagName === 'PRE') {
      player.textContent = 'Loading preview…';
      fetch(url).then(response => response.ok ? response.text() : 'Preview unavailable')
        .then(text => { player.textContent = text; })
        .catch(() => { player.textContent = 'Preview unavailable'; });
    } else {
      player.src = url;
      if (player.tagName === 'IMG') player.alt = ext === 'svg' ? 'Generated presentation diagram' : 'Generated video artwork';
      else {
        player.controls = true;
        player.preload = 'metadata';
        if (player.tagName === 'VIDEO') player.playsInline = true;
      }
    }
    wrap.append(bar, player);
    if (name === 'video.mp4' && files.includes('storyboard.json')) {
      addSceneTimeline(player, wrap, job.id).catch(() => {});
    }
    results.append(wrap);
  }
}

async function addSceneTimeline(video, wrapper, id) {
  const storyboard = await api('/api/files/' + encodeURIComponent(id) + '/storyboard.json');
  if (!wrapper.isConnected || !storyboard.scenes?.length || !Number.isFinite(storyboard.duration)) return;
  const canvas = document.createElement('canvas');
  canvas.width = 840;
  canvas.height = 32;
  canvas.className = 'scene-timeline';
  canvas.setAttribute('aria-hidden', 'true');
  const controls = document.createElement('div');
  controls.className = 'scene-controls';
  const label = document.createElement('label');
  label.textContent = 'Scene';
  const select = document.createElement('select');
  for (const scene of storyboard.scenes) {
    const option = document.createElement('option');
    option.value = String(scene.start);
    option.textContent = scene.topic;
    select.append(option);
  }
  const cue = document.createElement('p');
  cue.className = 'muted';
  label.append(select);
  controls.append(label, canvas, cue);
  wrapper.append(controls);
  select.onchange = () => { if (video.readyState) video.currentTime = Number(select.value); };
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  canvas.onclick = event => {
    if (!video.readyState) return;
    const phase = event.offsetX / canvas.clientWidth;
    video.currentTime = Math.min(video.duration, Math.max(0, storyboard.duration * phase));
  };
  const draw = () => {
    const duration = storyboard.duration;
    const time = video.currentTime;
    const active = storyboard.scenes.findLastIndex(scene => scene.start <= time);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const [index, scene] of storyboard.scenes.entries()) {
      const left = scene.start / duration * canvas.width;
      const width = scene.duration / duration * canvas.width;
      ctx.fillStyle = index === active ? '#48a993' : index % 2 ? '#607588' : '#40586b';
      ctx.fillRect(left, 7, Math.max(1, width - 2), 18);
    }
    ctx.fillStyle = '#f1ba59';
    ctx.fillRect(Math.min(canvas.width - 3, time / duration * canvas.width), 3, 3, 26);
    const scene = storyboard.scenes[Math.max(0, active)];
    if (document.activeElement !== select && active >= 0) select.selectedIndex = active;
    const segment = scene.segments.findLast(item => item.start <= time);
    cue.textContent = segment?.visual_action.label ?? scene.topic;
  };
  video.addEventListener('timeupdate', draw);
  video.addEventListener('loadedmetadata', draw);
  draw();
}

function updateProgress(job) {
  $('bar').value = job.progress;
  $('percent').textContent = job.progress + '%';
  if ($('progressText').textContent !== job.message) $('progressText').textContent = job.message;
  $('cancel').hidden = !['queued', 'running'].includes(job.status);
}

async function follow(id, run) {
  let final = null;
  try {
    final = await new Promise(resolve => {
      const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const socket = new WebSocket(protocol + '//' + location.host + '/ws/jobs/' + encodeURIComponent(id));
      socket.onerror = () => resolve(null);
      socket.onclose = () => resolve(null);
      socket.onmessage = event => {
        if (run !== epoch) {
          socket.close();
          resolve(null);
          return;
        }
        const job = JSON.parse(event.data);
        updateProgress(job);
        if (!['queued', 'running'].includes(job.status)) {
          resolve(job);
          socket.close();
        }
      };
    });
  } catch {
    // Poll if WebSockets are unavailable.
  }
  while (!final && run === epoch) {
    const job = await api('/api/jobs/' + encodeURIComponent(id));
    updateProgress(job);
    if (!['queued', 'running'].includes(job.status)) return job;
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  return final;
}

function jobForm() {
  const data = new FormData();
  data.set('mode', mode.id);
  data.set('name', $('projectName').value);
  if (mode.id === 'ppt-video') {
    if (!selectedFile) throw Error('Choose a presentation to upload.');
    data.set('file', selectedFile);
    const scripts = $('scripts').hidden ? [] : [...$('scripts').querySelectorAll('textarea')].map(input => input.value.trim());
    if (scripts.some(text => !text)) throw Error('Fill in the narration for each slide or extract it again.');
    if (scripts.length) data.set('scripts', JSON.stringify(scripts));
  } else {
    const prompt = $('prompt').value.trim();
    if (!prompt) throw Error('Enter a prompt or text.');
    data.set('prompt', prompt);
  }
  const fields = ['language', 'speed', 'seconds', 'seed', 'steps', 'guidance', 'negative', 'resolution',
                  'ratio', 'engine', 'ppt_visuals', 'script_type', 'detail', 'rewrite', 'subtitles', 'wav',
                  'voice', 'tts_provider', 'cloud_consent'];
  for (const name of fields) {
    const input = $(name);
    if (input.closest('[hidden]')) continue;
    if (!input.checkValidity()) {
      const details = input.closest('details');
      if (details) details.open = true;
      input.reportValidity();
      return null;
    }
    data.set(name, input.type === 'checkbox' ? String(input.checked) : input.value);
  }
  return data;
}

function button(label, glyph, action) {
  const control = document.createElement('button');
  control.type = 'button';
  control.className = 'secondary small';
  control.append(icon(glyph), label);
  control.onclick = action;
  return control;
}

function renderProjects() {
  const root = $('projectList');
  root.replaceChildren();
  const query = $('search').value.trim().toLowerCase();
  const type = $('filter').value;
  const filtered = projects.filter(job => job.name.toLowerCase().includes(query) && (!type || job.mode === type));
  for (const job of filtered) {
    const tool = modes.find(item => item.id === job.mode);
    const card = document.createElement('article');
    card.className = 'project';
    const info = document.createElement('div');
    info.className = 'project-info';
    const symbol = document.createElement('span');
    symbol.className = 'tool-icon';
    symbol.append(icon(tool?.icon ?? 'file-text'));
    const text = document.createElement('div');
    text.className = 'project-text';
    const title = document.createElement('h3');
    title.textContent = job.name;
    const detail = document.createElement('small');
    const date = new Date(job.created * 1000).toLocaleDateString(undefined, {month: 'short', day: 'numeric', year: 'numeric'});
    detail.textContent = [tool?.title ?? job.mode, statusLabels[job.status] ?? job.status, date].join(' · ');
    text.append(title, detail);
    info.append(symbol, text);
    const actions = document.createElement('div');
    actions.className = 'project-actions';
    if (job.status === 'done') actions.append(button('Open', 'arrow-right', async () => {
      if (busy) { toast('Finish the current generation first.'); return; }
      page('studio', false);
      $('progress').hidden = true;
      await showFiles(job);
      $('workspace').scrollIntoView({block: 'start'});
    }));
    actions.append(button('Rename', 'pencil', async () => {
      const name = prompt('Project name', job.name);
      if (!name?.trim()) return;
      try {
        await api('/api/projects/' + encodeURIComponent(job.id), json('PATCH', {name}));
        await loadProjects();
      } catch (error) { toast(error.message); }
    }));
    if (['running', 'queued'].includes(job.status)) {
      actions.append(button('Cancel', 'x', async () => {
        try {
          await api('/api/jobs/' + encodeURIComponent(job.id) + '/cancel', {method: 'POST'});
          toast('Cancellation requested.');
          await loadProjects();
        } catch (error) { toast(error.message); }
      }));
    } else {
      actions.append(button('Delete', 'trash-2', async () => {
        if (!confirm('Permanently delete this project and its files?')) return;
        try {
          await api('/api/projects/' + encodeURIComponent(job.id), {method: 'DELETE'});
          await loadProjects();
        } catch (error) { toast(error.message); }
      }));
    }
    card.append(info, actions);
    root.append(card);
  }
  if (!filtered.length) {
    const empty = document.createElement('p');
    empty.className = 'project-empty';
    empty.textContent = projects.length ? 'No projects match your search.' : 'Generated projects will appear here.';
    root.append(empty);
  }
}

async function loadProjects() {
  const activeEpoch = epoch;
  try {
    const result = await api('/api/projects');
    if (activeEpoch !== epoch) return;
    projects = result;
    renderProjects();
  } catch (error) { toast(error.message); }
}

const statLabels = {
  ffmpeg: 'FFmpeg and ffprobe', libreoffice: 'LibreOffice', speech: 'Speech engine', diffusers: 'Diffusers',
  openvino: 'OpenVINO', cuda: 'CUDA', video_enabled: 'Generative video', ollama_url: 'Ollama address',
  disk_free_gb: 'Free disk space', users: 'Accounts', total_jobs: 'Total jobs', completed: 'Completed',
  failed: 'Failed', active: 'Active',
};

async function loadStats(id, url) {
  try {
    const data = await api(url);
    const cards = Object.entries(data).map(([key, value]) => {
      const card = document.createElement('div');
      card.className = 'stat';
      const label = document.createElement('small');
      label.textContent = statLabels[key] ?? key.replaceAll('_', ' ');
      const count = document.createElement('strong');
      if (typeof value === 'boolean') card.dataset.enabled = String(value);
      count.textContent = typeof value === 'boolean'
        ? (key === 'video_enabled' ? (value ? 'Enabled' : 'Disabled') : (value ? 'Detected' : 'Unavailable'))
        : String(value) + (key === 'disk_free_gb' ? ' GB' : '');
      card.append(label, count);
      return card;
    });
    $(id).replaceChildren(...cards);
  } catch (error) { toast(error.message); }
}

$('authToggle').onclick = async () => {
  if (authStage === 'verify') {
    authBusy = true;
    updateAuthControls();
    try {
      await api('/api/auth/cancel-verification', {method: 'POST'});
      authStage = 'login';
      verification = null;
    } catch (error) {
      showAuthError(error);
      return;
    } finally {
      authBusy = false;
      updateAuthControls();
    }
  } else {
    authStage = authStage === 'register' ? 'login' : 'register';
  }
  $('password').value = '';
  $('verificationCode').value = '';
  authMode();
  $(authStage === 'register' ? 'name' : 'email').focus();
};
$('authForm').onsubmit = async event => {
  event.preventDefault();
  if (authBusy) return;
  authBusy = true;
  $('authError').hidden = true;
  $('authStatus').hidden = true;
  updateAuthControls();
  try {
    const path = authStage === 'verify' ? 'verify-email' : authStage;
    const credentials = path === 'verify-email' ? {code: $('verificationCode').value} :
      {name: $('name').value, email: $('email').value, password: $('password').value};
    const result = await api(`/api/auth/${path}`, json('POST', credentials));
    $('password').value = '';
    if (result.verification_required) showVerification(result);
    else showShell(result);
  } catch (error) {
    showAuthError(error);
    if (authStage === 'verify') $('verificationCode').select();
  } finally {
    authBusy = false;
    updateAuthControls();
  }
};
$('resendCode').onclick = async () => {
  authBusy = true;
  $('authError').hidden = true;
  $('authStatus').hidden = true;
  updateAuthControls();
  try {
    showVerification(await api('/api/auth/resend-code', {method: 'POST'}));
    $('authStatus').textContent = 'Check your inbox for the new code.';
    $('authStatus').hidden = false;
  } catch (error) {
    showAuthError(error);
  } finally {
    authBusy = false;
    updateAuthControls();
  }
};
$('logout').onclick = async () => {
  if (busy && !confirm('Sign out? Your job will continue on the server.')) return;
  try {
    await api('/api/auth/logout', {method: 'POST'});
    endSession();
  } catch (error) { toast(error.message); }
};

document.querySelectorAll('[data-page]').forEach(button => {
  button.onclick = () => {
    page(button.dataset.page);
    if (button.classList.contains('nav') && window.innerWidth <= 950) $('main').focus();
  };
});
$('menu').onclick = () => {
  if ($('sidebar').classList.contains('open')) closeDrawer();
  else {
    setDrawer(true);
    $('sidebar').querySelector('.nav[aria-current]')?.focus();
  }
};
$('drawerShade').onclick = closeDrawer;
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && $('sidebar').classList.contains('open')) closeDrawer();
});
window.addEventListener('resize', () => {
  if (window.innerWidth > 950) setDrawer(false);
});
$('theme').onclick = () => {
  const theme = document.body.dataset.theme === 'dark' ? 'light' : 'dark';
  setTheme(theme);
  localStorage.setItem('mf-theme', theme);
};
$('modeTitle').tabIndex = -1;
$('engine').onchange = updateOptions;
$('ppt_visuals').onchange = () => {
  if ($('ppt_visuals').value === 'illustrated' && $('steps').value === '25') $('steps').value = '8';
  updateOptions();
};
$('file').onchange = event => {
  const file = event.target.files[0];
  if (file && !busy) setFile(file);
};
for (const event of ['dragover', 'dragleave', 'drop']) {
  $('drop').addEventListener(event, action => {
    action.preventDefault();
    $('drop').classList.toggle('drag', event === 'dragover' && !busy);
    if (event === 'drop' && !busy && action.dataTransfer.files.length) setFile(action.dataTransfer.files[0]);
  });
}
$('clearFile').onclick = () => setFile(null);
$('extract').onclick = extractNarration;
$('tts_provider').onchange = () => {
  $('cloud_consent').checked = false;
  updateOptions();
};

$('form').onsubmit = async event => {
  event.preventDefault();
  if (busy || previewBusy) return;
  $('error').hidden = true;
  let data;
  try { data = jobForm(); } catch (error) { showError(error.message); return; }
  if (!data) return;
  if (data.get('cloud_consent') === 'true') $('cloud_consent').checked = false;
  const run = ++epoch;
  busy = true;
  updateButtons();
  $('results').replaceChildren();
  $('outputProject').hidden = true;
  $('empty').hidden = true;
  $('progress').hidden = false;
  updateProgress({progress: 0, message: mode.id === 'ppt-video' ? 'Uploading presentation…' : 'Submitting project…', status: 'submitting'});
  try {
    const {id} = await api('/api/jobs', {method: 'POST', body: data});
    if (run !== epoch) return;
    activeJob = id;
    $('cancel').disabled = false;
    const job = await follow(id, run);
    if (run !== epoch || !job) return;
    if (job.status === 'done') {
      $('progress').hidden = true;
      await showFiles(job);
      toast('Project ready to preview and download.');
    } else if (job.status === 'error') showError(job.message);
    else toast(job.message);
  } catch (error) {
    if (run === epoch) {
      showError(error.message);
      $('progress').hidden = true;
      $('empty').hidden = false;
    }
  } finally {
    if (run === epoch) {
      activeJob = null;
      busy = false;
      updateButtons();
    }
  }
};
$('cancel').onclick = async () => {
  if (!activeJob) return;
  try {
    await api('/api/jobs/' + encodeURIComponent(activeJob) + '/cancel', {method: 'POST'});
    $('cancel').disabled = true;
    toast('Cancellation requested.');
  } catch (error) { toast(error.message); }
};
$('search').oninput = renderProjects;
$('filter').onchange = renderProjects;
$('refresh').onclick = loadProjects;

setTheme(localStorage.getItem('mf-theme') === 'dark' ? 'dark' : 'light');
makeButtons();
select(modes[0]);
api('/api/auth/profile').then(showShell).catch(() => {
  api('/api/auth/verification').then(showVerification).catch(showAuth);
});
