<script setup>
import AppIcon from './AppIcon.vue';
import { onUnmounted, ref } from 'vue';

// 역 시간표 창: 지금부터 1시간 안에 떠나는 열차를 노선·방면별로 (서버 /api/station-timetable)
// 큰 시각은 원래 시간표, 늦는 열차는 옆에 'N분 늦음 · 예상 시각'.
// 'N분 뒤'는 예상 '도착' 시각까지 남은 분(내림, 카카오맵처럼 도착 기준). 창이 열려 있으면 15초마다 줄어들고 새로 받는다
const props = defineProps({ network: Object });
const emit = defineEmits(['select-station']);
const dialog = ref(null);
const stationId = ref(null);
const data = ref(null);
const loading = ref(false);
const error = ref('');
let requestNumber = 0;

const line = (id) => props.network?.lines.find((item) => item.id === id) || {};
const badge = (id) => (/^\d+$/.test(id) ? id : line(id).name || id);
const time = (value) => new Date(value).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Seoul' });
const now = ref(Date.now());
const minutesLeft = (train) => Math.max(0, Math.floor((Date.parse(train.arrival_at || train.departure_at) - now.value) / 60_000));
let timer = null;
function stop() { window.clearInterval(timer); timer = null; }
onUnmounted(stop);
const stationName = () => data.value?.name || props.network?.stations.find((item) => item.id === stationId.value)?.name || '';

// background: 15초 자동 갱신. 실패해도 보던 시간표는 그대로 둔다
async function load({ background = false } = {}) {
  const request = ++requestNumber;
  loading.value = true; error.value = '';
  try {
    const response = await fetch(`/api/station-timetable?station=${encodeURIComponent(stationId.value)}`, { cache: 'no-store' });
    const result = await response.json();
    if (request !== requestNumber) return;
    if (!response.ok) throw new Error(result.error || '시간표를 불러오지 못했습니다.');
    data.value = result;
  } catch (failure) {
    if (request === requestNumber && !(background && data.value)) error.value = failure.message;
  } finally {
    if (request === requestNumber) loading.value = false;
  }
}
function open(id) {
  stationId.value = id; data.value = null; now.value = Date.now();
  dialog.value?.showModal();
  load();
  stop();
  timer = window.setInterval(() => {
    now.value = Date.now();
    if (document.visibilityState === 'visible' && !loading.value) load({ background: true });
  }, 15_000);
}
function close() { dialog.value?.close(); }
function choose(role) { emit('select-station', { id: stationId.value, role }); close(); }
defineExpose({ open, close });
</script>

<template>
  <dialog ref="dialog" class="timetable-dialog" aria-labelledby="timetable-title" @close="stop">
    <button type="button" class="dialog-close" aria-label="시간표 닫기" @click="close"><AppIcon name="close" :size="22" /></button>
        <h2 id="timetable-title">{{ stationName() }} 열차 시간표</h2>
    <p class="timetable-meta">
      지금부터 1시간 안에 떠나는 열차
      <span v-if="data"> · {{ data.live.available ? (data.live.used_anchors ? '실시간 반영' : '실시간 정보 확인됨') : '시간표 기준' }} · {{ time(data.as_of) }} 기준</span>
      <button type="button" class="text-button" :disabled="loading" @click="load">새로고침 <AppIcon name="refresh" :size="15" /></button>
    </p>
    <!-- 실시간 정보는 수집 시간에만 들어온다: 그 밖에는 왜 시간표 기준인지 작게 알려준다 -->
    <p v-if="data && !data.live.available" class="timetable-live-note">실시간 지연은 평일 06:30–09:30, 17:30–20:30에 반영돼요. 지금은 시간표 기준이에요.</p>
    <div v-if="loading && !data" class="timetable-empty"><span class="spinner"></span>시간표를 불러오고 있습니다.</div>
    <p v-else-if="error" class="form-error">{{ error }}</p>
    <div v-else-if="data && !data.groups.length" class="timetable-empty">1시간 안에 이 역에서 떠나는 열차가 없습니다.</div>
    <div v-else-if="data" class="timetable-groups">
      <section v-for="group in data.groups" :key="`${group.line_id}-${group.direction}-${group.toward}`" class="timetable-group">
        <h3><b class="line-dot" :style="{ background: line(group.line_id).color, color: line(group.line_id).text_color || '#fff' }">{{ badge(group.line_id) }}</b>{{ group.toward }} 방면</h3>
        <ol>
          <li v-for="train in group.trains" :key="`${train.trip_id || train.train_no}-${train.scheduled_at}`">
            <strong>{{ time(train.scheduled_at || train.departure_at) }}</strong>
            <span class="timetable-left">{{ minutesLeft(train) ? `${minutesLeft(train)}분 뒤` : '곧 도착' }}</span>
            <span class="timetable-destination">{{ train.destination }}행 <span v-if="train.live_train_no" class="timetable-train-no">{{ train.live_train_no }}열차</span><em v-if="train.express">급행</em></span>
            <small :class="{ 'is-live': train.basis === '실시간' }">{{ train.basis }}{{ train.delay_minutes > 0 ? ` · ${train.delay_minutes}분 늦음 · ${time(train.departure_at)} 예상` : '' }}</small>
          </li>
        </ol>
      </section>
    </div>
    <div class="timetable-actions">
      <button type="button" class="search-button" @click="choose('origin')">출발지로 선택</button>
      <button type="button" class="search-button is-light" @click="choose('destination')">도착지로 선택</button>
    </div>
  </dialog>
</template>
