import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../../apps/public_reader_tools/static/public_reader_tools/tools.js', import.meta.url), 'utf8');
const key = 'fatwa.public.reader.references.v1';
const pins = [1, 2].map(n => ({publication_id: `00000000-0000-0000-0000-00000000000${n}`, content_sha256: 'a'.repeat(64), version: 1}));

function element(document) {
  return {children: [], dataset: {}, textContent: '', handlers: {}, append(...nodes) {
    for (const node of nodes) { if (typeof node === 'object') node.parent = this; this.children.push(node); }
  }, addEventListener(name, fn) { this.handlers[name] = fn; },
  focus() { document.activeElement = this; },
  get nextElementSibling() { return this.parent?.children[this.parent.children.indexOf(this) + 1] ?? null; },
  get previousElementSibling() { return this.parent?.children[this.parent.children.indexOf(this) - 1] ?? null; },
  querySelector(selector) { return this.children.find(node => node.type === selector) ?? null; },
  remove() {
    if (this.children.includes(document.activeElement)) document.activeElement = document.body;
    this.parent.children = this.parent.children.filter(x => x !== this);
  }};
}
function fixture({rows = pins, failStorage = false} = {}) {
  const document = {activeElement: null};
  const list = element(document), status = element(document), heading = element(document), requests = [];
  document.body = element(document);
  document.activeElement = document.body;
  let value = JSON.stringify(rows);
  Object.assign(document, {getElementById: id => ({'saved-references': list, 'reader-tool-status': status, 'saved-references-heading': heading}[id] ?? null),
    querySelectorAll: () => [], createElement: () => element(document), createTextNode: text => text});
  const localStorage = {getItem: k => (assert.equal(k, key), value), setItem: (k, text) => {
    assert.equal(k, key); if (failStorage) throw Error('storage unavailable'); value = text;
  }, removeItem: () => {if (failStorage) throw Error('storage unavailable'); value = null;}};
  const fetch = url => new Promise(resolve => requests.push({url, resolve}));
  vm.runInNewContext(source, {document, localStorage, fetch, URL, location: {origin:'https://example.invalid'}});
  return {list, requests, status, heading, document, value: () => JSON.parse(value)};
}
const tick = () => new Promise(resolve => setImmediate(resolve));

test('every saved reference can be removed before a slow first descriptor finishes', async () => {
  const f = fixture();
  assert.equal(f.requests.length, 1);
  assert.equal(f.list.children.length, 2);
  assert.equal(f.list.children[1].children[1].type, 'button');
  f.list.children[1].children[1].handlers.click();
  assert.equal(f.list.children.length, 1);
  assert.deepEqual(f.value(), [pins[0]]);
  f.requests[0].resolve({ok: false, headers: {get: () => ''}});
  await tick();
  assert.equal(f.requests.length, 1);
  assert.equal(f.list.children.length, 1);
});

test('titles appear only after descriptor verification while unavailable entries stay removable', async () => {
  const f = fixture();
  const first = pins[0];
  f.requests[0].resolve({ok: true, headers: {get: () => 'application/json'}, json: async () => ({...first,
    title: 'Synthetic title', url:`/library-preview/editions/${first.publication_id}/`, reader_url:`/library-preview/reading/${first.publication_id}/`})});
  await tick();
  assert.equal(f.list.children[0].children[0].children[0].textContent, 'Synthetic title');
  assert.equal(f.requests.length, 2);
  f.requests[1].resolve({ok: false, headers: {get: () => ''}});
  await tick();
  assert.equal(f.list.children[1].children[0].children.length, 0);
  f.list.children[1].children[1].handlers.click();
  assert.deepEqual(f.value(), [first]);
});

const removeAt = (f, n) => f.list.children[n].children[1];

test('keyboard removal focuses the next remaining reference', () => {
  const third = {...pins[1], publication_id: '00000000-0000-0000-0000-000000000003'};
  const f = fixture({rows: [...pins, third]});
  const current = removeAt(f, 1), next = removeAt(f, 2);
  current.focus(); current.handlers.click();
  assert.equal(f.document.activeElement === next, true, 'focus should move to next removal control');
  assert.deepEqual(f.value(), [pins[0], third]);
});

test('keyboard removal of last row focuses the previous remaining reference', () => {
  const f = fixture(), current = removeAt(f, 1), previous = removeAt(f, 0);
  current.focus(); current.handlers.click();
  assert.equal(f.document.activeElement === previous, true, 'focus should move to previous removal control');
  assert.deepEqual(f.value(), [pins[0]]);
});

test('keyboard removal of final reference focuses the saved list heading', () => {
  const f = fixture({rows: [pins[0]]}), current = removeAt(f, 0);
  current.focus(); current.handlers.click();
  assert.equal(f.document.activeElement === f.heading, true, 'focus should move to list heading');
  assert.equal(f.value(), null);
});

test('removal with focus elsewhere leaves focus unchanged', () => {
  const f = fixture();
  f.heading.focus(); removeAt(f, 0).handlers.click();
  assert.equal(f.document.activeElement === f.heading, true);
  assert.deepEqual(f.value(), [pins[1]]);
});

test('failed storage update preserves both reference and focused button', () => {
  const f = fixture({failStorage: true}), current = removeAt(f, 0);
  current.focus(); current.handlers.click();
  assert.equal(f.document.activeElement === current, true);
  assert.deepEqual(f.value(), pins);
  assert.equal(f.list.children.length, 2);
  assert.match(f.status.textContent, /تعذر حذف المرجع/);
});
