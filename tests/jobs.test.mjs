import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as Jobs from '../logic/jobs.mjs';

const t = (source, args) => source.replace(/\{(\w+)\}/g, (_, key) => String(args && args[key]));
const plural = (count, one, other, args) => t(count === 1 ? one : other, Object.assign({ count }, args));

test('links are found in any text, once, without trailing punctuation', () => {
  assert.deepEqual(Jobs.linksIn('look (https://youtu.be/a), and https://x.com/b. https://youtu.be/a'),
    ['https://youtu.be/a', 'https://x.com/b']);
  assert.deepEqual(Jobs.linksIn('ftp://a file:///etc/passwd nothing'), []);
  assert.deepEqual(Jobs.linksIn(null), []);
});

test('bounded consumers preserve ordered distinct links and do not leak the regex cursor', () => {
  const text = ['https://example.invalid/a', 'https://example.invalid/a,', 'ftp://invalid',
    '(https://example.invalid/b)', ...Array.from({ length: 25 }, (_, i) => `https://example.invalid/${i}`)].join(' ');
  const all = Jobs.linksIn(text);
  assert.equal(all.length, 27);
  assert.deepEqual(Jobs.linksIn(text, 1), all.slice(0, 1));
  assert.deepEqual(Jobs.linksIn(text, Jobs.MAX_LINKS), all.slice(0, Jobs.MAX_LINKS));
  assert.deepEqual(Jobs.linksIn(text, 0), []);
  assert.deepEqual(Jobs.linksIn(text), all);
  const queued = Jobs.addJobs(Jobs.initialState, all.slice(0, 3), 'auto');
  assert.deepEqual(Jobs.addJobs(queued, Jobs.linksIn(text, Jobs.MAX_LINKS), 'auto'), Jobs.addJobs(queued, all, 'auto'));
  assert.deepEqual(Jobs.linksIn('https://example.invalid/another', 1), ['https://example.invalid/another']);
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

test('queue capacity refusal is atomic and never evicts active work', () => {
  let state = Jobs.initialState;
  for (let i=0;i<Jobs.MAX_JOBS-1;i++)
    state=Jobs.addJobs(state,[`https://a.com/${i}`],"auto");
  const original=state;
  const rejected=Jobs.planAddition(state,["https://a.com/new","https://a.com/extra"],"auto");
  assert.equal(rejected.reason,"full");
  assert.equal(rejected.state,original);
  assert.equal(rejected.added,0);
  assert.equal(Jobs.remainingSlots(state),1);
  const accepted=Jobs.planAddition(state,["https://a.com/0","https://a.com/new"],"auto");
  assert.equal(accepted.added,1);
  assert.equal(accepted.state.jobs.length,Jobs.MAX_JOBS);
  assert.equal(accepted.state.nextId,original.nextId+1);
  assert.equal(Jobs.nextJob(accepted.state).url,"https://a.com/0");
  assert.equal(Jobs.planAddition(accepted.state,["https://a.com/extra"],"auto").reason,"full");
  assert.equal(Jobs.planAddition(accepted.state,["https://a.com/new"],"auto").reason,"duplicate");
});

test('admission receipt counts jobs even when finished history is evicted', () => {
  let state=Jobs.initialState;
  for(let i=0;i<Jobs.MAX_JOBS;i++){
    state=Jobs.addJobs(state,[`https://a.com/${i}`],"auto");
    const id=state.jobs[0].id;
    state=Jobs.reduce(Jobs.start(state,id),id,{event:"done",files:[`/x/${i}`]});
  }
  const plan=Jobs.planAddition(state,["https://a.com/new","https://a.com/new"],"auto");
  assert.equal(plan.added,1);
  assert.equal(plan.state.jobs.length,Jobs.MAX_JOBS);
  assert.equal(plan.state.nextId,state.nextId+1);
  assert.equal(plan.state.jobs.at(-1).url,"https://a.com/1");
  const tooMany=Jobs.planAddition(plan.state,Array.from({length:Jobs.MAX_LINKS+1},(_,i)=>`https://b.com/${i}`),"auto");
  assert.equal(tooMany.reason,"too-many");
  assert.equal(tooMany.state,plan.state);
});

test('retry cannot exceed active capacity, but a freed slot accepts it', () => {
  let state=Jobs.addJobs(Jobs.initialState,["https://failed.invalid/a"],"auto");
  const failed=state.jobs[0].id;
  state=Jobs.reduce(Jobs.start(state,failed),failed,{event:"error",reason:"failed"});
  // Legacy state can have more active work than the normal cap.
  const active=Array.from({length:Jobs.MAX_JOBS},(_,i)=>({id:"old-"+i,status:"queued"}));
  state={...state,jobs:active.concat(state.jobs)};
  assert.equal(Jobs.retry(state,failed),state);
  const freed=Jobs.cancelQueued(state,"old-0");
  const retried=Jobs.retry(freed,failed);
  assert.equal(retried.jobs.find(job=>job.id===failed).status,"queued");
  assert.equal(Jobs.remainingSlots(retried),0);
});

test('widget catalog covers queue admission messages and preserves placeholders', () => {
  const catalog=JSON.parse(readFileSync(new URL('../catalogs/uk.json', import.meta.url), 'utf8'));
  assert.equal(catalog.plural,'east-slavic');
  const keys=['Download queue is full. Try again when jobs finish.', 'Add up to {count} links at a time.',
    'Too much text. Paste a smaller batch.', '{count} downloading', '{count} file'];
  for(const key of keys) {
    const value=catalog.messages[key];
    assert.ok(value,key);
    const translations=typeof value==='string'?[value]:Object.values(value);
    for(const text of translations)
      assert.deepEqual(text.match(/\{\w+\}/g)||[],key.match(/\{\w+\}/g)||[],key);
  }
  for(const key of ['{count} downloading','{count} file'])
    for(const form of ['one','few','many','other'])assert.ok(catalog.messages[key][form],key+form);
});

test('identical helper events preserve immutable state and other job identities', () => {
  const initial = Jobs.addJobs(Jobs.initialState, ['https://fixture.invalid/a', 'https://fixture.invalid/b'], 'auto');
  const id = initial.jobs[1].id;
  const running = Jobs.start(initial, id);
  const event = { event: 'progress', percent: 45, total: 1024, downloaded: 460, speed: 80, eta: 7 };
  const progressed = Jobs.reduce(running, id, event);
  assert.notEqual(progressed, running);
  assert.equal(progressed.jobs[0], running.jobs[0]);
  assert.equal(progressed.jobs[1].percent, 45);
  assert.equal(running.jobs[1].percent, null);
  assert.equal(Jobs.reduce(progressed, id, event), progressed);
  assert.equal(Jobs.reduce(progressed, 'missing', event), progressed);
  const newSpeed = Jobs.reduce(progressed, id, { ...event, speed: 81 });
  assert.notEqual(newSpeed, progressed);
  assert.equal(newSpeed.jobs[1].speed, 81);
  assert.equal(newSpeed.jobs[0], progressed.jobs[0]);
  const filed = Jobs.reduce(newSpeed, id, { event: 'file', path: '/synthetic/a' });
  assert.equal(Jobs.reduce(filed, id, { event: 'file', path: '/synthetic/a' }), filed);
  const done = Jobs.reduce(filed, id, { event: 'done' });
  assert.equal(done.jobs[1].status, 'done');
  assert.equal(Jobs.stopped(done, id, false), done);
});

test('queue model IDs change only on structural changes and retain order', () => {
  const initial = Jobs.addJobs(Jobs.initialState, ['https://fixture.invalid/a', 'https://fixture.invalid/b'], 'auto');
  const keys = Jobs.rowIds([], initial.jobs);
  assert.deepEqual(keys, initial.jobs.map(job => job.id));
  const running = Jobs.start(initial, keys[1]);
  const progressed = Jobs.reduce(running, keys[1], { event: 'progress', percent: 50 });
  assert.equal(Jobs.rowIds(keys, progressed.jobs), keys);
  assert.equal(Jobs.rowIds(keys, Jobs.cancelQueued(progressed, keys[0]).jobs), keys);
  const added = Jobs.addJobs(progressed, ['https://fixture.invalid/c'], 'auto');
  assert.deepEqual(Jobs.rowIds(keys, added.jobs), [added.jobs[0].id, ...keys]);
  const removed = Jobs.remove(progressed, keys[0]);
  assert.deepEqual(Jobs.rowIds(keys, removed.jobs), [keys[1]]);
  assert.deepEqual(Jobs.rowIds(keys, progressed.jobs.slice().reverse()), keys.slice().reverse());
});

test('pending progress uses the same bounded numeric projection as immediate events', () => {
  const incoming = {event:'progress',percent:150,downloaded:2048,total:{bad:'large'},speed:'1',eta:null,extra:'ignored'};
  const fields = Jobs.progressFields(incoming);
  assert.deepEqual(fields, {percent:100,downloaded:2048,total:null,speed:null,eta:null});
  const state = Jobs.start(Jobs.addJobs(Jobs.initialState,['https://example.invalid/a'],'auto'),'job-1');
  assert.deepEqual(Jobs.reduce(state,'job-1',incoming),Jobs.reduce(state,'job-1',{event:'progress',...fields}));
});
