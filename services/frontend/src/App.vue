<script setup>
import AppIcon from './components/AppIcon.vue';
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import { isWeekendService, serviceTime, WEEKEND_MESSAGE } from './serviceDay.js';
import { FAVORITES_KEY, favoriteKey, loadFavorites, saveFavorites, upsertFavorite, removeFavorite, nextServiceDeadline } from './favorites.js';
import SiteHeader from './components/SiteHeader.vue';
import IntroBanner from './components/IntroBanner.vue';
import PlannerSidebar from './components/PlannerSidebar.vue';
import JourneyResults from './components/JourneyResults.vue';
import NetworkMap from './components/NetworkMap.vue';
import CollectorPanel from './components/CollectorPanel.vue';
import SiteFooter from './components/SiteFooter.vue';
import MethodDialog from './components/MethodDialog.vue';
import StationTimetable from './components/StationTimetable.vue';
import ToastNotice from './components/ToastNotice.vue';
import AssistantPanel from './components/AssistantPanel.vue';

function localInput(date) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date).replace(' ', 'T');
}
const state = reactive({
  network: null, origin: null, destination: null,
  // timeMode: 'arrive' = deadline은 목표 도착 시각, 'depart' = deadline 칸이 출발 시각
  timeMode: 'arrive', deadline: localInput(new Date(Date.now() + 120 * 60_000)),
  // 환승 추가 여유 기본 1분 (12/22: 2분은 정한 값일 뿐이라 줄임. 공식 걷기 시간엔 내리는 칸 위치·계단 줄이 빠져 0분은 위험)
  // safetyMinutes: '추천 (5분 여유)' 탭의 도착 여유. 화면에서 고르지 않고 5분 고정 (탭이 여유 여부를 고르는 역할)
  safetyMinutes: 5, transferExtraMinutes: 1, skipTrains: 0, maxTransfers: 3, transferOverrides: {},
  // pending: 15초 자동 갱신으로 받은 새 결과. 보던 열차가 바뀌지 않게 화면(result)에는 '지금 갱신'을 눌러야 들어간다
  result: null, pending: null, busy: false, searching: false, formError: '', updateNote: '', category: defaultCategory('arrive'), selectedKey: null,
  // resultsOpen: PC에서 결과 패널(검색 조건 옆 카드)을 펼쳤는지. 검색하면 열리고 ✕로 닫는다
  hasSearched: false, resultsOpen: false, observations: [], collectorData: null, collectorStatus: '연결 중…', collectorError: '',
  toast: '',
  // favorites: 자주 가는 경로 (이 브라우저 localStorage, favorites.js)
  favorites: [],
  // track: 보고 있는 경로의 실시간 따라가기 { key, picks: { 구간 번호: 탄 열차 trip_id }, detour: 고른 다른 길 { leg_index, legs }, result,
  //   waiting: 누른 뒤 결과를 기다리는 중 { leg_index, trip_id | detour: true } (서버가 몇 초 걸려도 누른 게 바로 보이게) }
  track: null, trackError: '',
  // shift: 고른 경로의 이전차·다음차 { key, trip, offset(0 = 추천 열차, -1 = 한 대 앞), departed }
  shift: null, shiftBusy: false, shiftError: '',
});
const aboutDialog = ref(null);
const timetableDialog = ref(null);
const resultsSection = ref(null);
// 결과 패널은 검색을 시작한 뒤에만 보인다 (검색 전에는 검색 조건 + 노선도만)
const showResults = computed(() => state.resultsOpen && (state.hasSearched || Boolean(state.result)));
let requestNumber = 0, refreshTimer, collectorTimer, toastTimer;
let searchController = null, backgroundSearch = false, shiftNumber = 0, trackNumber = 0, trackInFlight = 0, neighborNumber = 0;
// 이전차·다음차 미리 받기: 경로를 고르면 앞뒤 3대씩 받아 두고 누르면 바로 보여준다
// { key, trips: { offset: { trip, departed } | { reason } }, min, max: 끝이 확인된 자리(없으면 null), loading: 받는 중인 기준 offset 목록 }
const neighbors = reactive({ key: null, trips: {}, min: null, max: null, loading: [] });
const NEIGHBOR_SPAN = 3;

