<script setup>
defineEmits(['open-about']);
</script>

<template>
<footer class="site-footer"><span><strong>여유</strong> 조금 더 나다운 출근길.</span><p>실제 시간표 · 실시간 ETA 보정 · 환승 여유와 혼잡 대기 가정</p><button id="about-button" type="button" @click="$emit('open-about')">계산 기준 보기 ↗</button></footer>
</template>
