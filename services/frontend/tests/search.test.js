import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
import { computed, reactive, ref, watch, nextTick } from 'vue';
import { isWeekendService, serviceTime, WEEKEND_MESSAGE } from '../src/serviceDay.js';
import * as favorites from '../src/favorites.js';

function load(file, extra, exports) {
  const source = readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8')
    .split('<script setup>')[1].split('</script>')[0].replace(/^import .*;$/gm, '');
  const context = vm.createContext({ computed, reactive, ref, watch, nextTick, onMounted() {}, onUnmounted() {},
    AbortController, console, isWeekendService, serviceTime, WEEKEND_MESSAGE, ...favorites, ...extra });
  vm.runInContext(`${source}\nglobalThis.exposed = {${exports}};`, context);
  return context.exposed;
}

function kst(ms) { return new Date(ms + 9 * 3_600_000).toISOString().slice(0, 16); }
function nextWeekdayNoon() {
  for (let day = 1; ; day++) {
    const value = `${kst(Date.now() + day * 86_400_000).slice(0, 10)}T12:00`;
    if (!isWeekendService(Date.parse(`${value}:00+09:00`))) return value;
  }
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
  api.state.deadline = nextWeekdayNoon();   // 테스트 날짜가 주말이어도 평일로 검색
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

test('weekend dates are not searched (service day: before 06:00 belongs to the previous day)', () => {
  // 2026-12-26 토, 12-28 월
  assert.equal(isWeekendService(Date.parse('2026-12-26T12:00:00+09:00')), true);
  assert.equal(isWeekendService(Date.parse('2026-12-27T23:30:00+09:00')), true);
  assert.equal(isWeekendService(Date.parse('2026-12-28T05:30:00+09:00')), true);   // 일요일 막차 운행
  assert.equal(isWeekendService(Date.parse('2026-12-26T01:00:00+09:00')), false);  // 금요일 막차 운행
  assert.equal(isWeekendService(Date.parse('2026-12-28T07:00:00+09:00')), false);
  // 출발 기준의 지난 시각은 '지금'으로 본다
  assert.equal(serviceTime('2026-12-26T12:00', true, Date.parse('2026-12-28T07:00:00+09:00')), Date.parse('2026-12-28T07:00:00+09:00'));
  const a = app();
  for (let day = 1; ; day++) {
    const value = `${kst(Date.now() + day * 86_400_000).slice(0, 10)}T12:00`;
    if (isWeekendService(Date.parse(`${value}:00+09:00`))) { a.state.deadline = value; break; }
  }
  a.search();
  assert.equal(a.state.formError, WEEKEND_MESSAGE);
  assert.equal(a.pending.length, 0);
});