const stationById = computed(() => new Map((state.network?.stations || []).map((station) => [station.id, station])));
const originName = computed(() => stationById.value.get(state.origin)?.name || '출발역');
const destinationName = computed(() => stationById.value.get(state.destination)?.name || '도착역');
// 기본 탭: 도착 기준은 '가장 늦게 출발'(목표에 맞춘 가장 늦은 출발, 12/22 사용자 결정), 출발 기준은 '가장 빨리 도착'.
// 도착 기준에 '가장 빨리 도착'을 먼저 보이면 내일 08:40 목표에도 05:11 출발(138분 일찍)이 첫 카드가 된다.
function defaultCategory(mode) { return mode === 'depart' ? 'fastest' : 'latest'; }
const routes = computed(() => {
  const result = state.result;
  if (!result) return [];
  if (state.category !== 'fewest') return result.routes?.[state.category] || [];
  // '환승 적게' 후보: 도착 기준은 '추천 (N분 여유)' 경로들(없으면 가장 늦게 출발), 출발 기준·목표를 못 맞추면 가장 빨리 도착 경로들.
  // 같은 환승 수면 도착 기준은 늦게 출발하는 순, 출발 기준은 빨리 도착하는 순 (서버 planner의 fewer_transfers와 같은 규칙)
  const late = result.time_mode !== 'depart' && (result.routes?.recommended?.length || result.routes?.latest?.length);
  const pool = late ? (result.routes.recommended?.length ? result.routes.recommended : result.routes.latest) : (result.routes?.fastest || []);
  // 서버는 fewer_transfers를 경로 하나(객체)로 보낸다: 목록으로 펼치면 'is not iterable' 오류
  return [...pool, ...(result.fewer_transfers ? [result.fewer_transfers] : [])]
    .filter((trip, index, list) => list.findIndex((item) => item.route_key === trip.route_key) === index)
    .sort((a, b) => a.transfers - b.transfers || (late ? b.board_ts - a.board_ts : a.arrive_ts - b.arrive_ts));
});
const baseTrip = computed(() => routes.value.find((trip) => trip.route_key === state.selectedKey) || null);
// 이전차·다음차로 옮겼으면 그 열차를 자세한 내용·노선도·이동 시작에 쓴다
const selectedTrip = computed(() => (state.shift && state.shift.key === state.selectedKey ? state.shift.trip : baseTrip.value));
// 실시간 따라가기는 '보고 있는 경로 + 이전차·다음차 위치'마다 따로
const trackKey = computed(() => (selectedTrip.value ? `${state.selectedKey}|${state.shift?.offset || 0}|${selectedTrip.value.legs[0].trip_id}` : null));
const currentTrack = computed(() => (state.track && state.track.key === trackKey.value ? state.track : null));
// 자세한 내용·노선도에 보일 경로: 따라가기 결과가 있으면 실시간 시각, 없으면 고른 경로
const shownTrip = computed(() => currentTrack.value?.result?.trip ? { ...currentTrack.value.result.trip, route_key: state.selectedKey } : selectedTrip.value);
// 환승 칸: 따라가기 결과가 오기 전에는 검색·이전차 결과에 같이 온 칸을 바로 보여준다 (곧 타거나 타고 있는 경로만)
const trackView = computed(() => currentTrack.value?.result
  || (trackable(selectedTrip.value) && selectedTrip.value.transfer_options ? { transfers: selectedTrip.value.transfer_options } : null));

