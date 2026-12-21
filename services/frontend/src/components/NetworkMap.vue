<script setup>
import { computed, nextTick, ref, watch } from 'vue';

const props = defineProps({ network: Object, origin: String, destination: String, trip: Object, observations: { type: Array, default: () => [] } });
const emit = defineEmits(['select-station', 'show-timetable', 'reset-selection']);
const svg = ref(null);
const focusLine = ref(null);
const zoom = ref(1);
const center = ref({ x: 1550, y: 1050 });
const drag = ref(null);
const justDragged = ref(false);
const menu = ref(null);   // 역을 누르면 뜨는 메뉴 { id, x, y, above }
const menuRef = ref(null);
const expressLines = new Set(['GTX-A']);
const viewBox = computed(() => {
  const width = (props.network?.map.width || 3100) / zoom.value;
  const height = (props.network?.map.height || 2100) / zoom.value;
  return `${center.value.x - width / 2} ${center.value.y - height / 2} ${width} ${height}`;
});
const routeStations = computed(() => new Set(props.trip?.legs.flatMap((leg) => leg.stations) || []));
const edgeMap = computed(() => {
  const map = new Map();
  for (const edge of props.network?.edges || []) {
    map.set(`${edge.line_id}:${edge.origin}:${edge.destination}`, edge.points);
    map.set(`${edge.line_id}:${edge.destination}:${edge.origin}`, [...edge.points].reverse());
  }
  return map;
});
const trains = computed(() => {
  const slots = new Map();
  return props.observations.flatMap((entry) => {
    const line = props.network?.lines.find((item) => item.name === entry.line);
    if (!line || (focusLine.value && focusLine.value !== line.id)) return [];
    const stale = Date.now() - new Date(entry.collected_at).getTime() > 120_000;
    return (entry.trains || []).flatMap((train) => {
      const norm = (value) => String(value ?? '').replace(/[\s·]/g, '').replace(/\(.*?\)/g, '');
      const station = props.network.stations.find((item) => item.lines.includes(line.id) && [item.name, ...(item.aliases || [])].some((name) => norm(name) === norm(train.station_name)));
      if (!station) return [];
      const slot = slots.get(station.id) || 0;
      slots.set(station.id, slot + 1);
      return [{ ...train, line, station, stale, x: station.x + (slot % 4) * 11 - 15, y: station.y - 17 - Math.floor(slot / 4) * 11, express: ['1', '7'].includes(train.express_code) }];
    });
  });
});

