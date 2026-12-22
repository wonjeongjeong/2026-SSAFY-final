<script setup>
import AppIcon from './AppIcon.vue';
import { computed, ref, watch } from 'vue';
import { isWeekendService, serviceTime, WEEKEND_MESSAGE } from '../serviceDay.js';

const props = defineProps({
  network: { type: Object, default: null }, origin: String, destination: String,
  deadline: String, timeMode: { type: String, default: 'arrive' }, maxTransfers: Number,
  transferExtraMinutes: Number, skipTrains: Number, transferOverrides: { type: Object, default: () => ({}) },
  formError: String, searching: Boolean, favorites: { type: Array, default: () => [] },
});
const emit = defineEmits([
  'update:origin', 'update:destination', 'update:deadline',
  'update:maxTransfers', 'update:transferExtraMinutes',
  'update:skipTrains', 'update:transferOverrides', 'search',
  'set-deadline', 'toast', 'update:timeMode', 'save-favorite', 'apply-favorite', 'remove-favorite',
]);

const queries = ref({ origin: '', destination: '' });
const activeField = ref(null);
const highlighted = ref(-1);
const overrideStation = ref('');
const overrideFrom = ref('');
const overrideTo = ref('');
const overrideMinutes = ref(8);
// 자주 가는 경로는 접어 두는 것이 기본. 펼침 상태는 이 브라우저에 기억한다 (저장이 막힌 브라우저면 매번 접힌 채로)
const FAVORITES_OPEN_KEY = 'yeoyu-favorites-open';
const favoritesOpen = ref(readFavoritesOpen());
function readFavoritesOpen() { try { return window.localStorage.getItem(FAVORITES_OPEN_KEY) === '1'; } catch { return false; } }
function onFavoritesToggle(event) {
  favoritesOpen.value = event.target.open;
  try { window.localStorage.setItem(FAVORITES_OPEN_KEY, favoritesOpen.value ? '1' : '0'); } catch { /* storage may be disabled */ }
}

function station(id) { return props.network?.stations.find((item) => item.id === id); }
function lineName(id) { return props.network?.lines.find((item) => item.id === id)?.name || id; }
function setQuery(which, value) { queries.value[which] = value; highlighted.value = -1; activeField.value = which; emit(`update:${which}`, null); }
function suggestions(which) {
  const query = queries.value[which].trim();
  return (props.network?.stations || []).filter((item) => !query || item.name.includes(query) || (item.aliases || []).some((alias) => alias.includes(query)))
    .sort((a, b) => Number(b.name === query) - Number(a.name === query)).slice(0, 10);
}
function choose(which, item) {
  emit(`update:${which}`, item.id);
  queries.value[which] = item.name;
  activeField.value = null;
  highlighted.value = -1;
}
function onKey(which, event) {
  const options = suggestions(which);
  if (event.key === 'Escape') { activeField.value = null; return; }
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    if (!options.length) return;
    activeField.value = which;
    highlighted.value = (highlighted.value + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
  } else if (event.key === 'Enter' && activeField.value === which && options[highlighted.value]) {
    event.preventDefault(); choose(which, options[highlighted.value]);
  }
}
function closeSuggestions(which) { window.setTimeout(() => { if (activeField.value === which) activeField.value = null; }, 120); }
// 고를 수 있는 도착 시각: 지금 ~ 7일 뒤 (서버 planner.py LIMIT_DAYS와 같게). 달력에서 지난 날짜가 막힌다.
const LIMIT_DAYS = 7;
function deadlineBound(days) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
    .format(new Date(Date.now() + days * 86_400_000)).replace(' ', 'T');
}
// 빠른 선택: 도착 기준은 1~2시간 뒤, 출발 기준은 지금~1시간 뒤
const shortcuts = computed(() => (props.timeMode === 'depart' ? [0, 30, 60] : [60, 90, 120]));
function shortcutLabel(minutes) {
  return { 0: '지금', 30: '30분 뒤', 60: '1시간 뒤', 90: '1시간 반 뒤', 120: '2시간 뒤' }[minutes];
}
// 주말을 고르면 입력칸 아래에 바로 안내하고 검색 버튼을 막는다 (브라우저 달력은 요일만 골라 막을 수 없다)
const weekend = computed(() => Boolean(props.deadline) && isWeekendService(serviceTime(props.deadline, props.timeMode === 'depart')));
function shortcutActive(minutes) {
  return Boolean(props.deadline) && Math.abs(Date.parse(props.deadline) - Date.now() - minutes * 60_000) < 90_000;
}

watch(() => props.origin, (id, oldId) => {
  if (id && station(id)) queries.value.origin = station(id).name;
  else if (!id && oldId && queries.value.origin === station(oldId)?.name) queries.value.origin = '';
});
watch(() => props.destination, (id, oldId) => {
  if (id && station(id)) queries.value.destination = station(id).name;
  else if (!id && oldId && queries.value.destination === station(oldId)?.name) queries.value.destination = '';
});

