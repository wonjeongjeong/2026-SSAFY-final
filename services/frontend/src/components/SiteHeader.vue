<script setup>
import { onMounted, onUnmounted, ref } from 'vue';

const clock = ref('--:--:--');
let timer;

function updateClock() {
  clock.value = new Intl.DateTimeFormat('ko-KR', {
    timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).format(new Date());
}

onMounted(() => {
  updateClock();
  timer = window.setInterval(updateClock, 1000);
});

onUnmounted(() => window.clearInterval(timer));
</script>

<template>
<header class="site-header">
  <a class="brand" href="/" aria-label="여유 홈">
    <img class="brand-symbol" src="/brand/icon.png" alt="" width="52" height="52">
    <img class="brand-wordmark" src="/brand/wordmark.png" alt="여유" width="108" height="54">
  </a>
  <nav aria-label="주 메뉴"><a class="nav-active" href="#planner">경로 검색</a><a href="#map-section">노선도</a></nav>
  <div class="header-right"><span class="service-label">수도권 지하철</span><time aria-label="현재 한국 시각">{{ clock }}</time></div>
</header>
</template>
