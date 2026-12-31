// The download queue of one placement, as plain data: the controller keeps `state`, feeds it the
// helper's events through reduce() and starts the next queued job itself. Everything here is pure so it
// can be tested with node. Written for Quickshell's JS engine: no flat, at, replaceAll or ??=.

export const MAX_JOBS = 50;
export const MAX_LINKS = 20;
export const MAX_INPUT = 65536;

export const initialState = Object.freeze({ jobs: [], nextId: 1 });

const LINK = /https?:\/\/[^\s<>"'`]+/gi;
const TRAILING = /[.,;:!?)\]}>]+$/;

// The web links in some text, in order, each once. Consumers can ask for a prefix.
export function linksIn(text, limit) {
  const found = [];
  if (limit !== undefined && limit <= 0) return found;
  const source = typeof text === 'string' ? text : '';
  const pattern = new RegExp(LINK); // own lastIndex, including if this scan stops early
  const seen = Object.create(null); // string keys only, no inherited properties
  let match;
  while ((match = pattern.exec(source)) !== null) {
    const link = match[0].replace(TRAILING, '');
    if (!seen[link] && /^https?:\/\/[^/\s]+/i.test(link)) {
      found.push(link);
      seen[link] = true;
      if (limit !== undefined && found.length >= limit) break;
    }
  }
  return found;
}