function lineName(id) { return props.network?.lines.find((line) => line.id === id)?.name || id; }
function lineLabel(id) { return /^\d+$/.test(id) ? id : lineName(id); }
function pointString(points) { return points.map((point) => point.join(',')).join(' '); }
function shapeFor(station) {
  const points = (station.points || []).map(([x, y]) => [x - station.x, y - station.y]);
  if (points.length < 2) return null;
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (list) => {
    const out = [];
    for (const point of list) { while (out.length >= 2 && cross(out.at(-2), out.at(-1), point) <= 0) out.pop(); out.push(point); }
    return out;
  };
  const sorted = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const hull = [...half(sorted).slice(0, -1), ...half([...sorted].reverse()).slice(0, -1)];
  const xs = points.map((point) => point[0]), ys = points.map((point) => point[1]);
  return { points: pointString(hull.length ? hull : points.slice(0, 1)), closed: hull.length > 2,
    box: { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) } };
}
function labelFor(station, shape) {
  if (station.label) return { x: station.label.dx, y: station.label.dy, anchor: station.label.anchor, rotate: '', size: station.label.size };
  const position = station.label_position || 'E', box = shape?.box || { left: 0, right: 0, top: 0, bottom: 0 };
  const x = position.includes('W') ? box.left - 15 : position.includes('E') ? box.right + 15 : (box.left + box.right) / 2;
  const y = position.includes('N') ? box.top - 15 : position.includes('S') ? box.bottom + 25 : (box.top + box.bottom) / 2 + 5;
  return { x, y, anchor: x < 0 ? 'end' : x > 0 ? 'start' : 'middle', rotate: '', size: null };
}
function routePoints(leg) {
  const points = [];
  for (let i = 0; i < leg.stations.length - 1; i++) {
    const from = leg.stations[i], to = leg.stations[i + 1];
    const edge = edgeMap.value.get(`${leg.line_id}:${from}:${to}`);
    const a = props.network.stations.find((station) => station.id === from), b = props.network.stations.find((station) => station.id === to);
    points.push(...(edge || [[a.x, a.y], [b.x, b.y]]));
  }
  return pointString(points);
}
function fitStations(ids) {
  const stations = ids.map((id) => props.network.stations.find((station) => station.id === id)).filter(Boolean);
  if (!stations.length) return;
  const xs = stations.map((station) => station.x), ys = stations.map((station) => station.y);
  center.value = { x: (Math.min(...xs) + Math.max(...xs)) / 2, y: (Math.min(...ys) + Math.max(...ys)) / 2 };
  zoom.value = Math.min(7, Math.max(.8, Math.min(props.network.map.width / (Math.max(...xs) - Math.min(...xs) + 300), props.network.map.height / (Math.max(...ys) - Math.min(...ys) + 260))));
}
function focus(id) {
  focusLine.value = id;
  if (id) fitStations(props.network.lines.find((line) => line.id === id)?.stations || []);
  else showHome();
}
// 첫 화면 = 서울 도심(2호선 순환선)에 맞춘 확대. '전체'·⛶ 버튼도 같은 화면으로 돌아온다 (12/22)
function showHome() {
  const ring = props.network?.lines.find((line) => line.id === '2')?.stations || [];
  if (ring.length) fitStations(ring);
  else if (props.network) { zoom.value = 1; center.value = { x: props.network.map.width / 2, y: props.network.map.height / 2 }; }
}
function zoomBy(factor) { zoom.value = Math.max(.8, Math.min(10, zoom.value * factor)); }
function pointerDown(event) {
  if (event.target.closest('[data-station]')) return;
  drag.value = { x: event.clientX, y: event.clientY, center: { ...center.value }, moved: false };
  svg.value.setPointerCapture(event.pointerId);
}
function pointerMove(event) {
  if (!drag.value) return;
  const scale = props.network.map.width / zoom.value / svg.value.getBoundingClientRect().width;
  const dx = event.clientX - drag.value.x, dy = event.clientY - drag.value.y;
  if (Math.abs(dx) + Math.abs(dy) > 5) drag.value.moved = true;
  center.value = { x: drag.value.center.x - dx * scale, y: drag.value.center.y - dy * scale };
  svg.value.classList.toggle('dragging', drag.value.moved);
}
function pointerUp() {
  if (drag.value?.moved) { justDragged.value = true; window.setTimeout(() => { justDragged.value = false; }, 50); }
  drag.value = null;
  svg.value?.classList.remove('dragging');
}
// 역을 누르면 그 자리에 메뉴(출발지로 / 도착지로 / 시간표). 예전의 '출발역 선택·도착역 선택' 모드 버튼 대신
function openMenu(event) {
  const target = event.target.closest('[data-station]');
  if (!target || justDragged.value) { menu.value = null; return; }
  const box = target.getBoundingClientRect(), frame = svg.value.parentElement.getBoundingClientRect();
  const above = box.bottom - frame.top + 190 > frame.height;   // 아래 공간이 모자라면 역 위에 띄운다
  menu.value = { id: target.dataset.station, above,
    x: Math.min(Math.max(box.left + box.width / 2 - frame.left, 100), frame.width - 100),
    y: above ? box.top - frame.top - 8 : box.bottom - frame.top + 8 };
  nextTick(() => menuRef.value?.querySelector('button')?.focus({ preventScroll: true }));
}
function chooseMenu(action) {
  const id = menu.value?.id;
  menu.value = null;
  if (!id) return;
  if (action === 'timetable') emit('show-timetable', id); else emit('select-station', { id, role: action });
}
const menuStation = computed(() => props.network?.stations.find((station) => station.id === menu.value?.id));
watch([zoom, center], () => { menu.value = null; });
// 처음 화면: 19개 노선 전체 대신 서울 도심(2호선 순환선)에 맞춰 확대
watch(() => props.network, (network) => { if (network) showHome(); }, { immediate: true });
// 새 경로가 보이면 그 경로에 맞춰 확대. 15초 갱신으로 같은 경로가 다시 오면 그대로 둔다(사용자가 옮긴 지도 유지)
const routeKey = computed(() => (props.trip?.legs || []).map((leg) => `${leg.line_id}:${leg.stations.join('>')}`).join('|'));
watch(routeKey, (key) => {
  if (!key || !props.network) return;
  focusLine.value = null;
  fitStations([...routeStations.value]);
});
</script>

