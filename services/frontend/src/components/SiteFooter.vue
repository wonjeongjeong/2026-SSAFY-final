<script setup>
defineEmits(['open-about']);
</script>

<template>
<footer class="site-footer"><a class="footer-brand" href="/" aria-label="여유 홈"><img src="/brand/wordmark.png" alt="여유" width="76" height="38"></a><p>시간표와 운행 상황에 따라 실제 도착 시각은 달라질 수 있습니다.</p><button id="about-button" type="button" @click="$emit('open-about')">데이터 및 계산 기준 <span aria-hidden="true">↗</span></button></footer>
</template>