// The site a link belongs to, without www/m.
export function siteOf(url) {
  const match = /^https?:\/\/([^/?#:@]+@)?([^/?#:]+)/i.exec(String(url || ''));
  return match ? match[2].toLowerCase().replace(/^(www|m|mobile)\./, '') : '';
}

function baseName(path) {
  const parts = String(path || '').split('/');
  return parts[parts.length - 1] || '';
}

function folderOf(path) {
  const text = String(path || '');
  const cut = text.lastIndexOf('/');
  return cut > 0 ? text.slice(0, cut) : text;
}

const activeJob = job => job.status === 'queued' || job.status === 'running';
export function remainingSlots(state) {
  return Math.max(0, MAX_JOBS - state.jobs.filter(activeJob).length);
}

// New links are admitted as one batch. Never evict queued/running work; when
// capacity is insufficient, the caller keeps the whole input for a later try.
export function planAddition(state, links, mode) {
  const selectedMode = mode === 'audio' ? 'audio' : 'auto';
  if (links.length > MAX_LINKS) return { state, added: 0, reason: 'too-many' };
  const existing = new Set(state.jobs.filter(job => activeJob(job) && job.mode === selectedMode).map(job => job.url));
  const distinct = [];
  for (const url of links) {
    if (existing.has(url)) continue;
    distinct.push(url);
    existing.add(url);
  }
  if (!distinct.length) return { state, added: 0, reason: 'duplicate' };
  if (distinct.length > remainingSlots(state)) return { state, added: 0, reason: 'full' };

  let nextId = state.nextId;
  const fresh = distinct.map(url => ({
    id: 'job-' + nextId++, url, mode: selectedMode, site: siteOf(url), status: 'queued',
    engine: '', title: '', percent: null, downloaded: null, total: null, speed: null, eta: null,
    cookies: '', files: [], folder: '', reason: '', message: '',
  }));
  // Newest first, so the first link of a batch sits lowest and runs first.
  const all = fresh.reverse().concat(state.jobs);
  while (all.length > MAX_JOBS) {
    let drop = -1;
    for (let i = all.length - 1; i >= 0; i--) {
      if (!activeJob(all[i])) { drop = i; break; }
    }
    if (drop < 0) break;
    all.splice(drop, 1);
  }
  return { state: { jobs: all, nextId }, added: distinct.length, reason: '' };
}

// The existing pure helper retains its prefix contract.
export function addJobs(state, links, mode) {
  return planAddition(state, links.slice(0, MAX_LINKS), mode).state;
}

// Keep the immutable state and unchanged row references on duplicate events.
function update(state, id, change) {
  const index = state.jobs.findIndex(job => job.id === id);
  if (index < 0) return state;
  const job = state.jobs[index];
  const patch = change(job);
  if (Object.keys(patch).every(key => Object.is(job[key], patch[key]))) return state;
  const jobs = state.jobs.slice();
  jobs[index] = Object.assign({}, job, patch);
  return { nextId: state.nextId, jobs };
}

// Repeater receives only stable job IDs, not a fresh array on each progress event.
export function rowIds(previous, jobs) {
  if (previous.length === jobs.length && previous.every((id, i) => id === jobs[i].id)) return previous;
  return jobs.map(job => job.id);
}

// The oldest queued job, the one to start next; null when none waits or one is running.
export function nextJob(state) {
  if (state.jobs.some(job => job.status === 'running')) return null;
  for (let i = state.jobs.length - 1; i >= 0; i--) {
    if (state.jobs[i].status === 'queued') return state.jobs[i];
  }
  return null;
}

export function start(state, id) {
  return update(state, id, () => ({ status: 'running', percent: null, reason: '', message: '', files: [], engine: '', cookies: '' }));
}

const finite = value => typeof value === 'number' && isFinite(value) ? value : null;

// Only numeric progress fields are retained by the controller's single pending slot.
export function progressFields(event) {
  return {
    percent: finite(event.percent) === null ? null : Math.max(0, Math.min(100, event.percent)),
    downloaded: finite(event.downloaded), total: finite(event.total), speed: finite(event.speed), eta: finite(event.eta),
  };
}

// One event of the helper (helper/pentad_download.py emit()).
export function reduce(state, id, event) {
  if (!event || typeof event.event !== 'string') return state;
  switch (event.event) {
    case 'engine':
      return update(state, id, () => ({ engine: String(event.engine || ''), percent: null }));
    case 'title':
      return update(state, id, () => ({ title: String(event.title || '') }));
    case 'cookies':
      return update(state, id, () => ({ cookies: String(event.browser || '') }));
    case 'progress':
      return update(state, id, () => progressFields(event));
    case 'file':
      return update(state, id, job => ({
        files: job.files.indexOf(event.path) < 0 ? job.files.concat([String(event.path)]) : job.files,
      }));
    case 'done':
      return update(state, id, job => {
        const files = Array.isArray(event.files) && event.files.length ? event.files.map(String) : job.files;
        return { status: 'done', percent: 100, files, folder: String(event.folder || folderOf(files[0])), message: String(event.partial || '') };
      });
    case 'error':
      return update(state, id, () => ({
        status: event.reason === 'cancelled' ? 'cancelled' : 'failed', reason: String(event.reason || 'failed'),
        message: String(event.message || ''), percent: null,
      }));
    default:
      return state;
  }
}

// The helper stopped. A job still marked running had no last word: it failed (or was cancelled).
export function stopped(state, id, cancelled) {
  return update(state, id, job => job.status === 'running'
    ? { status: cancelled ? 'cancelled' : 'failed', reason: cancelled ? 'cancelled' : (job.reason || 'failed'), percent: null }
    : {});
}

export function retry(state, id) {
  const job = state.jobs.find(item => item.id === id);
  if (!job || !remainingSlots(state) || (job.status !== 'failed' && job.status !== 'cancelled')) return state;
  return update(state, id, () => ({ status: 'queued', reason: '', message: '', percent: null, files: [] }));
}

export function remove(state, id) {
  return { nextId: state.nextId, jobs: state.jobs.filter(job => job.id !== id || job.status === 'running') };
}

export function clearFinished(state) {
  return { nextId: state.nextId, jobs: state.jobs.filter(job => job.status === 'queued' || job.status === 'running') };
}

export function cancelQueued(state, id) {
  return update(state, id, job => job.status === 'queued' ? { status: 'cancelled', reason: 'cancelled' } : {});
}

export function formatBytes(bytes) {
  if (finite(bytes) === null) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) { value /= 1000; unit++; }
  return (unit === 0 || value >= 100 ? Math.round(value) : Math.round(value * 10) / 10) + ' ' + units[unit];
}

export function formatEta(seconds) {
  if (finite(seconds) === null) return '';
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes >= 60) return Math.floor(minutes / 60) + ':' + String(minutes % 60).padStart(2, '0') + ':' + String(rest).padStart(2, '0');
  return minutes + ':' + String(rest).padStart(2, '0');
}

