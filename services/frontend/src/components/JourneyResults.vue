<script setup>
import AppIcon from './AppIcon.vue';
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';

const props = defineProps({
  result: Object, routes: { type: Array, default: () => [] }, category: String, selectedKey: String,
  originName: String, destinationName: String, network: Object, busy: Boolean, updateNote: String,
  // track: 보고 있는 경로의 실시간 따라가기 결과 (서버 /api/route/track). plannedArrival: 따라가기 전 처음 도착 시각
  track: Object, trackError: String, plannedArrival: String,
  // trackWaiting: 환승 열차·다른 길을 누르고 서버 결과를 기다리는 중 { leg_index, trip_id | detour }
  trackWaiting: Object,
  // detailTrip: 자세한 내용에 보일 경로 (이전차·다음차로 옮겼으면 그 열차). shift: { offset, departed }
  detailTrip: Object, shift: Object, shiftBusy: Boolean, shiftError: String, timeMode: { type: String, default: 'arrive' },
});
const emit = defineEmits(['select-category', 'select-trip', 'refresh', 'close', 'shift', 'pick-transfer', 'take-detour']);
// 탭 순서 = 화면 순서 (12/23 사용자 결정). 출발 기준: 가장 빨리 도착 · 환승 적게.
// 도착 기준: 가장 늦게 출발 · 추천 (N분 여유) · 환승 적게 ('가장 빨리 도착'은 출발 기준 검색과 같아 뺀다).
// 목표 시각을 맞추는 경로가 없으면(unreachable) 빈 탭 대신 '가장 빨리 도착'을 보인다
const labels = computed(() => (props.timeMode === 'depart' || props.result?.status === 'unreachable'
  ? { fastest: '가장 빨리 도착', fewest: '환승 적게' }
  : { latest: '가장 늦게 출발', recommended: `추천 (${props.result?.safety_minutes ?? 5}분 여유)`, fewest: '환승 적게' }));