function notify(message) {
  state.toast = message;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => { state.toast = ''; }, 2600);
}
function invalidate() {
  requestNumber += 1;
  searchController?.abort();
  searchController = null;
  state.busy = false;
  state.searching = false;
  state.hasSearched = false;
  state.result = null;
  state.pending = null;
  state.selectedKey = null;
  resetShift();
  state.updateNote = '';
  state.formError = '';
}
// 자주 가는 경로: 역 번호로 저장하고 이름은 노선도에서 다시 찾는다. 지금 노선도에 없는 역이면 고를 수 없게 표시
const favoriteItems = computed(() => state.favorites.map((item) => {
  const origin = stationById.value.get(item.origin), destination = stationById.value.get(item.destination);
  return { ...item, key: favoriteKey(item), valid: Boolean(origin && destination),
    originName: origin?.name || '알 수 없는 역', destinationName: destination?.name || '알 수 없는 역' };
}));
function storeFavorites(list, message) {
  if (!saveFavorites(window.localStorage, list)) { notify('이 브라우저에서는 저장할 수 없어요. (개인정보 보호 모드 등)'); return false; }
  state.favorites = list;
  if (message) notify(message);
  return true;
}
function saveFavorite() {
  if (!state.origin || !state.destination || state.origin === state.destination || !/T\d\d:\d\d/.test(state.deadline)) {
    notify('출발역·도착역과 시각을 먼저 골라 주세요.'); return;
  }
  const { list, dropped, replaced } = upsertFavorite(state.favorites,
    { origin: state.origin, destination: state.destination, mode: state.timeMode, time: state.deadline.slice(11, 16) });
  storeFavorites(list, replaced ? '저장된 경로의 시각을 바꿨어요.'
    : dropped.length ? '저장했어요. 5개가 넘어 가장 오래 안 쓴 경로를 지웠어요.' : '이 기기·브라우저에 저장했어요.');
}
// 누르면 출발·도착·기준·시각(다음 평일)을 채우고 바로 검색한다
function applyFavorite(key) {
  const item = favoriteItems.value.find((row) => row.key === key);
  if (!item?.valid) { notify('역 정보가 바뀌어 이 경로를 쓸 수 없어요. 지우고 다시 저장해 주세요.'); return; }
  const deadline = nextServiceDeadline(item.time);
  if (!deadline) return;
  state.origin = item.origin; state.destination = item.destination;
  if (item.mode !== state.timeMode) { state.timeMode = item.mode; state.category = defaultCategory(item.mode); }
  state.deadline = deadline;
  invalidate();
  storeFavorites(upsertFavorite(state.favorites, item).list);   // 마지막 사용 시각 갱신 (못 써도 검색은 한다)
  search({ scroll: true });
}
// 말로 묻는 비서가 계산한 조건(출발·도착역, 기준, 시각)을 검색 조건에 넣고 바로 검색한다
function applyPlan(plan) {
  if (!plan || !stationById.value.has(plan.origin) || !stationById.value.has(plan.destination)) { notify('이 경로를 검색 조건에 넣지 못했어요.'); return; }
  state.origin = plan.origin; state.destination = plan.destination;
  if (plan.time_mode !== state.timeMode) { state.timeMode = plan.time_mode === 'depart' ? 'depart' : 'arrive'; state.category = defaultCategory(state.timeMode); }
  state.deadline = plan.time;
  invalidate();
  search({ scroll: true });
}
function deleteFavorite(key) { storeFavorites(removeFavorite(state.favorites, key), '자주 가는 경로에서 지웠어요.'); }
// 다른 탭에서 저장·삭제하면 이 탭 목록도 바로 맞춘다
function onStorage(event) { if (event.key === FAVORITES_KEY || event.key === null) state.favorites = loadFavorites(window.localStorage); }
function setOrigin(id) { if (id !== state.origin) { state.origin = id; invalidate(); } }
function setDestination(id) { if (id !== state.destination) { state.destination = id; invalidate(); } }
function setDeadline(value) { state.deadline = value; invalidate(); }
function setDeadlineAfter(minutes) { setDeadline(localInput(new Date(Date.now() + minutes * 60_000))); }
// 출발/도착 기준을 바꾸면 시각을 그 기준의 기본값(출발: 지금, 도착: 2시간 뒤)으로 맞추고 결과를 비운다
function setTimeMode(mode) {
  if (mode === state.timeMode) return;
  state.timeMode = mode;
  state.category = defaultCategory(mode);
  setDeadlineAfter(mode === 'depart' ? 0 : 120);
}
// 자동 갱신: 도착 기준은 목표 시각 전까지, 출발 기준은 계속 (지난 출발 시각은 서버가 '지금'으로 본다)
function canRefresh() { return state.hasSearched && (state.timeMode === 'depart' || new Date(state.deadline) > new Date()); }
// 노선도·시간표 창의 역 메뉴: { id, role: 'origin' | 'destination' }
function selectStation({ id, role }) {
  if (!id || !stationById.value.has(id)) return;
  if (role === 'origin') setOrigin(id); else setDestination(id);
}
function resetSelection() {
  setOrigin(null); setDestination(null);
}
// 결과가 검색 조건 아래에 붙는 화면(1100px 이하: 휴대폰·태블릿·좁은 창)에서는 버튼을 누르자마자 결과 영역으로 내려간다
// 결과 영역은 v-show라 숨겨져 있으면 스크롤할 수 없다: 먼저 열고 화면이 바뀐 뒤에 내려간다
// 검색 버튼은 계산 중 잠기면서 초점을 잃는다: 초점을 '검색 결과' 제목으로 옮겨 키보드·화면 읽기 사용자도 결과로 이어진다
async function scrollToResults() {
  state.resultsOpen = true;
  await nextTick();
  const section = resultsSection.value?.$el;
  if (!section) return;
  if (!isDesktop.value) section.scrollIntoView({ behavior: 'smooth', block: 'start' });
  section.querySelector('#result-title')?.focus({ preventScroll: true });
}
// PC(1101px 이상)에서는 수집 내역·푸터를 왼쪽 패널 안에 둔다: 페이지 전체가 화면 높이에 맞아 스크롤이 패널 안에서만 생긴다
const desktopQuery = window.matchMedia?.('(min-width: 1101px)');
const isDesktop = ref(Boolean(desktopQuery?.matches));
function onDesktopChange(event) { isDesktop.value = event.matches; }
function resetShift() { shiftNumber += 1; state.shift = null; state.shiftBusy = false; state.shiftError = ''; }
const neighborKey = computed(() => (baseTrip.value ? `${state.selectedKey}|${baseTrip.value.legs[0].trip_id}|${state.transferExtraMinutes}` : null));
function shiftPayload(reference, extra) {
  const base = baseTrip.value, first = reference.legs[0];
  return { legs: base.legs.map((leg) => ({ line_id: leg.line_id, direction: leg.direction, origin: leg.origin, destination: leg.destination })),
    trip_id: first.trip_id, service_date: first.service_date, board_at: first.board_at,
    ...(state.result?.deadline ? { deadline: state.result.deadline } : {}),
    transfer_extra_minutes: Number(state.transferExtraMinutes), boarding_seconds: 30, transfer_overrides: state.transferOverrides, ...extra };
}
// center 자리의 열차를 기준으로 앞뒤 NEIGHBOR_SPAN대를 받아 offset(추천 열차 = 0) 자리에 채운다
async function loadNeighbors(center) {
  const key = neighborKey.value, reference = center ? neighbors.trips[center]?.trip : baseTrip.value;
  if (!key || !reference || neighbors.loading.includes(center)) return;
  neighbors.loading.push(center);
  const request = neighborNumber;
  try {
    const response = await fetch('/api/route/shift', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(shiftPayload(reference, { around: NEIGHBOR_SPAN })) });
    const value = await response.json();
    if (request !== neighborNumber || neighbors.key !== key || !response.ok) return;
    for (const item of value.trips) {
      const offset = center + item.offset;
      if (offset && !neighbors.trips[offset]) neighbors.trips[offset] = item.trip ? { trip: { ...item.trip, route_key: state.selectedKey }, departed: item.departed } : { reason: item.reason };
    }
    const offsets = value.trips.map((item) => center + item.offset);
    if (!value.more_before) neighbors.min = Math.min(center, ...offsets);
    if (!value.more_after) neighbors.max = Math.max(center, ...offsets);
  } catch { /* 미리 받기 실패는 누를 때 다시 묻는다 */ } finally {
    if (request === neighborNumber) neighbors.loading = neighbors.loading.filter((item) => item !== center);
  }
}
watch(neighborKey, (key) => {
  neighborNumber += 1;
  Object.assign(neighbors, { key, trips: {}, min: null, max: null, loading: [] });
  if (key) loadNeighbors(0);
}, { immediate: true });
function chooseCategory(category) {
  if (category !== state.category) resetShift();
  state.category = category;
  if (!routes.value.some((trip) => trip.route_key === state.selectedKey)) state.selectedKey = routes.value[0]?.route_key || null;
}
function selectTrip(key) { state.selectedKey = key; resetShift(); }
// 이전차(step 'prev')·다음차('next'): 같은 길로 첫 열차만 한 대 앞·뒤로, 환승 뒤 열차는 서버가 다시 잇는다
async function shiftTrip(step) {
  const base = baseTrip.value, current = selectedTrip.value;
  if (!base || !current || state.shiftBusy) return;
  // 미리 받아 둔 열차가 있으면 바로 보여주고, 끝 가까이 가면 그 너머를 뒤에서 더 받는다
  const offset = (state.shift?.offset || 0) + (step === 'prev' ? -1 : 1);
  const cached = neighbors.key === neighborKey.value ? neighbors.trips[offset] : null;
  const end = step === 'prev' ? neighbors.min : neighbors.max;
  if (offset === 0 || cached?.trip || (end !== null && (step === 'prev' ? offset < end : offset > end))) {
    shiftNumber += 1;
    state.shiftError = '';
    if (offset === 0) state.shift = null;
    else if (cached?.trip) state.shift = { key: state.selectedKey, trip: cached.trip, offset, departed: cached.departed };
    else { state.shiftError = step === 'prev' ? '더 이전 열차가 없어요.' : '더 다음 열차가 없어요.'; return; }
    const dir = step === 'prev' ? -1 : 1;
    if (offset && end === null && [offset + dir, offset + 2 * dir].some((o) => o !== 0 && !neighbors.trips[o])) loadNeighbors(offset);
    return;
  }
  if (cached?.reason) { state.shiftError = cached.reason; return; }
  const request = ++shiftNumber, key = state.selectedKey;
  const first = current.legs[0];
  state.shiftBusy = true;
  state.shiftError = '';
  try {
    const response = await fetch('/api/route/shift', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
      legs: base.legs.map((leg) => ({ line_id: leg.line_id, direction: leg.direction, origin: leg.origin, destination: leg.destination })),
      step, trip_id: first.trip_id, service_date: first.service_date, board_at: first.board_at,
      ...(state.result?.deadline ? { deadline: state.result.deadline } : {}),
      transfer_extra_minutes: Number(state.transferExtraMinutes), boarding_seconds: 30, transfer_overrides: state.transferOverrides,
    }) });
    const value = await response.json();
    if (request !== shiftNumber) return;
    if (!response.ok) throw new Error(value.error || '열차를 바꾸지 못했어요.');
    if (!value.trip) { state.shiftError = value.reason; return; }
    const offset = (state.shift?.offset || 0) + (step === 'prev' ? -1 : 1);
    state.shift = offset ? { key, trip: { ...value.trip, route_key: key }, offset, departed: value.departed } : null;
  } catch (error) {
    if (request === shiftNumber) state.shiftError = error.message;
  } finally {
    if (request === shiftNumber) state.shiftBusy = false;
  }
}