// What the row shows: { title, subtitle, icon, tone } with tone 'normal' | 'muted' | 'error' | 'done'.
// `t` is services.text and `plural` services.plural, so every string goes through the translations.
export function describe(job, t, plural) {
  const name = job.files.length === 1 ? baseName(job.files[0]) : '';
  const title = job.title || name || job.site || job.url;
  const icon = job.status === 'done' ? 'check' : job.status === 'failed' ? 'error' : job.mode === 'audio' ? 'music-note' : 'download';
  if (job.status === 'queued') return { title, subtitle: t('Waiting'), icon, tone: 'muted' };
  if (job.status === 'cancelled') return { title, subtitle: t('Cancelled'), icon: 'close', tone: 'muted' };
  if (job.status === 'running') {
    const parts = [];
    if (job.percent !== null) parts.push(Math.floor(job.percent) + '%');
    const size = formatBytes(job.total);
    if (size) parts.push(size);
    const eta = formatEta(job.eta);
    if (eta && job.percent !== null && job.percent < 100) parts.push(t('{time} left', { time: eta }));
    else if (job.speed) parts.push(formatBytes(job.speed) + '/s');
    if (!parts.length && job.cookies) parts.push(t('Signing in with {browser}…', { browser: browserName(job.cookies) }));
    if (!parts.length) parts.push(job.engine === 'gallery-dl' ? t('Saving pictures…') : t('Starting…'));
    return { title, subtitle: parts.join(' · '), icon, tone: 'normal' };
  }
  if (job.status === 'done') {
    const count = job.files.length;
    const subtitle = count > 1 ? plural(count, '{count} file', '{count} files') : (name && name !== title ? name : job.site);
    return { title, subtitle: job.message ? subtitle + ' · ' + t('some were not saved') : subtitle, icon, tone: 'done' };
  }
  return { title, subtitle: failureText(job, t), icon, tone: 'error' };
}

const BROWSER_NAMES = { firefox: 'Firefox', chrome: 'Chrome', chromium: 'Chromium', brave: 'Brave', edge: 'Edge', opera: 'Opera', vivaldi: 'Vivaldi', whale: 'Whale' };
function browserName(id) { return BROWSER_NAMES[id] || id; }

export function failureText(job, t) {
  switch (job.reason) {
    case 'needs-cookies': return t('Needs a sign-in: see settings');
    case 'login-failed': return t('Refused even with your browser’s sign-in');
    case 'missing-tool': return t('Install yt-dlp, gallery-dl and ffmpeg');
    case 'folder': return t('Cannot write to the download folder');
    case 'invalid': return t('Not a web link');
    default: return job.message || t('Could not download this link');
  }
}

// Totals for the header: how many run or wait, and the running job's percent (null when unknown).
export function summary(state) {
  const running = state.jobs.filter(job => job.status === 'running');
  const queued = state.jobs.filter(job => job.status === 'queued').length;
  return {
    active: running.length + queued,
    percent: running.length && running[0].percent !== null ? running[0].percent : null,
    finished: state.jobs.some(job => job.status !== 'queued' && job.status !== 'running'),
  };
}

// The helper's command line for a job and the placement's settings.
export function command(helperPath, job, settings) {
  const s = settings || {};
  const args = ['python3', '-I', helperPath, 'download', job.url, '--mode', job.mode];
  if (typeof s.folder === 'string' && s.folder.trim()) args.push('--folder', s.folder.trim());
  if (['best', '2160', '1440', '1080', '720', '480'].indexOf(String(s.quality)) >= 0) args.push('--quality', String(s.quality));
  if (typeof s.browser === 'string' && s.browser) args.push('--browser', s.browser);
  args.push('--compatible', s.compatible === false ? 'false' : 'true');
  args.push('--playlists', s.playlists === true ? 'true' : 'false');
  args.push('--folder-per-site', s.folderPerSite === true ? 'true' : 'false');
  return args;
}