const late = computed(() => ['latest', 'recommended'].includes(props.category));
const selectedTrip = computed(() => props.detailTrip || props.routes.find((trip) => trip.route_key === props.selectedKey) || null);
// 같은 열차가 번호만 바꿔 이어 달리는 곳(환승 basis 'same_train': 6호선 응암, 2호선 성수)은 화면에서 한 구간으로 합친다.
// 서버 응답과 실시간 따라가기(열차 번호 단위)는 나뉜 그대로 쓴다: index = 합친 구간의 첫 서버 구간 번호.
function mergedLegs(trip) {
  const legs = [], transfers = [];
  (trip?.legs || []).forEach((leg, i) => {
    const transfer = trip.transfer_details?.[i - 1];
    if (i && transfer?.basis === 'same_train') {
      const prev = legs[legs.length - 1];
      legs[legs.length - 1] = { ...prev, destination: leg.destination, arrive_at: leg.arrive_at,
        stop_stations: [...(prev.stop_stations || []), ...(leg.stop_stations || []).slice(1)],
        stop_times: prev.stop_times && leg.stop_times ? [...prev.stop_times, ...leg.stop_times.slice(1)] : null };
    } else {
      if (i) transfers.push(transfer);
      legs.push({ ...leg, index: i });
    }
  });
  return { legs, transfers };
}
const shownTrip = computed(() => mergedLegs(selectedTrip.value));
const shiftLabel = computed(() => {
  const offset = props.shift?.offset || 0;
  return offset ? `${Math.abs(offset)}대 ${offset < 0 ? '앞' : '뒤'} 열차` : '추천 열차';
});
const lineName = (id) => props.network?.lines.find((line) => line.id === id)?.name || id;
const lineColor = (id) => props.network?.lines.find((line) => line.id === id)?.color || '#66776a';
// 밝은 노선 색(수인분당선 노랑 등)은 짙은 글자 (서버 network.text_color)
const lineText = (id) => props.network?.lines.find((line) => line.id === id)?.text_color || '#ffffff';
const stationName = (id) => props.network?.stations.find((station) => station.id === id)?.name || id;
const lineBadge = (id) => id?.match(/^\d+$/) ? id : lineName(id);
const time = (value) => value ? new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value)) : '—';
// 도착 시각은 분 단위로 올림 (06:56:30 → 06:57): 늦게 잡는 쪽이 안전하고, 내림한 'N분 일찍 도착'과 숫자가 맞는다.
// 출발 시각은 그대로 내림 (일찍 나가는 쪽이 안전)
const arrival = (value) => value ? time(Math.ceil(Date.parse(value) / 60_000) * 60_000) : '—';
const tabNote = computed(() => {
  const deadline = props.result?.deadline ? time(props.result.deadline) : '', safety = props.result?.safety_minutes;
  if (props.timeMode === 'depart' || !deadline) return '';
  if (props.category === 'latest') return `${deadline}까지 도착할 수 있는 가장 늦은 출발 시각입니다.${safety ? ` ${safety}분 여유를 두려면 ‘추천 (${safety}분 여유)’ 탭을 보세요.` : ''}`;
  if (props.category === 'recommended') return safety ? `${deadline}보다 ${safety}분 이상 일찍 도착하는 조건입니다.` : '도착 여유가 0분이라 ‘가장 늦게 출발’과 같은 경로입니다.';
  return '';
});
// 수집 시간 밖 안내(서버 planner.COLLECTION_NOTE)는 경고 상자가 아니라 상태 줄에 작게. 경고 상자는 실제 주의할 것만
const isLiveNote = (text) => text.startsWith('실시간 지연은 평일');
const liveNote = computed(() => props.result?.warnings?.find(isLiveNote) || '');
const notices = computed(() => (props.result?.warnings || []).filter((item) => !item.startsWith('시간표 미확보') && !isLiveNote(item)));
const date = (value) => value ? new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', month: 'short', day: 'numeric' }).format(new Date(value)) : '';
const detail = ref(null);
// 경로를 고르면 아래 자세한 내용이 바로 보이게 내려간다
// 곧 오는 열차: 경로에서 타는 역마다 그 노선·방향으로 지금 들어오는 열차 2대 (서버 역 시간표, 실시간 지연 반영).
// 경로 자체는 바꾸지 않는 안내라 15초마다 새로 받는다
const upcoming = ref({});
let upcomingTimer, upcomingController;
const boardingStations = computed(() => [...new Set((selectedTrip.value?.legs || []).map((leg) => leg.origin))]);
async function loadUpcoming() {
  const stations = boardingStations.value;
  if (!stations.length || document.visibilityState !== 'visible') return;
  upcomingController?.abort();
  const controller = upcomingController = new AbortController();
  const values = await Promise.all(stations.map(async (station) => {
    try {
      const response = await fetch(`/api/station-timetable?station=${encodeURIComponent(station)}`, { cache: 'no-store', signal: controller.signal });
      return response.ok ? [station, await response.json()] : [station, null];
    } catch { return [station, null]; }
  }));
  if (controller === upcomingController) upcoming.value = Object.fromEntries(values.filter(([, value]) => value));
}
function upcomingFor(leg) {
  const groups = upcoming.value[leg.origin]?.groups || [];
  const now = Date.now();
  const trains = groups.filter((group) => group.line_id === leg.line_id && String(group.direction) === String(leg.direction))
    .flatMap((group) => group.trains)
    .map((train) => ({ key: train.trip_id || train.departure_at, destination: train.destination, at: Date.parse(train.departure_at) }))
    .filter((train) => train.at >= now - 30_000)
    .sort((a, b) => a.at - b.at)
    .slice(0, 2)
    .map((train) => ({ ...train, minutes: Math.max(0, Math.floor((train.at - now) / 60_000)) }));
  return trains.length ? trains : null;
}
watch(() => boardingStations.value.join('|'), () => { upcoming.value = {}; loadUpcoming(); }, { immediate: true });
onMounted(() => { upcomingTimer = window.setInterval(loadUpcoming, 15_000); });
onUnmounted(() => { window.clearInterval(upcomingTimer); upcomingController?.abort(); });

