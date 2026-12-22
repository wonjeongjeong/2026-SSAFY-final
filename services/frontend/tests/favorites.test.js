import test from 'node:test';
import assert from 'node:assert/strict';
import { FAVORITES_KEY, FAVORITES_MAX, favoriteKey, parseFavorites, loadFavorites, saveFavorites,
  upsertFavorite, removeFavorite, nextServiceDeadline } from '../src/favorites.js';

const at = (value) => Date.parse(`${value}:00+09:00`);   // 한국 시간
const item = (origin, destination, extra = {}) => ({ origin, destination, mode: 'arrive', time: '08:50', ...extra });

test('broken or foreign saved data keeps only valid entries', () => {
  assert.deepEqual(parseFavorites('not json'), []);
  assert.deepEqual(parseFavorites('{"a":1}'), []);
  const raw = JSON.stringify([item('a', 'b'), { origin: 'a' }, item('c', 'c'), item('d', 'e', { mode: 'x' }),
    item('f', 'g', { time: '25:00' }), item('a', 'b', { time: '09:00' }), null, item('h', 'i', { usedAt: 'x' })]);
  assert.deepEqual(parseFavorites(raw).map((row) => [row.origin, row.time, row.usedAt]), [['a', '08:50', 0], ['h', '08:50', 0]]);
});

test('storage that throws (private mode) never breaks the page', () => {
  const blocked = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('quota'); } };
  assert.deepEqual(loadFavorites(blocked), []);
  assert.equal(saveFavorites(blocked, [item('a', 'b')]), false);
  const memory = new Map();
  const storage = { getItem: (key) => memory.get(key) ?? null, setItem: (key, value) => memory.set(key, value) };
  assert.equal(saveFavorites(storage, [item('a', 'b')]), true);
  assert.ok(memory.has(FAVORITES_KEY));
  assert.equal(loadFavorites(storage)[0].origin, 'a');
});

test('same route updates in place, full list drops the least recently used', () => {
  let list = [];
  for (let n = 0; n < FAVORITES_MAX; n++) list = upsertFavorite(list, item(`o${n}`, 'd'), n).list;
  const again = upsertFavorite(list, item('o2', 'd', { time: '09:10' }), 100);
  assert.equal(again.list.length, FAVORITES_MAX);
  assert.equal(again.replaced, true);
  assert.deepEqual([again.list[0].origin, again.list[0].time], ['o2', '09:10']);
  const full = upsertFavorite(again.list, item('new', 'd'), 200);
  assert.equal(full.list.length, FAVORITES_MAX);
  assert.deepEqual(full.dropped.map((row) => row.origin), ['o0']);   // 가장 오래 안 쓴 것
  assert.equal(removeFavorite(full.list, favoriteKey(item('new', 'd'))).length, FAVORITES_MAX - 1);
  // 도착 기준과 출발 기준은 다른 항목
  assert.equal(upsertFavorite([item('a', 'b')], item('a', 'b', { mode: 'depart' }), 1).list.length, 2);
});

test('saved time fills the next weekday at that time', () => {
  // 2026-12-22(화) 07:00 → 오늘 08:50, 09:00이면 내일 08:50
  assert.equal(nextServiceDeadline('08:50', at('2026-12-22T07:00')), '2026-12-22T08:50');
  assert.equal(nextServiceDeadline('08:50', at('2026-12-22T09:00')), '2026-12-23T08:50');
  // 금요일 저녁 → 다음 월요일, 토요일 → 월요일
  assert.equal(nextServiceDeadline('18:10', at('2026-12-25T19:00')), '2026-12-28T18:10');
  assert.equal(nextServiceDeadline('08:50', at('2026-12-26T10:00')), '2026-12-28T08:50');
  // 1분 안으로 남은 시각은 지난 것으로 본다
  assert.equal(nextServiceDeadline('08:50', at('2026-12-22T08:49')), '2026-12-23T08:50');
});