<template>
  <section class="map-card" id="map-section" aria-labelledby="map-title">
    <div class="map-header"><div><div class="map-kicker">수도권 · {{ network?.lines.length || 19 }}개 노선</div><h2 id="map-title">노선도</h2></div>
      <div id="line-filters" class="map-header-right" role="group" aria-label="노선별 확대 보기"><button type="button" class="all-lines" :aria-pressed="!focusLine" @click="focus(null)">전체</button><button v-for="line in network?.lines || []" :key="line.id" type="button" :aria-pressed="focusLine === line.id" :aria-label="`${line.name} 전체 보기`" :title="`${line.name} · ${line.station_count}개 역`" :style="{ '--line-color': line.color, '--line-text': line.text_color || '#ffffff' }" @click="focus(line.id)">{{ lineLabel(line.id) }}</button></div>
    </div>
    <div class="map-toolbar"><span class="map-hint">역 선택 → 출발·도착 지정 또는 시간표 확인</span><button class="text-button" id="reset-selection" type="button" @click="$emit('reset-selection')">선택 초기화 ↺</button></div>
    <div class="map-viewport" id="map-viewport"><svg ref="svg" id="subway-map" :class="{ 'has-route': trip, 'line-focus': focusLine, 'just-dragged': justDragged }" :viewBox="viewBox" role="img" aria-labelledby="svg-title svg-desc" @click="openMenu($event)" @keydown.enter="openMenu($event)" @keydown.space.prevent="openMenu($event)" @wheel.prevent="zoomBy($event.deltaY < 0 ? 1.08 : 1 / 1.08)" @pointerdown="pointerDown" @pointermove="pointerMove" @pointerup="pointerUp" @pointercancel="pointerUp">
      <title id="svg-title">수도권 지하철 19개 노선 전체 노선도</title><desc id="svg-desc">노선 번호를 누르면 해당 노선 전체를 확대합니다. 역을 누르면 출발지·도착지로 고르거나 그 역의 열차 시간표를 볼 수 있습니다.</desc>
      <g id="base-lines"><template v-for="line in network?.lines || []" :key="line.id"><polyline v-for="(path, index) in line.paths" :key="`${line.id}-${index}`" class="base-line" :class="{ 'is-muted': focusLine && focusLine !== line.id }" :data-line="line.id" :stroke="line.color" :points="pointString(path)"/><polyline v-for="(path, index) in expressLines.has(line.id) ? line.paths : []" :key="`express-${line.id}-${index}`" class="base-line express-center" :data-line="line.id" stroke="#fff" :points="pointString(path)"/></template></g>
      <g id="route-lines"><polyline v-for="(leg, index) in trip?.legs || []" :key="`casing-${index}`" class="route-casing" :points="routePoints(leg)"/><polyline v-for="(leg, index) in trip?.legs || []" :key="index" class="route-line" :stroke="network.lines.find((line) => line.id === leg.line_id)?.color" :points="routePoints(leg)"/></g>
      <g id="station-layer"><g v-for="station in network?.stations || []" :key="station.id" class="station" :class="{ 'is-transfer': station.lines.length > 1, 'is-capsule': shapeFor(station), 'is-selected': station.id === origin || station.id === destination, 'on-route': routeStations.has(station.id), 'line-muted': focusLine && !station.lines.includes(focusLine) }" :data-station="station.id" :transform="`translate(${station.x} ${station.y})`" role="button" tabindex="0" :aria-label="`${station.name}, ${station.lines.map(lineName).join('·')}${station.id === origin ? ', 출발역' : station.id === destination ? ', 도착역' : ''}`">
        <template v-if="shapeFor(station)"><component :is="shapeFor(station).closed ? 'polygon' : 'polyline'" class="station-hit station-hit-capsule" :points="shapeFor(station).points"/><component :is="shapeFor(station).closed ? 'polygon' : 'polyline'" class="capsule-outer" :points="shapeFor(station).points"/><component :is="shapeFor(station).closed ? 'polygon' : 'polyline'" class="capsule-inner" :points="shapeFor(station).points"/><circle v-for="(dot, index) in station.dots || []" :key="index" class="capsule-dot" :cx="dot[0] - station.x" :cy="dot[1] - station.y" r="5.8" :fill="network.lines.find((line) => line.id === dot[2])?.color || '#66776a'"/></template>
        <template v-else><circle class="station-hit" r="16"/><circle class="station-circle" :r="station.lines.length > 1 ? 8 : 5" :stroke="network.lines.find((line) => line.id === station.lines[0])?.color"/><circle v-if="station.lines.length > 1" class="inner-circle" r="4"/></template>
        <text :x="labelFor(station, shapeFor(station)).x" :y="labelFor(station, shapeFor(station)).y" :text-anchor="labelFor(station, shapeFor(station)).anchor" :transform="labelFor(station, shapeFor(station)).rotate" :style="labelFor(station, shapeFor(station)).size ? { fontSize: `${labelFor(station, shapeFor(station)).size}px` } : {}">{{ station.name.length > 7 ? station.name.slice(0, 5) : station.name }}</text>
        <g v-if="station.id === origin || station.id === destination" class="station-badge" transform="translate(-29 -65)"><rect width="58" height="30" rx="8"/><path d="M24 30l5 7 5-7" fill="#19313b"/><text x="29" y="21" text-anchor="middle">{{ station.id === origin ? '출발' : '도착' }}</text></g>
      </g></g>
      <g id="train-layer"><g v-for="(train, index) in trains" :key="`${train.line.id}-${train.train_no}-${index}`" class="observed-train" :class="{ stale: train.stale }" :transform="`translate(${train.x} ${train.y})`"><title>{{ train.line.name }} {{ train.train_no }} · {{ train.station_name }} · 관측 {{ train.observed_at }} / 수집 {{ train.collected_at }}</title><rect width="13" height="10" rx="3" :fill="train.line.color" :stroke="train.express ? '#d32e32' : 'white'" :stroke-width="train.express ? 2.5 : 1.5"/></g></g>
    </svg><div v-if="menu" ref="menuRef" class="station-menu" :class="{ above: menu.above }" :style="{ left: `${menu.x}px`, top: `${menu.y}px` }" role="menu" :aria-label="`${menuStation?.name || ''} 역 메뉴`" @keydown.esc="menu = null"><div class="station-menu-head"><b>{{ menuStation?.name }}</b><span><i v-for="line in menuStation?.lines || []" :key="line" class="line-dot" :style="{ background: network.lines.find((row) => row.id === line)?.color, color: network.lines.find((row) => row.id === line)?.text_color || '#fff' }">{{ /^\d+$/.test(line) ? line : network.lines.find((row) => row.id === line)?.name }}</i></span></div><button type="button" role="menuitem" @click="chooseMenu('origin')"><span class="menu-mark origin">출</span>출발지로 선택</button><button type="button" role="menuitem" @click="chooseMenu('destination')"><span class="menu-mark destination">도</span>도착지로 선택</button><button type="button" role="menuitem" @click="chooseMenu('timetable')"><span class="menu-mark">◷</span>열차 시간표 보기</button></div><div class="zoom-controls"><button type="button" aria-label="노선도 확대" @click="zoomBy(1.2)">+</button><span id="zoom-label">{{ Math.round(zoom * 100) }}%</span><button type="button" aria-label="노선도 축소" @click="zoomBy(1 / 1.2)">−</button><button type="button" aria-label="노선도 전체 보기" @click="focus(null)">⛶</button></div><div id="station-popup" class="station-popup" hidden></div></div>
    <div class="map-footer"><span><i class="map-train-dot"></i><span id="network-summary">{{ network ? `${network.lines.length}개 노선 · ${network.stations.length}개 역 · 지선 포함${network.map.credit ? ` · ${network.map.credit}` : ''}` : '노선도를 불러오는 중' }}</span></span><span id="observed-summary">{{ observations.length ? `실제 관측 위치 ${trains.length}건` : '지도 열차는 최근 저장 위치' }}</span></div>
  </section>
</template>
