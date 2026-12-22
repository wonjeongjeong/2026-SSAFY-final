<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue';
import { isWeekendService, serviceTime, WEEKEND_MESSAGE } from './serviceDay.js';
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

function localInput(date) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date).replace(' ', 'T');
}
const state = reactive({
  network: null, origin: null, destination: null,
  // timeMode: 'arrive' = deadline은 목표 도착 시각, 'depart' = deadline 칸이 출발 시각
  timeMode: 'arrive', deadline: localInput(new Date(Date.now() + 120 * 60_000)),
  // safetyMinutes: '추천 (5분 여유)' 탭의 도착 여유. 화면에서 고르지 않고 5분 고정 (탭이 여유 여부를 고르는 역할)
  safetyMinutes: 5, transferExtraMinutes: 2, skipTrains: 0, maxTransfers: 3, transferOverrides: {},
  // pending: 15초 자동 갱신으로 받은 새 결과. 보던 열차가 바뀌지 않게 화면(result)에는 '지금 갱신'을 눌러야 들어간다
  result: null, pending: null, busy: false, searching: false, formError: '', updateNote: '', category: defaultCategory('arrive'), selectedKey: null,
  // resultsOpen: PC에서 결과 패널(검색 조건 옆 카드)을 펼쳤는지. 검색하면 열리고 ✕로 닫는다
  hasSearched: false, resultsOpen: false, observations: [], collectorData: null, collectorStatus: '연결 중…', collectorError: '',
  tripSession: null, tripBusy: false, tripError: '', toast: '',
  // shift: 고른 경로의 이전차·다음차 { key, trip, offset(0 = 추천 열차, -1 = 한 대 앞), departed }
  shift: null, shiftBusy: false, shiftError: '',
});
const aboutDialog = ref(null);
const timetableDialog = ref(null);
const resultsSection = ref(null);
// 결과 패널은 검색을 시작한 뒤에만 보인다 (검색 전에는 검색 조건 + 노선도만)
const showResults = computed(() => state.resultsOpen && (state.hasSearched || Boolean(state.result)));
let requestNumber = 0, refreshTimer, collectorTimer, toastTimer;
let searchController = null, backgroundSearch = false, shiftNumber = 0;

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
  // 서버는 fewer_transfers를 경로 하나(객체)로 보낸다: 목록으로 펼치면 'is not iterable' 오류
  return [...(result.routes?.fastest || []), ...(result.fewer_transfers ? [result.fewer_transfers] : [])]
    .filter((trip, index, list) => list.findIndex((item) => item.route_key === trip.route_key) === index)
    .sort((a, b) => a.transfers - b.transfers || a.arrive_ts - b.arrive_ts);
});
const baseTrip = computed(() => routes.value.find((trip) => trip.route_key === state.selectedKey) || null);
// 이전차·다음차로 옮겼으면 그 열차를 자세한 내용·노선도·이동 시작에 쓴다
const selectedTrip = computed(() => (state.shift && state.shift.key === state.selectedKey ? state.shift.trip : baseTrip.value));

