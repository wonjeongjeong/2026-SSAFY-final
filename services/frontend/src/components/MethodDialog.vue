<script setup>
import AppIcon from './AppIcon.vue';
import { ref } from 'vue';

const dialog = ref(null);
function open() { dialog.value?.showModal(); }
function close() { dialog.value?.close(); }
defineExpose({ open, close });
</script>

<template>
  <dialog ref="dialog" id="about-dialog">
    <button type="button" class="dialog-close" aria-label="계산 기준 닫기" @click="close"><AppIcon name="close" :size="22" /></button>
        <h2>경로 계산과 데이터</h2>
    <p>공식 평일 시간표로 경로를 찾고, 수집한 실제 열차 위치로 지연을 더해 다시 계산합니다.</p>
    <dl>
      <dt>네 가지 결과</dt>
      <dd><b>가장 늦게 출발</b>은 도착 시각에 맞추면서 가장 늦게 나서는 경로, <b>가장 빨리 도착</b>은 지금 출발해 가장 먼저 닿는 경로, <b>추천</b>은 도착 시각보다 5분 여유를 둔 경로, <b>환승 적게</b>는 갈아타는 횟수가 가장 적은 경로입니다.</dd>
      <dt>경로 탐색</dt>
      <dd>시간표의 모든 열차를 정류장 순서대로 따라가며 최대 환승 횟수(기본 3회, 최대 4회) 안에서 가장 빠른 경로를 찾습니다. 같은 열차가 번호만 바꿔 이어 달리는 곳(응암, 성수)은 갈아타지 않고 그대로 가는 것으로 봅니다.</dd>
      <dt>실시간 지연</dt>
      <dd>열차가 역에 도착할 때마다 시간표보다 얼마나 늦었는지 기록하고, 그 지연을 같은 열차의 다음 역들에 이어 적용합니다. 마지막으로 확인한 지연은 15분까지 씁니다. 확인된 값이 없는 열차는 최근 30일 같은 역·시간대의 평균 지연을 씁니다.</dd>
      <dt>환승</dt>
      <dd>공식 환승 이동시간에 설정한 추가 여유를 더하고, 모든 탑승에 30초 승차 여유를 둡니다. 공식 자료가 없는 같은 호선 갈아타기(완행↔급행)는 3분으로 가정합니다.</dd>
      <dt>혼잡 대기</dt>
      <dd>탑승할 때마다 열차를 0·1·2대 보내는 가정을 고를 수 있습니다. 실시간 승강장 혼잡도는 아직 연결되지 않았습니다.</dd>
      <dt>갱신</dt>
      <dd>결과를 보고 있는 동안 15초마다 다시 계산합니다. 실시간 정보를 받지 못하면 시간표 기준으로 계산하고 그렇다고 표시합니다. 평일 시간표만 있어 주말·공휴일 경로는 나오지 않습니다.</dd>
    </dl>
    <button type="button" class="search-button" @click="close">확인</button>
  </dialog>
</template>