// 받은 결과를 화면에 넣는다 (직접 검색은 바로, 자동 갱신 결과는 '지금 갱신'을 누를 때)
function applyResult(result) {
  const previous = state.result;
  state.result = result;
  state.pending = null;
  resetShift();
  // 목표 시각을 맞추는 경로가 없으면(unreachable) 빈 탭 대신 '가장 빨리 도착'을 보여준다
  if (state.category !== 'fewest' && !result.routes?.[state.category]?.length && result.routes?.fastest?.length) state.category = 'fastest';
  if (!routes.value.some((trip) => trip.route_key === state.selectedKey)) state.selectedKey = routes.value[0]?.route_key || null;
  if (previous?.earliest && result.earliest) {
    const change = Math.round((result.earliest.arrive_ts - previous.earliest.arrive_ts) / 60);
    state.updateNote = change ? `이전 계산보다 가장 빠른 도착이 ${Math.abs(change)}분 ${change > 0 ? '늦어졌습니다' : '빨라졌습니다'}.` : '최신 열차 정보를 반영했습니다.';
  } else state.updateNote = '';
}

// background=true: 15초 자동 갱신. 결과를 pending에만 담고 화면은 그대로 둔다
async function search({ scroll = false, background = false } = {}) {
  if (state.busy) {
    if (background) return;
    // 자동 갱신이 도는 중에 직접 누르면 그 요청을 끊고 바로 화면에 넣을 계산을 새로 한다
    if (backgroundSearch) searchController?.abort();
    // 직접 누른 계산이 도는 중이면 그 결과를 기다리되 '찾는 중'을 보여준다
    else { if (scroll) { state.searching = true; scrollToResults(); } return; }
  }
  if (!state.origin || !state.destination) {
    state.formError = '출발역과 도착역을 목록에서 선택해 주세요.';
    return;
  }
  // 직접 입력한 시각도 확인한다: 지난 시각이나 7일 뒤보다 먼 시각은 보내지 않는다 (입력칸은 한국 시간)
  // 출발 기준은 지난 시각도 보낸다(서버가 '지금 출발'로 계산)
  const depart = state.timeMode === 'depart', word = depart ? '출발' : '도착';
  const deadlineMs = Date.parse(`${state.deadline}:00+09:00`);
  if (!Number.isFinite(deadlineMs)) { state.formError = `${word} 시각을 확인해 주세요.`; return; }
  if (!depart && !(deadlineMs > Date.now())) { state.formError = '도착 시각은 지금 이후로 선택해 주세요.'; return; }
  if (deadlineMs > Date.now() + 7 * 86_400_000) { state.formError = `${word} 시각은 7일 이내로 선택해 주세요.`; return; }
  if (isWeekendService(serviceTime(state.deadline, depart))) { state.formError = WEEKEND_MESSAGE; return; }
  state.busy = true;
  state.searching = scroll;   // scroll=true는 버튼으로 누른 검색 (15초 자동 갱신 때는 버튼 모양을 바꾸지 않는다)
  if (scroll) scrollToResults();
  if (!background) state.formError = '';
  state.hasSearched = true;
  backgroundSearch = background;
  if (scroll) state.resultsOpen = true;
  const request = ++requestNumber;
  const controller = new AbortController();
  searchController = controller;
  const params = {
    origin: state.origin, destination: state.destination, time_mode: state.timeMode,
    ...(depart ? { depart_at: state.deadline } : { deadline: state.deadline }),
    allow_transfer: true, safety_minutes: Number(state.safetyMinutes),
    transfer_extra_minutes: Number(state.transferExtraMinutes), boarding_seconds: 30,
    skip_trains: Number(state.skipTrains), max_transfers: Number(state.maxTransfers),
    transfer_overrides: state.transferOverrides,
  };
  try {
    const response = await fetch('/api/recommendations', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params), signal: controller.signal });
    const result = await response.json();
    if (request !== requestNumber) return;
    if (!response.ok) throw new Error(result.error || '계산에 실패했습니다.');
    if (background && state.result) state.pending = result;
    else applyResult(result);
    try { localStorage.setItem('yeoyu-route', JSON.stringify({ origin: state.origin, destination: state.destination })); } catch { /* storage may be disabled */ }
  } catch (error) {
    if (request !== requestNumber) return;
    // 자동 갱신 실패는 다음 15초에 다시 받으므로 화면에 오류를 띄우지 않는다
    if (background) return;
    state.formError = error.message;
    if (state.result) state.updateNote = '갱신 실패 · 이전 계산 결과를 표시합니다.';
  } finally {
    if (request === requestNumber) {
      state.busy = false;
      state.searching = false;
      searchController = null;
    }
  }
}

