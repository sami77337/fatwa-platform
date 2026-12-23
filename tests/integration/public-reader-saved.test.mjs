import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../../apps/public_reader_tools/static/public_reader_tools/tools.js', import.meta.url), 'utf8');
const key = 'fatwa.public.reader.references.v1';
const pins = [1, 2].map(n => ({publication_id: `00000000-0000-0000-0000-00000000000${n}`, content_sha256: 'a'.repeat(64), version: 1}));

function element() {
  return {children: [], dataset: {}, textContent: '', handlers: {}, append(...nodes) {
    for (const node of nodes) { if (typeof node === 'object') node.parent = this; this.children.push(node); }
  }, addEventListener(name, fn) { this.handlers[name] = fn; }, remove() {
    this.parent.children = this.parent.children.filter(x => x !== this);
  }};
}
function fixture() {
  const list = element(), status = element(), requests = [];
  let value = JSON.stringify(pins);
  const document = { getElementById: id => id === 'saved-references' ? list : id === 'reader-tool-status' ? status : null,
    querySelectorAll: () => [], createElement: element, createTextNode: text => text };
  const localStorage = {getItem: k => (assert.equal(k, key), value), setItem: (k, text) => { assert.equal(k, key); value = text; }, removeItem: () => {value = null;} };
  const fetch = url => new Promise(resolve => requests.push({url, resolve}));
  vm.runInNewContext(source, {document, localStorage, fetch, URL, location: {origin:'https://example.invalid'}});
  return {list, requests, value: () => JSON.parse(value)};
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
