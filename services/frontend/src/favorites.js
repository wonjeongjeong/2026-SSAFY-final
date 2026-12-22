// 자주 가는 경로: 로그인이 없어서 이 기기·브라우저(localStorage)에만 저장한다.
// 저장하는 것: 출발역·도착역 번호, 시각 기준(도착/출발), 시각(HH:MM), 마지막 사용 시각. 날짜는 저장하지 않고
// 불러올 때 '다음 평일의 그 시각'으로 채운다. 역 이름은 저장하지 않고 노선도에서 다시 찾는다(역 정보가 바뀌어도 깨지지 않게).
import { isWeekendService } from './serviceDay.js';

export const FAVORITES_KEY = 'yeoyu-favorites-v1';   // 형식을 바꾸면 v2로 (옛 값과 섞이지 않게)
export const FAVORITES_MAX = 5;
const TIME = /^([01]\d|2[0-3]):[0-5]\d$/;

export function favoriteKey(item) { return `${item.origin}|${item.destination}|${item.mode}`; }

// 저장된 글자를 목록으로: 깨졌거나 형식이 다른 항목은 버리고 나머지는 살린다
export function parseFavorites(raw) {
  let list;
  try { list = JSON.parse(raw || '[]'); } catch { return []; }
  if (!Array.isArray(list)) return [];
  const seen = new Set();
  return list.filter((item) => item && typeof item === 'object'
      && typeof item.origin === 'string' && item.origin && typeof item.destination === 'string' && item.destination
      && item.origin !== item.destination && ['arrive', 'depart'].includes(item.mode) && TIME.test(item.time))
    .map((item) => ({ origin: item.origin, destination: item.destination, mode: item.mode, time: item.time,
      usedAt: Number.isFinite(item.usedAt) ? item.usedAt : 0 }))
    .filter((item) => !seen.has(favoriteKey(item)) && seen.add(favoriteKey(item)))
    .slice(0, FAVORITES_MAX);
}

// 개인정보 보호 모드처럼 저장소를 못 쓰면 읽기는 빈 목록, 쓰기는 false (화면이 멈추지 않게)
export function loadFavorites(storage) {
  try { return parseFavorites(storage?.getItem(FAVORITES_KEY)); } catch { return []; }
}
export function saveFavorites(storage, list) {
  try { storage.setItem(FAVORITES_KEY, JSON.stringify(list)); return true; } catch { return false; }
}

// 같은 구간·기준이 있으면 시각만 바꾸고, 가득 차면 가장 오래 안 쓴 것을 뺀다. 최근에 쓴 순서로 정렬
export function upsertFavorite(list, item, now = Date.now()) {
  const key = favoriteKey(item);
  const rest = list.filter((old) => favoriteKey(old) !== key);
  const next = [{ ...item, usedAt: now }, ...rest].sort((a, b) => b.usedAt - a.usedAt);
  return { list: next.slice(0, FAVORITES_MAX), dropped: next.slice(FAVORITES_MAX), replaced: rest.length < list.length };
}
export function removeFavorite(list, key) { return list.filter((item) => favoriteKey(item) !== key); }

// 저장한 시각(HH:MM)으로 검색할 입력칸 값: 지금 이후 가장 가까운 평일의 그 시각 (한국 시간 'YYYY-MM-DDTHH:MM')
export function nextServiceDeadline(time, now = Date.now()) {
  for (let day = 0; day < 8; day++) {
    const date = new Date(now + 9 * 3_600_000 + day * 86_400_000).toISOString().slice(0, 10);
    const value = `${date}T${time}`;
    const ms = Date.parse(`${value}:00+09:00`);
    if (ms > now + 60_000 && !isWeekendService(ms)) return value;
  }
  return null;
}