const overrideSummary = computed(() => Object.entries(props.transferOverrides).map(([key, seconds]) => {
  const [stationId, from, to] = key.split(':');
  return `${station(stationId)?.name || stationId} ${lineName(from)}→${lineName(to)} ${seconds / 60}분`;
}).join(' / ') || '직접 설정 없음');

function applyOverride() {
  const place = props.network?.stations.find((item) => item.name === overrideStation.value.trim());
  const from = props.network?.lines.find((item) => item.name === overrideFrom.value.trim());
  const to = props.network?.lines.find((item) => item.name === overrideTo.value.trim());
  const minutes = Number(overrideMinutes.value);
  if (!place || !from || !to || !place.lines.includes(from.id) || !place.lines.includes(to.id) || !Number.isFinite(minutes) || minutes < 0 || minutes > 60) {
    emit('toast', '역·노선·시간을 확인해 주세요.'); return;
  }
  emit('update:transferOverrides', { ...props.transferOverrides, [`${place.id}:${from.id}:${to.id}`]: Math.round(minutes * 60) });
  emit('toast', '해당 방향의 환승 이동시간을 적용했어요.');
}
</script>

<template>
  <aside class="sidebar" id="planner">
    <section class="planner-card">
      <div class="card-heading"><h2>검색 조건</h2></div>
      <!-- 자주 가는 경로: 검색 조건 맨 위, 기본은 접힘. 펼치면 한 줄에 하나씩, 누르면 조건을 채우고 바로 검색 (이 기기·브라우저에만 저장, App.vue · favorites.js) -->
      <details class="favorites" :open="favoritesOpen" @toggle="onFavoritesToggle">
        <summary class="favorites-head"><span class="favorites-title">자주 가는 경로<span class="favorites-count">{{ favorites.length }}</span></span><span class="favorites-caret" aria-hidden="true"></span></summary>
        <ul v-if="favorites.length" class="favorite-list">
          <li v-for="item in favorites" :key="item.key" :class="{ 'is-broken': !item.valid }">
            <button type="button" class="favorite-apply" :disabled="!item.valid || searching"
              :aria-label="item.valid ? `${item.originName}에서 ${item.destinationName}, ${item.mode === 'depart' ? '출발' : '도착'} ${item.time} 검색` : `${item.originName}에서 ${item.destinationName}, 역 정보가 바뀌어 쓸 수 없음`"
              @click="emit('apply-favorite', item.key)">
              <b>{{ item.originName }} <span aria-hidden="true">→</span> {{ item.destinationName }}</b>
              <small>{{ item.valid ? `${item.mode === 'depart' ? '출발' : '도착'} ${item.time}` : '역 정보 바뀜' }}</small></button>
            <button type="button" class="favorite-remove" :aria-label="`${item.originName}에서 ${item.destinationName} 경로 지우기`" @click="emit('remove-favorite', item.key)"><AppIcon name="close" :size="16" /></button>
          </li>
        </ul>
        <p v-else class="favorite-empty">자주 가는 구간을 저장하면 다음부터 한 번에 검색해요.</p>
        <button type="button" class="favorite-save" :disabled="!origin || !destination" @click="emit('save-favorite')"><AppIcon name="star" :size="16" /> 지금 경로 저장 <small>이 기기·브라우저에만 저장돼요</small></button>
      </details>
      <form id="planner-form" @submit.prevent="emit('search', { scroll: true })">
        <div class="station-fields">
          <div class="station-rail"><i></i><span></span><i></i></div>
          <div class="station-inputs">
            <div v-for="which in ['origin', 'destination']" :key="which" class="station-field">
              <label :for="which">{{ which === 'origin' ? '출발역' : '도착역' }}</label>
              <div class="autocomplete">
                <input :id="which" :value="queries[which]" autocomplete="off" role="combobox" aria-autocomplete="list"
                  :aria-controls="`${which}-options`" :aria-expanded="activeField === which"
                  :placeholder="which === 'origin' ? '출발역 검색' : '도착역 검색'" required
                  @input="setQuery(which, $event.target.value)" @focus="activeField = which"
                  @keydown="onKey(which, $event)" @blur="closeSuggestions(which)">
                <div :id="`${which}-options`" class="suggestions" role="listbox" :hidden="activeField !== which">
                  <button v-for="(item, index) in suggestions(which)" :id="`${which}-option-${index}`" :key="item.id"
                    type="button" class="suggestion" :class="{ highlighted: index === highlighted }" role="option"
                    :aria-selected="index === highlighted" @mousedown.prevent @click="choose(which, item)">
                    {{ item.name }}<small><b v-for="line in item.lines" :key="line" class="line-dot"
                      :style="{ background: network.lines.find((row) => row.id === line)?.color || '#66776a', color: network.lines.find((row) => row.id === line)?.text_color || '#ffffff' }">{{ line.match(/^\d+$/) ? line : lineName(line) }}</b></small>
                  </button>
                  <div v-if="!suggestions(which).length" class="no-suggestions">지원하는 역을 찾을 수 없어요.</div>
                </div>
              </div>
            </div>
          </div>
          <button type="button" id="swap" class="swap-button" aria-label="출발역과 도착역 바꾸기"
            @click="emit('update:origin', destination); emit('update:destination', origin)"><AppIcon name="swap" :size="20" /></button>
        </div>
        <div class="time-mode" role="group" aria-label="시각 기준">
          <button v-for="mode in ['arrive', 'depart']" :key="mode" type="button" :class="{ active: timeMode === mode }" :aria-pressed="timeMode === mode"
            @click="emit('update:timeMode', mode)">{{ mode === 'arrive' ? '도착 시각 기준' : '출발 시각 기준' }}</button></div>
        <label class="field-label" for="deadline"><span class="label-icon" aria-hidden="true"><AppIcon name="clock" :size="16" /></span>{{ timeMode === 'depart' ? '출발 시각' : '도착할 시각' }}</label>
        <!-- 출발 기준은 지난 시각도 허용(서버가 '지금 출발'로 계산)해서 min을 두지 않는다 -->
        <input id="deadline" type="datetime-local" class="date-input" required :value="deadline" :min="timeMode === 'depart' ? undefined : deadlineBound(0)" :max="deadlineBound(LIMIT_DAYS)"
          @focus="$forceUpdate()" @input="emit('update:deadline', $event.target.value)">
        <div class="time-shortcuts"><button v-for="minutes in shortcuts" :key="minutes" type="button"
          :class="{ active: shortcutActive(minutes) }" :data-offset="minutes"
          @click="emit('set-deadline', minutes)">{{ shortcutLabel(minutes) }}</button></div>
        <p v-if="weekend" class="weekend-note" role="status">{{ WEEKEND_MESSAGE }}</p>
        <div class="option-fields">
          <label for="max-transfers">최대 환승<select id="max-transfers" :value="maxTransfers" @change="emit('update:maxTransfers', Number($event.target.value))"><option value="1">1회</option><option value="2">2회</option><option value="3">3회</option><option value="4">4회</option></select></label>
        </div>
        <p v-if="formError" id="form-error" class="form-error" role="alert">{{ formError }}</p>
        <button type="submit" class="search-button" id="search-button" :class="{ 'is-searching': searching }" :disabled="!network || searching || weekend" :aria-busy="searching">
          <template v-if="searching">경로를 찾는 중…<span class="button-spinner" aria-hidden="true"></span></template>
          <template v-else>경로 검색 <span class="search-arrow" aria-hidden="true"><AppIcon name="arrow" :size="20" /></span></template></button>
      </form>
      <p class="form-footnote">승강장 기준입니다.<br>역까지 이동하는 시간은 별도로 고려해 주세요.</p>
    </section>
    <details class="simulation-settings"><summary><AppIcon name="plus" :size="16" /> 환승 · 대기 설정</summary><div class="simulation-body">
      <label class="setting-label" for="transfer-extra">환승 이동 후 추가 여유<select id="transfer-extra" :value="transferExtraMinutes" @change="emit('update:transferExtraMinutes', Number($event.target.value))"><option value="0">0분</option><option value="1">1분</option><option value="2">2분</option><option value="3">3분</option><option value="5">5분</option></select></label>
      <p>공식 최단 환승시간 또는 명시한 가정에 더합니다. 모든 탑승에 승차 여유 30초를 둡니다.</p>
      <label class="setting-label" for="skip-trains">혼잡으로 열차를 보내는 경우<select id="skip-trains" :value="skipTrains" @change="emit('update:skipTrains', Number($event.target.value))"><option value="0">바로 탑승 가정</option><option value="1">각 탑승에서 1대 보냄</option><option value="2">각 탑승에서 2대 보냄</option></select></label>
      <p>실시간 승강장 혼잡도는 아직 연결되지 않았습니다. 보내는 횟수는 가정이며, 다음 실제 열차로 다시 계산합니다.</p>
      <details id="transfer-overrides"><summary>역·방향별 환승시간 직접 설정</summary><div class="override-fields">
        <label>환승역<input v-model="overrideStation" list="station-names" placeholder="예: 서울역"></label>
        <label>내리는 노선<input v-model="overrideFrom" list="line-names" placeholder="예: GTX-A"></label>
        <label>갈아탈 노선<input v-model="overrideTo" list="line-names" placeholder="예: 4호선"></label>
        <label>이동시간(분)<input v-model.number="overrideMinutes" type="number" min="0" max="60" step="0.5"></label>
        <button type="button" id="apply-transfer" @click="applyOverride">환승시간 적용</button>
        <button type="button" id="clear-transfers" @click="emit('update:transferOverrides', {})">직접 설정 지우기</button>
        <p id="override-summary">{{ overrideSummary }}</p>
      </div></details>
    </div></details>
    <datalist id="station-names"><option v-for="item in network?.stations || []" :key="item.id" :value="item.name" /></datalist>
    <datalist id="line-names"><option v-for="item in network?.lines || []" :key="item.id" :value="item.name" /></datalist>
  </aside>
</template>