function notify(message) {
  state.toast = message;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => { state.toast = ''; }, 2600);
}
function invalidate() {
  if (state.tripSession) return;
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
function swapStations() {
  const previous = state.origin;
  state.origin = state.destination;
  state.destination = previous;
  invalidate();
}
// 휴대폰에서는 버튼을 누르자마자 결과 영역(계산 중 안내가 보이는 곳)으로 내려간다
function scrollToResults() {
  if (window.innerWidth < 781) resultsSection.value?.$el.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
function resetShift() { shiftNumber += 1; state.shift = null; state.shiftBusy = false; state.shiftError = ''; }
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
  if (state.tripSession) return updateTrip();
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

async function updateTrip() {
  const session = state.tripSession;
  if (!session || state.tripBusy || document.visibilityState !== 'visible') return;
  const leg = session.currentLeg;
  state.tripBusy = true;
  state.tripError = '';
  try {
    const response = await fetch('/api/trip/update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
      trip_id: leg.trip_id, service_date: leg.service_date, start_index: leg.start_index, end_index: leg.end_index,
      destination: session.destination, transfer_extra_minutes: session.transferExtra,
      boarding_seconds: session.boardingSeconds, max_transfers: session.maxTransfers, transfer_overrides: session.overrides,
    }) });
    const value = await response.json();
    if (!response.ok) throw new Error(value.error || '이동 경로를 갱신하지 못했습니다.');
    if (state.tripSession === session) session.latest = value;
  } catch (error) {
    if (state.tripSession === session) state.tripError = error.message;
  } finally { state.tripBusy = false; }
}
function startTrip() {
  if (!selectedTrip.value?.legs?.length) return;
  state.tripSession = {
    currentLeg: selectedTrip.value.legs[0], destination: state.destination,
    initialArrival: selectedTrip.value.arrive_at, latest: null,
    transferExtra: state.transferExtraMinutes, boardingSeconds: 30, maxTransfers: state.maxTransfers,
    overrides: { ...state.transferOverrides },
  };
  updateTrip();
}
function advanceTrip(continuation) {
  const next = continuation?.legs?.[0];
  if (!next || !state.tripSession) return;
  state.tripSession.currentLeg = next;
  state.tripSession.latest = null;
  updateTrip();
}
function stopTrip() { state.tripSession = null; state.tripError = ''; }
// '지금 갱신': 뒤에서 받아 둔 결과가 있으면 그걸 바로 보여주고, 없으면 새로 계산한다
function refreshNow() {
  if (state.tripSession) return updateTrip();
  if (state.pending) return applyResult(state.pending);
  return search();
}
function onVisibility() {
  if (document.visibilityState !== 'visible') return;
  if (state.tripSession && state.tripSession.latest?.status !== 'complete') updateTrip();
  else if (canRefresh()) search({ background: true });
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
    await refreshCollector();
    // 처음 열 때는 역만 채우고 검색하지 않는다: 사용자가 '검색'을 누를 때 계산 (불필요한 서버 계산·검색 중 입력 변경 방지)
    refreshTimer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (state.tripSession) { if (state.tripSession.latest?.status !== 'complete') updateTrip(); }
      else if (canRefresh()) search({ background: true });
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
        @set-deadline="setDeadlineAfter" @update:time-mode="setTimeMode" @search="search" @toast="notify" />
      <button v-if="state.result && !state.resultsOpen" type="button" class="reopen-results" @click="state.resultsOpen = true">검색 결과 다시 보기 <span aria-hidden="true">›</span></button>
    </div>
    <div v-show="showResults" class="panel-results">
        <JourneyResults ref="resultsSection" :result="state.result" :routes="routes" :category="state.category" :selected-key="state.selectedKey" :time-mode="state.timeMode"
          :origin-name="originName" :destination-name="destinationName" :network="state.network" :busy="state.busy"
          :update-note="state.updateNote" :trip-session="state.tripSession" :trip-error="state.tripError" :detail-trip="selectedTrip" :shift="state.shift"
          :shift-busy="state.shiftBusy" :shift-error="state.shiftError" @shift="shiftTrip" @select-category="chooseCategory"
          @select-trip="selectTrip" @refresh="refreshNow" @start-trip="startTrip" @stop-trip="stopTrip" @advance-trip="advanceTrip" @close="state.resultsOpen = false" />
    </div>
    <div class="map-pane">
      <NetworkMap :network="state.network" :origin="state.origin" :destination="state.destination" :trip="selectedTrip" @select-station="selectStation" @show-timetable="timetableDialog?.open($event)" @reset-selection="resetSelection" />
    </div>
  </main>
  <!-- 운행 데이터·꼬리말은 PC에서 앱 화면 아래(스크롤하면 보임) -->
  <div class="page-extras">
    <CollectorPanel :data="state.collectorData" :status="state.collectorStatus" :error="state.collectorError" :network="state.network" />
    <SiteFooter @open-about="aboutDialog?.open()" />
  </div>
  <MethodDialog ref="aboutDialog" />
  <StationTimetable ref="timetableDialog" :network="state.network" @select-station="selectStation" />
  <ToastNotice :message="state.toast" />
</template>
