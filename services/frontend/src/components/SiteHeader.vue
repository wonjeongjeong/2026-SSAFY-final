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
<header class="site-header"><a class="brand" href="/" aria-label="여유 홈"><span class="brand-icon">↗</span><strong>여유<span>YEOYU</span></strong></a><nav aria-label="주 메뉴"><a class="nav-active" href="#planner">출발 시각 찾기</a></nav><div class="header-right"><span class="demo-pill"><i></i>실제 시간표 × 실시간 ETA</span><time>{{ clock }}</time></div></header>
</template>