async function refreshCollector() {
  try {
    const response = await fetch('/api/collector', { cache: 'no-store' });
    if (!response.ok) throw new Error('수집 내역을 가져오지 못했습니다.');
    const data = await response.json();
    if (!data.available) throw new Error(data.error || '수집 내역을 가져오지 못했습니다.');
    state.collectorData = data;
    state.observations = data.lines || [];
    state.collectorError = '';
    state.collectorStatus = `EC2 ${data.service === 'active' ? '가동 중' : '상태 확인 필요'} · ${data.active_window ? '수집 시간대' : '수집 대기'} · ${new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(data.fetched_at))} 확인`;
  } catch (error) {
    state.collectorError = error.message;
    state.collectorStatus = 'EC2 연결 실패';
  }
}

// 실시간 따라가기: 곧 타거나 타고 있는 경로만 (먼 시각의 경로는 실시간 정보가 없다)
function trackable(trip) {
  const now = Date.now() / 1000;
  return trip && trip.arrive_ts > now && trip.board_ts < now + 3600;
}
// idle: 15초 갱신·화면 복귀처럼 저절로 부르는 것. 이미 기다리는 요청이 있으면 건너뛴다
// (새 요청이 앞 요청의 결과를 버려서, 누른 열차 결과가 15초 더 늦게 보이던 것, 12/22)
async function trackTrip({ idle = false } = {}) {
  const plan = selectedTrip.value, key = trackKey.value;
  if (!trackable(plan) || document.visibilityState !== 'visible' || (idle && trackInFlight)) return;
  // state.track을 다시 읽어야 반응형(프록시) 객체다: 새로 만든 객체를 그대로 쓰면 첫 결과가 아래 비교에서 버려졌다
  if (state.track?.key !== key) state.track = { key, picks: {}, detour: null, result: null, waiting: null };
  const track = state.track;
  const picks = track.picks;
  // 다른 길을 골랐으면 그 환승역부터 경로를 바꿔 보낸다
  const legs = track.detour ? [...plan.legs.slice(0, track.detour.leg_index), ...track.detour.legs] : plan.legs;
  const firstPick = Math.min(...Object.keys(picks).map(Number));
  const request = ++trackNumber;
  trackInFlight = request;
  try {
    const response = await fetch('/api/route/track', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
      // 고른 열차는 picked, 그 뒤 구간은 서버가 다시 잇는다 (trip_id 없음)
      legs: legs.map((leg, index) => ({ line_id: leg.line_id, direction: leg.direction, origin: leg.origin, destination: leg.destination,
        ...(picks[index] ? { trip_id: picks[index], picked: true } : index > firstPick ? {} : { trip_id: leg.trip_id }) })),
      service_date: plan.legs[0].service_date,
      ...(state.result?.deadline ? { deadline: state.result.deadline } : {}),
      transfer_extra_minutes: Number(state.transferExtraMinutes), boarding_seconds: 30, transfer_overrides: state.transferOverrides,
    }) });
    const value = await response.json();
    if (request !== trackNumber || state.track !== track) return;
    if (!response.ok) throw new Error(value.error || '실시간 정보를 확인하지 못했어요.');
    track.result = value;
    track.waiting = null;
    state.trackError = '';
  } catch (error) {
    if (request === trackNumber) { state.trackError = error.message; track.waiting = null; }
  } finally {
    if (trackInFlight === request) trackInFlight = 0;
  }
}
// 환승에서 실제로 탄 열차를 고르면 그 뒤 구간을 다시 계산
function pickTransfer(index, tripId) {
  if (!state.track || state.track.key !== trackKey.value) return;
  const picks = Object.fromEntries(Object.entries(state.track.picks).filter(([key]) => Number(key) < index));
  state.track.picks = { ...picks, [index]: tripId };
  state.track.waiting = { leg_index: index, trip_id: tripId };
  trackTrip();
}
// 환승역부터 다른 노선으로 바꾸기: 그 뒤에 골랐던 열차는 지운다
function takeDetour(detour) {
  if (!state.track || state.track.key !== trackKey.value) return;
  state.track.picks = Object.fromEntries(Object.entries(state.track.picks).filter(([key]) => Number(key) < detour.leg_index));
  state.track.detour = { leg_index: detour.leg_index, legs: detour.legs };
  state.track.waiting = { leg_index: detour.leg_index, detour: true };
  trackTrip();
}
watch(trackKey, () => { state.track = null; state.trackError = ''; trackTrip(); });
// '지금 갱신': 뒤에서 받아 둔 결과가 있으면 그걸 바로 보여주고, 없으면 새로 계산한다
function refreshNow() {
  trackTrip();
  if (state.pending) return applyResult(state.pending);
  return search();
}
function onVisibility() {
  if (document.visibilityState !== 'visible') return;
  trackTrip({ idle: true });
  if (canRefresh()) search({ background: true });
}

