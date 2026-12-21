import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
import { computed, reactive, ref, watch, nextTick } from 'vue';

function load(file, extra, exports) {
  const source = readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8')
    .split('<script setup>')[1].split('</script>')[0].replace(/^import .*;$/gm, '');
  const context = vm.createContext({ computed, reactive, ref, watch, onMounted() {}, onUnmounted() {},
    AbortController, console, ...extra });
  vm.runInContext(`${source}\nglobalThis.exposed = {${exports}};`, context);
  return context.exposed;
}

function app() {
  const pending = [];
  const timers = new Map();
  let timerId = 0;
  const api = load('App.vue', {
    window: { setTimeout(fn) { timers.set(++timerId, fn); return timerId; }, clearTimeout(id) { timers.delete(id); } },
    fetch(url, options) { return new Promise((resolve, reject) => pending.push({ resolve, reject, options })); },
    localStorage: { setItem() {} },
  }, 'state, search, setOrigin, setDestination');
  api.state.origin = 'old-origin';
  api.state.destination = 'destination';
  return { ...api, pending, timers };
}

test('editing during automatic search releases busy and allows a new request', async () => {
  const a = app();
  const old = a.search();
  a.setOrigin('new-origin');
  assert.equal(a.state.busy, false);
  assert.equal(a.state.hasSearched, false);
  assert.equal(a.pending[0].options.signal.aborted, true);
  const current = a.search();
  assert.equal(a.pending.length, 2);
  a.pending[0].resolve({ ok: true, json: async () => ({ marker: 'stale' }) });
  await old;
  assert.equal(a.state.result, null);
  assert.equal(a.state.busy, true);
  a.pending[1].resolve({ ok: true, json: async () => ({ marker: 'current' }) });
  await current;
  assert.equal(a.state.result.marker, 'current');
  assert.equal(a.state.busy, false);
  assert.equal(a.timers.size, 0);
});
