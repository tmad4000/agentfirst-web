import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {test} from 'node:test';
import vm from 'node:vm';

// Exercise Flask's actual responses without starting a server or probing any URL.
const {stdout: html} = await promisify(execFile)('python3', ['-B', '-c', `
from app import app
client = app.test_client()
api = client.get('/check?url=invalid://example.org')
assert api.status_code == 400 and api.is_json and b'analytics' not in api.data
page = client.get('/')
assert page.status_code == 200 and page.mimetype == 'text/html'
print(page.get_data(as_text=True))
`], {cwd: new URL('.', import.meta.url), encoding: 'utf8'});

const origin = 'https://agentfirst.ideaflow.app';
const src = 'https://analytics.ideaflow.app/ideaflow.js';

function script(src = '') {
  return {
    src, attrs: {},
    setAttribute(k, v) { this.attrs[k] = v; },
    hasAttribute(k) { return Object.hasOwn(this.attrs, k); },
  };
}

function page(url = origin + '/checker') {
  const scripts = [], requests = [], listeners = [];
  const fields = {url: {value: 'https://example.org/private?input=test'}, out: {}};
  const document = {
    scripts,
    head: {appendChild(s) { scripts.push(s); }},
    createElement(tag) { assert.equal(tag, 'script'); return script(); },
    getElementById(id) { return fields[id]; },
  };
  const window = {
    document, location: new URL(url), navigator: {}, localStorage: {getItem: () => null},
    addEventListener(event, fn) { if (event === 'load') listeners.push(fn); },
    async fetch(path) {
      requests.push(path);
      return {json: async () => ({origin: 'https://example.org'})};
    },
  };
  window.window = window.top = window;
  const context = vm.createContext(window);
  for (const [, code] of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) {
    vm.runInContext(code, context);
  }
  return {window, scripts, requests, fields, load: () => listeners.forEach(fn => fn())};
}

test('checker works before load and while the async loader never responds', async () => {
  const p = page();
  assert.match(html, /<meta name="referrer" content="no-referrer">/);
  assert.doesNotMatch(html, /<script[^>]+src=/i);
  assert.equal(p.scripts.length, 0);
  for (const loaded of [false, true]) {
    if (loaded) p.load();
    p.fields.out.innerHTML = '';
    await p.window.check({preventDefault() {}});
    assert.match(p.fields.out.innerHTML, /example.org/);
  }
  assert.deepEqual(p.requests, Array(2).fill('/check?url=' + encodeURIComponent(p.fields.url.value)));
  p.load();
  assert.equal(p.scripts.length, 1);
  const [loader] = p.scripts;
  assert.equal(loader.async, true);
  assert.equal(loader.src, src);
  assert.equal(loader.referrerPolicy, 'no-referrer');
  assert.deepEqual(loader.attrs, {
    'data-product': 'agentfirst', 'data-respect-dnt': 'true', 'data-privacy': 'strict',
  });
});

test('only clean public production URLs are eligible', () => {
  for (const path of ['/', '/checker', '/checker/']) {
    const p = page(origin + path);
    p.load();
    assert.equal(p.scripts.length, 1, path);
  }
  for (const url of ['http://localhost/', 'http://agentfirst.ideaflow.app/', origin + ':444/',
    'https://preview.agentfirst.ideaflow.app/', origin + '/check', origin + '/account/42',
    origin + '/checker?url=private', origin + '/checker#private']) {
    const p = page(url);
    p.load();
    assert.equal(p.scripts.length, 0, url);
  }
});

test('privacy signals, inaccessible preferences and embedded pages prevent loading', () => {
  for (const overrides of [
    {navigator: {doNotTrack: '1'}}, {navigator: {msDoNotTrack: 1}}, {doNotTrack: 'yes'},
    {navigator: {globalPrivacyControl: true}}, {top: {}},
    {localStorage: {getItem: key => key === 'umami.disabled' ? '1' : null}},
    {localStorage: {getItem() { throw Error('denied'); }}},
  ]) {
    const p = page();
    Object.assign(p.window, overrides);
    p.load();
    assert.equal(p.scripts.length, 0);
  }
});

test('skip existing APIs and scripts dynamically inserted before load', () => {
  for (const key of ['ideaflow', 'umami']) {
    const p = page();
    p.window[key] = {};
    p.load();
    assert.equal(p.scripts.length, 0);
  }
  const raw = script('/tracker.js');
  raw.setAttribute('data-website-id', 'existing');
  for (const existing of [script(src + '?v=1'), script('https://analytics.ideaflow.app/if.js#v'), raw]) {
    const p = page();
    p.window.document.head.appendChild(existing);
    p.load();
    assert.deepEqual(p.scripts, [existing]);
  }
});