onMounted(async () => {
  try {
    const response = await fetch('/api/network');
    if (!response.ok) throw new Error('노선도를 불러오지 못했습니다.');
    state.network = await response.json();
    const names = new Map(state.network.stations.map((station) => [station.name, station.id]));
    state.origin = names.get('대곡') || state.network.stations[0]?.id;
    state.destination = names.get('역삼') || state.network.stations.at(-1)?.id;
    try {
      const saved = JSON.parse(localStorage.getItem('yeoyu-route') || 'null');
      if (saved && stationById.value.has(saved.origin) && stationById.value.has(saved.destination)) {
        state.origin = saved.origin; state.destination = saved.destination;
      }
    } catch { /* ignore invalid saved routes */ }
    state.favorites = loadFavorites(window.localStorage);
    window.addEventListener('storage', onStorage);
    desktopQuery?.addEventListener?.('change', onDesktopChange);
    await refreshCollector();
    // 처음 열 때는 역만 채우고 검색하지 않는다: 사용자가 '검색'을 누를 때 계산 (불필요한 서버 계산·검색 중 입력 변경 방지)
    refreshTimer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      trackTrip({ idle: true });
      if (canRefresh()) search({ background: true });
    }, 15_000);
    collectorTimer = window.setInterval(refreshCollector, 30_000);
    document.addEventListener('visibilitychange', onVisibility);
  } catch (error) { state.formError = error.message; }
});
onUnmounted(() => {
  requestNumber += 1;
  searchController?.abort();
  window.clearInterval(refreshTimer); window.clearInterval(collectorTimer); window.clearTimeout(toastTimer);
  document.removeEventListener('visibilitychange', onVisibility);
  window.removeEventListener('storage', onStorage);
  desktopQuery?.removeEventListener?.('change', onDesktopChange);
});
</script>