function chooseTrip(key) {
  emit('select-trip', key);
  nextTick(() => detail.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
}
// 실시간 따라가기: 처음 안내보다 도착이 얼마나 바뀌었는지, 환승마다 고를 수 있는 열차
const trackChange = computed(() => (props.track?.trip && props.plannedArrival
  ? Math.ceil(props.track.trip.arrive_ts / 60) - Math.ceil(Date.parse(props.plannedArrival) / 60_000) : 0));
const transferAt = (index) => props.track?.transfers?.find((item) => item.leg_index === index) || null;
const optionLabel = (option) => ({ earlier: '이전 열차', planned: '예정', later: '다음 열차' })[option.role];
// 환승이 밀렸을 때 그 환승역부터 더 빠른 다른 노선 (서버가 2분 이상 빠를 때만 준다)
const waitingAt = (index) => (props.trackWaiting?.leg_index === index ? props.trackWaiting : null);
// 누른 열차는 결과가 오기 전에도 바로 '고른 것'으로 표시한다
const pressed = (index, option) => (waitingAt(index)?.trip_id ? waitingAt(index).trip_id === option.trip_id : option.role === 'planned');
const detourAt = (index) => (props.track?.detour?.leg_index === index ? props.track.detour : null);
// 지금 달리는 열차가 1분 이상 늦거나 빠를 때만 (실시간으로 확인된 구간)
function legDelay(leg) {
  if (!props.track?.live_legs?.[leg.index]) return '';
  const minutes = Math.round(leg.delay_seconds / 60);
  return minutes >= 1 ? `지금 ${minutes}분 늦게 달리는 중` : minutes <= -1 ? `지금 ${-minutes}분 빨리 달리는 중` : '';
}
</script>

<template>
  <section class="results-section" aria-labelledby="result-title">
    <div class="results-heading"><div><h2 id="result-title" tabindex="-1">검색 결과</h2></div><button type="button" class="results-close" aria-label="검색 결과 닫기" @click="emit('close')"><AppIcon name="close" :size="22" /></button><span id="result-meta">{{ result ? `${time(result.as_of)} 기준 · 15초마다 새 정보 확인` : '출발 · 도착 · 환승 정보' }}</span></div>
    <div id="live-status" class="live-status"><i :class="{ 'is-muted': !result?.live?.used_anchors }"></i><span>{{ result ? (result.live.used_anchors ? '실시간 도착정보 반영' : result.routes?.fastest?.some(trip => trip.historical_legs) ? '시간표·과거 지연 반영' : '실제 시간표 기준') + (result.live.collected_at ? ` · ${time(result.live.collected_at)} 수신` : '') : '실제 시간표와 현재 도착정보를 확인합니다.' }}<small v-if="liveNote" class="live-note">{{ liveNote }}</small></span><button v-if="result" type="button" @click="emit('refresh')">지금 갱신 <AppIcon name="refresh" :size="15" /></button></div>
    <p id="update-note" class="update-note" aria-live="polite">{{ updateNote }}</p>
    <div id="results" :aria-busy="busy">
      <div v-if="busy && !result" class="search-progress"><span class="spinner"></span><div><b>경로 검색 중</b><p>열차 시간표와 환승 가능 여부를 확인하고 있습니다.</p></div></div>
      <div v-else-if="!result" class="empty-state"><span aria-hidden="true"><AppIcon name="route" :size="26" /></span><div><h3>경로를 검색해 주세요</h3><p>출발역·도착역과 시각을 설정하면 검색 결과가 표시됩니다.</p></div></div>
      <template v-else>
        <div v-if="notices.length" class="calculation-notice" role="note"><p v-for="warning in notices" :key="warning">{{ warning }}</p></div>
        <p v-if="result.status === 'unreachable'" class="form-error">목표 시각에 도착하는 열차 조합을 찾지 못해 '가장 빨리 도착' 경로를 보여드려요.</p>
        <div class="journey-tabs" role="group" aria-label="경로 정렬"><button v-for="(label, key) in labels" :key="key" type="button" :aria-pressed="category === key" @click="emit('select-category', key)">{{ label }}</button></div>
        <p v-if="tabNote" class="tab-note">{{ tabNote }}</p>
        <div v-if="routes.length" class="journey-options">
          <button v-for="(trip, index) in routes" :key="trip.route_key" type="button" class="journey-option" :class="{ selected: selectedKey === trip.route_key }" :aria-pressed="selectedKey === trip.route_key" @click="chooseTrip(trip.route_key)">
            <div class="option-top"><b>{{ index === 0 ? labels[category] : `대안 ${index + 1}` }}</b></div>
            <div class="option-times"><!-- 항상 출발 → 도착 순서. 탭의 핵심 시각(늦은 출발 탭은 출발, 나머지는 도착)만 크게 --><div><small>출발</small><component :is="late ? 'strong' : 'b'">{{ time(trip.board_at) }}</component></div><span class="option-arrow" aria-hidden="true">→</span><div><small>예상 도착</small><component :is="late ? 'b' : 'strong'">{{ arrival(trip.arrive_at) }}</component></div><span class="option-duration">{{ trip.duration_minutes }}분<small>환승 {{ trip.transfers }}회</small></span></div>
            <div class="option-lines"><template v-for="(leg, legIndex) in mergedLegs(trip).legs" :key="legIndex"><span v-if="legIndex">→</span><b class="line-dot" :style="{ background: lineColor(leg.line_id), color: lineText(leg.line_id) }">{{ lineBadge(leg.line_id) }}</b><em v-if="leg.express">급행</em></template><span v-if="trip.slack_minutes != null" class="deadline-status" :class="{ 'is-late': trip.slack_minutes < 0 }">{{ trip.slack_minutes >= 0 ? `${trip.slack_minutes}분 일찍 도착` : `목표보다 ${-trip.slack_minutes}분 늦음` }}</span></div>
          </button>
        </div>
        <div v-else class="empty-state"><span aria-hidden="true"><AppIcon name="info" :size="26" /></span><div><h3>{{ result.status === 'no_data' ? '계산 가능한 실제 운행이 없습니다.' : '이 조건으로 이용 가능한 경로가 없습니다.' }}</h3><p>목표 시각·환승 조건을 바꾸거나 다른 정렬을 확인해 주세요.</p></div></div>
        <div v-if="selectedKey && routes.some((item) => item.route_key === selectedKey)" ref="detail" id="journey-detail" class="itinerary">
          <div class="itinerary-heading"><h3>{{ originName }}<span>→</span>{{ destinationName }}</h3><span>{{ date(selectedTrip?.board_at) }} · {{ selectedTrip?.duration_minutes }}분</span></div>
          <!-- 이전차·다음차: 실제로 탄 열차가 추천 열차의 앞·뒤일 수 있어 같은 길로 열차만 바꿔 본다 -->
          <div class="train-shift" :aria-busy="shiftBusy">
            <button type="button" :disabled="shiftBusy" @click="emit('shift', 'prev')"><AppIcon name="chevron-left" :size="16" />이전차</button>
            <div><b>{{ shiftLabel }}</b><span>{{ time(selectedTrip?.board_at) }} 출발 → {{ arrival(selectedTrip?.arrive_at) }} 도착<template v-if="selectedTrip?.slack_minutes != null"> · {{ selectedTrip.slack_minutes >= 0 ? `${selectedTrip.slack_minutes}분 일찍` : `${-selectedTrip.slack_minutes}분 늦음` }}</template></span></div>
            <button type="button" :disabled="shiftBusy" @click="emit('shift', 'next')">다음차<AppIcon name="chevron-right" :size="16" /></button>
          </div>
          <p v-if="shift?.departed" class="shift-note">이 열차는 이미 출발했을 수 있어요.</p>
          <p v-if="shiftError" class="shift-note">{{ shiftError }}</p>
          <!-- 실시간 따라가기: 이 경로의 바로 그 열차들의 실시간 시각으로 다시 계산 (15초마다, 버튼 없음) -->
          <div v-if="track?.live?.available && track.trip" class="track-summary" :class="{ 'is-late': trackChange > 0, 'is-early': trackChange < 0 }" aria-live="polite">
            <b>{{ trackChange ? `실시간 예상 도착 ${arrival(track.trip.arrive_at)}` : `예정대로 가고 있어요 · ${arrival(track.trip.arrive_at)} 도착` }}</b>
            <span v-if="trackChange">처음보다 {{ Math.abs(trackChange) }}분 {{ trackChange > 0 ? '늦어요' : '빨라요' }}</span>
            <small v-if="track.live.collected_at">{{ time(track.live.collected_at) }} 실시간 정보</small>
          </div>
          <p v-if="track && !track.trip && track.reason" class="shift-note">{{ track.reason }}</p>
          <template v-for="(leg, index) in shownTrip.legs" :key="`${leg.trip_id}-${index}`">
            <div v-if="shownTrip.transfers[index - 1]" class="transfer-event"><span class="transfer-mark" aria-hidden="true"><AppIcon name="turn" :size="22" /></span><div><b>{{ stationName(shownTrip.transfers[index - 1].station) }} 환승 · {{ Math.ceil(shownTrip.transfers[index - 1].total_seconds / 60) }}분 소요</b><p>걷기 {{ Math.ceil(shownTrip.transfers[index - 1].walk_seconds / 60) }}분 · 여유 {{ Math.ceil((shownTrip.transfers[index - 1].extra_seconds + shownTrip.transfers[index - 1].boarding_seconds) / 60) }}분 · 대기 {{ Math.max(0, Math.floor(shownTrip.transfers[index - 1].wait_seconds / 60)) }}분</p>
              <template v-if="transferAt(leg.index)">
                <p v-if="transferAt(leg.index).missed" class="transfer-missed"><AppIcon name="warning" :size="16" /> 지연 때문에 예정 열차를 놓칠 수 있어요. 탈 수 있는 열차로 다시 계산했어요.</p>
                <!-- 실제로 탄 열차를 누르면 그 열차로 뒤 구간·도착을 다시 계산한다 -->
                <div class="transfer-options" role="group" :aria-label="`${stationName(transferAt(leg.index).station)}에서 탈 열차`">
                  <button v-for="option in transferAt(leg.index).options" :key="option.trip_id" type="button" :aria-pressed="pressed(leg.index, option)" :disabled="!!waitingAt(leg.index)" @click="emit('pick-transfer', leg.index, option.trip_id)">
                    <em>{{ optionLabel(option) }}</em><span>{{ time(option.board_at) }} 탑승 → {{ option.arrive_at ? `${arrival(option.arrive_at)} 도착` : '이후 열차 없음' }}</span>
                  </button>
                </div>
                <p v-if="waitingAt(leg.index)" class="transfer-waiting" aria-live="polite">{{ waitingAt(leg.index).detour ? '다른 길로 바꾸는 중…' : '그 열차로 다시 계산 중…' }}</p>
                <button v-if="detourAt(leg.index) && !waitingAt(leg.index)" type="button" class="transfer-detour" @click="emit('take-detour', detourAt(leg.index))">
                  다른 길이 {{ detourAt(leg.index).saved_minutes }}분 빨라요 · {{ detourAt(leg.index).lines.map(lineName).join(' → ') }} ({{ arrival(detourAt(leg.index).arrive_at) }} 도착) <AppIcon name="chevron-right" :size="16" />
                </button>
              </template></div></div>
            <article class="ride-event" :style="{ '--ride-color': lineColor(leg.line_id) }"><div class="ride-time">{{ time(leg.board_at) }}<span>{{ arrival(leg.arrive_at) }}</span></div><div class="ride-content"><div><b class="line-dot" :style="{ background: lineColor(leg.line_id), color: lineText(leg.line_id) }">{{ lineBadge(leg.line_id) }}</b><strong>{{ lineName(leg.line_id) }}</strong><span class="train-type">{{ leg.express ? '급행' : '일반' }}<template v-if="leg.live_train_no"> · {{ leg.live_train_no }}</template></span></div><h4>{{ stationName(leg.origin) }} → {{ stationName(leg.destination) }}</h4><p>{{ leg.direction_label }}</p><p v-if="legDelay(leg)" class="leg-delay">{{ legDelay(leg) }}</p><p v-if="upcomingFor(leg)" class="upcoming-trains">곧 오는 열차: <template v-for="(train, n) in upcomingFor(leg)" :key="train.key"><span v-if="n"> · </span><b>{{ train.minutes ? `${train.minutes}분 후` : '곧 도착' }}</b> ({{ train.destination }}행)</template></p><details class="stop-list"><summary>{{ leg.stop_stations.length - 1 }}개 역 이동 · 정차역 보기</summary><ol><li v-for="(station, n) in leg.stop_stations" :key="`${station}-${n}`"><span>{{ leg.stop_times ? (n ? arrival(leg.stop_times[n]) : time(leg.stop_times[n])) : '' }}</span>{{ stationName(station) }}</li></ol></details></div></article>
          </template>
          <p class="itinerary-foot">{{ selectedTrip?.skip_trains ? `각 탑승에서 앞의 ${selectedTrip.skip_trains}대를 보내는 가정을 적용했습니다. ` : '' }}열차 출도착은 예측이며 운행 상황에 따라 달라집니다. 실제 탑승 여부는 현장에서 확인해 주세요.</p>
        </div>
        <details class="data-coverage"><summary>계산 범위와 추정 기준</summary><p>시간표 {{ result.coverage.line_ids.length }}개 노선 · 현재 운행 {{ result.live.matched_trains }}편에 실시간 ETA 연결</p><p v-for="warning in result.warnings.filter((item) => item.startsWith('시간표 미확보'))" :key="warning">{{ warning }}</p><p v-if="result.coverage.partial_lines?.length">일부 운행·정차역 시간표만 확보: {{ result.coverage.partial_lines.map((item) => item.name).join(', ') }}</p><p v-for="assumption in result.assumptions" :key="assumption">· {{ assumption }}</p></details>
      </template>
    </div>
  </section>
</template>
