import test from 'node:test';
import assert from 'node:assert/strict';
import * as Jobs from '../logic/jobs.mjs';

const t = (source, args) => source.replace(/\{(\w+)\}/g, (_, key) => String(args && args[key]));
const plural = (count, one, other, args) => t(count === 1 ? one : other, Object.assign({ count }, args));

test('links are found in any text, once, without trailing punctuation', () => {
  assert.deepEqual(Jobs.linksIn('look (https://youtu.be/a), and https://x.com/b. https://youtu.be/a'),
    ['https://youtu.be/a', 'https://x.com/b']);
  assert.deepEqual(Jobs.linksIn('ftp://a file:///etc/passwd nothing'), []);
  assert.deepEqual(Jobs.linksIn(null), []);
});

test('site names drop www and m', () => {
  assert.equal(Jobs.siteOf('https://www.instagram.com/reel/x'), 'instagram.com');
  assert.equal(Jobs.siteOf('https://m.youtube.com/watch'), 'youtube.com');
  assert.equal(Jobs.siteOf('nope'), '');
});

test('the queue runs the oldest link first and does not add a running link twice', () => {
  let state = Jobs.addJobs(Jobs.initialState, ['https://a.com/1', 'https://a.com/2'], 'auto');
  assert.equal(state.jobs.length, 2);
  let next = Jobs.nextJob(state);
  assert.equal(next.url, 'https://a.com/1');
  state = Jobs.start(state, next.id);
  assert.equal(Jobs.nextJob(state), null);
  state = Jobs.addJobs(state, ['https://a.com/1'], 'auto');
  assert.equal(state.jobs.length, 2);
  state = Jobs.addJobs(state, ['https://a.com/1'], 'audio');
  assert.equal(state.jobs.length, 3);
});

test('helper events become progress, files and the result', () => {
  let state = Jobs.addJobs(Jobs.initialState, ['https://www.youtube.com/watch?v=x'], 'auto');
  const id = state.jobs[0].id;
  state = Jobs.start(state, id);
  state = Jobs.reduce(state, id, { event: 'engine', engine: 'yt-dlp' });
  state = Jobs.reduce(state, id, { event: 'title', title: 'A clip' });
  state = Jobs.reduce(state, id, { event: 'progress', percent: 42.7, downloaded: 427, total: 1000000, speed: 2500000, eta: 75 });
  let shown = Jobs.describe(state.jobs[0], t, plural);
  assert.equal(shown.title, 'A clip');
  assert.equal(shown.subtitle, '42% · 1 MB · 1:15 left');
  state = Jobs.reduce(state, id, { event: 'file', path: '/home/u/Downloads/A clip [x].mp4' });
  state = Jobs.reduce(state, id, { event: 'done', files: ['/home/u/Downloads/A clip [x].mp4'], folder: '/home/u/Downloads' });
  assert.equal(state.jobs[0].status, 'done');
  shown = Jobs.describe(state.jobs[0], t, plural);
  assert.equal(shown.tone, 'done');
  assert.equal(shown.subtitle, 'A clip [x].mp4');
  assert.equal(Jobs.summary(state).finished, true);
});

test('a site that wants a sign-in says what to do, and retry queues it again', () => {
  let state = Jobs.addJobs(Jobs.initialState, ['https://instagram.com/reel/x'], 'auto');
  const id = state.jobs[0].id;
  state = Jobs.start(state, id);
  state = Jobs.reduce(state, id, { event: 'error', reason: 'needs-cookies', message: 'login required' });
  const shown = Jobs.describe(state.jobs[0], t, plural);
  assert.equal(shown.tone, 'error');
  assert.match(shown.subtitle, /sign-in/);
  state = Jobs.retry(state, id);
  assert.equal(state.jobs[0].status, 'queued');
});

test('a helper that stops without a last word fails, or is cancelled when stopped on purpose', () => {
  let state = Jobs.addJobs(Jobs.initialState, ['https://a.com/1'], 'auto');
  const id = state.jobs[0].id;
  assert.equal(Jobs.stopped(Jobs.start(state, id), id, false).jobs[0].status, 'failed');
  assert.equal(Jobs.stopped(Jobs.start(state, id), id, true).jobs[0].status, 'cancelled');
  const done = Jobs.reduce(Jobs.start(state, id), id, { event: 'done', files: ['/a/b'] });
  assert.equal(Jobs.stopped(done, id, false).jobs[0].status, 'done');
});

test('pictures from a gallery count as files', () => {
  let state = Jobs.addJobs(Jobs.initialState, ['https://pinterest.com/pin/1'], 'auto');
  const id = state.jobs[0].id;
  state = Jobs.start(state, id);
  state = Jobs.reduce(state, id, { event: 'engine', engine: 'gallery-dl' });
  assert.equal(Jobs.describe(state.jobs[0], t, plural).subtitle, 'Saving pictures…');
  state = Jobs.reduce(state, id, { event: 'done', files: ['/d/1.jpg', '/d/2.jpg'] });
  assert.equal(state.jobs[0].folder, '/d');
  assert.equal(Jobs.describe(state.jobs[0], t, plural).subtitle, '2 files');
});

test('finished jobs fall off past the limit, running ones stay', () => {
  let state = Jobs.initialState;
  for (let i = 0; i < Jobs.MAX_JOBS; i++) {
    state = Jobs.addJobs(state, ['https://a.com/' + i], 'auto');
    const id = state.jobs[0].id;
    state = Jobs.reduce(Jobs.start(state, id), id, { event: 'done', files: ['/x/' + i] });
  }
  state = Jobs.addJobs(state, ['https://a.com/new'], 'auto');
  assert.equal(state.jobs.length, Jobs.MAX_JOBS);
  assert.equal(state.jobs[0].url, 'https://a.com/new');
  assert.equal(state.jobs[state.jobs.length - 1].url, 'https://a.com/1');
  assert.equal(Jobs.clearFinished(state).jobs.length, 1);
});

test('the helper command carries the settings as flags', () => {
  const job = { url: 'https://a.com/v', mode: 'audio' };
  assert.deepEqual(Jobs.command('/h.py', job, { folder: ' ~/Videos ', quality: '720', browser: 'zen', compatible: false, playlists: true }),
    ['python3', '-I', '/h.py', 'download', 'https://a.com/v', '--mode', 'audio', '--folder', '~/Videos', '--quality', '720',
      '--browser', 'zen', '--compatible', 'false', '--playlists', 'true', '--folder-per-site', 'false']);
  assert.deepEqual(Jobs.command('/h.py', job, { quality: 'huge' }).slice(7),
    ['--compatible', 'true', '--playlists', 'false', '--folder-per-site', 'false']);
});

test('sizes and times', () => {
  assert.equal(Jobs.formatBytes(999), '999 B');
  assert.equal(Jobs.formatBytes(1500), '1.5 KB');
  assert.equal(Jobs.formatBytes(123456789), '123 MB');
  assert.equal(Jobs.formatBytes(null), '');
  assert.equal(Jobs.formatEta(3725), '1:02:05');
});