<template>
  <SiteHeader />
  <!-- PC: 왼쪽 검색 조건 | (검색 후) 결과 패널 | 남은 화면 전체 노선도. 휴대폰: 위에서 아래로 쌓는다 -->
  <main class="app-shell" :class="{ 'has-results': showResults }">
    <IntroBanner />
    <div class="panel-search">
      <PlannerSidebar :network="state.network" :origin="state.origin" :destination="state.destination" :deadline="state.deadline" :time-mode="state.timeMode"
        :max-transfers="state.maxTransfers"
        :transfer-extra-minutes="state.transferExtraMinutes" :skip-trains="state.skipTrains" :transfer-overrides="state.transferOverrides"
        :form-error="state.formError" :searching="state.searching" @update:origin="setOrigin" @update:destination="setDestination" @update:deadline="setDeadline"
        @update:max-transfers="state.maxTransfers = $event; invalidate()" @update:transfer-extra-minutes="state.transferExtraMinutes = $event; invalidate()"
        @update:skip-trains="state.skipTrains = $event; invalidate()" @update:transfer-overrides="state.transferOverrides = $event; invalidate()"
        :favorites="favoriteItems" @save-favorite="saveFavorite" @apply-favorite="applyFavorite" @remove-favorite="deleteFavorite"
        @set-deadline="setDeadlineAfter" @update:time-mode="setTimeMode" @search="search" @toast="notify" />
      <button v-if="state.result && !state.resultsOpen" type="button" class="reopen-results" @click="state.resultsOpen = true">검색 결과 다시 보기 <AppIcon name="chevron-right" /></button>
      <div v-if="isDesktop" class="page-extras in-panel">
        <CollectorPanel :data="state.collectorData" :status="state.collectorStatus" :error="state.collectorError" :network="state.network" />
        <SiteFooter @open-about="aboutDialog?.open()" />
      </div>
    </div>
    <div v-show="showResults" class="panel-results">
        <JourneyResults ref="resultsSection" :result="state.result" :routes="routes" :category="state.category" :selected-key="state.selectedKey" :time-mode="state.timeMode"
          :origin-name="originName" :destination-name="destinationName" :network="state.network" :busy="state.busy"
          :update-note="state.updateNote" :detail-trip="shownTrip" :shift="state.shift"
          :track="trackView" :track-waiting="currentTrack?.waiting" :track-error="state.trackError" :planned-arrival="selectedTrip?.arrive_at" @pick-transfer="pickTransfer" @take-detour="takeDetour"
          :shift-busy="state.shiftBusy" :shift-error="state.shiftError" @shift="shiftTrip" @select-category="chooseCategory"
          @select-trip="selectTrip" @refresh="refreshNow" @close="state.resultsOpen = false" />
    </div>
    <div class="map-pane">
      <NetworkMap :network="state.network" :origin="state.origin" :destination="state.destination" :trip="shownTrip" @select-station="selectStation" @show-timetable="timetableDialog?.open($event)" @reset-selection="resetSelection" />
    </div>
  </main>
  <!-- 운행 데이터·꼬리말은 PC에서 앱 화면 아래(스크롤하면 보임) -->
  <div v-if="!isDesktop" class="page-extras">
    <CollectorPanel :data="state.collectorData" :status="state.collectorStatus" :error="state.collectorError" :network="state.network" />
    <SiteFooter @open-about="aboutDialog?.open()" />
  </div>
  <MethodDialog ref="aboutDialog" />
  <StationTimetable ref="timetableDialog" :network="state.network" @select-station="selectStation" />
  <ToastNotice :message="state.toast" />
  <AssistantPanel :network="state.network" @apply-plan="applyPlan" />
</template>
