<script setup>
// 화면 아이콘: 한 가지 선 굵기(1.8)·24 격자로 직접 그린 SVG. 글자 기호(◷ ↻ ✕ 등) 대신 쓴다
// 장식용이라 화면 읽기에서는 숨긴다 (버튼 이름은 버튼의 글자나 aria-label이 맡는다)
defineProps({ name: { type: String, required: true }, size: { type: [Number, String], default: 18 } });

const paths = {
  clock: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z', 'M12 7.5V12l3 2'],
  refresh: ['M20 11a8 8 0 0 0-14.2-4.6L4 8.5', 'M4 4v4.5h4.5', 'M4 13a8 8 0 0 0 14.2 4.6L20 15.5', 'M20 20v-4.5h-4.5'],
  close: ['M6 6l12 12', 'M18 6 6 18'],
  'chevron-left': ['M14.5 6 8.5 12l6 6'],
  'chevron-right': ['M9.5 6l6 6-6 6'],
  'chevron-down': ['M6 9.5l6 6 6-6'],
  arrow: ['M4.5 12h15', 'M13.5 6l6 6-6 6'],
  swap: ['M8 4v16', 'M4.5 7.5 8 4l3.5 3.5', 'M16 20V4', 'M12.5 16.5 16 20l3.5-3.5'],
  star: ['M12 3.8l2.5 5.1 5.6.8-4 4 1 5.5-5.1-2.7-5 2.7 1-5.5-4.1-4 5.6-.8L12 3.8Z'],
  plus: ['M12 5v14', 'M5 12h14'],
  minus: ['M5 12h14'],
  expand: ['M4 9V4h5', 'M20 9V4h-5', 'M4 15v5h5', 'M20 15v5h-5'],
  reset: ['M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 9', 'M4.5 4.5V9H9'],
  warning: ['M12 3.5 21.5 20h-19L12 3.5Z', 'M12 10v4.5', 'M12 17.2v.3'],
  info: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z', 'M12 11v5.5', 'M12 7.8v.3'],
  external: ['M14 4.5h5.5V10', 'M19.5 4.5 11 13', 'M18 14v4.5a1 1 0 0 1-1 1H5.5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1H10'],
  turn: ['M7 4v7.5a3 3 0 0 0 3 3h9', 'M15 10.5l4 4-4 4'],
  chat: ['M5 5h14a1 1 0 0 1 1 1v9.5a1 1 0 0 1-1 1h-8.5L6 20v-3.5H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z', 'M8 9.5h8', 'M8 12.5h5'],
  send: ['M4.5 11.5 19.5 4.5l-5 15-3-6.5-7-1.5Z', 'M11.5 13l8-8.5'],
  route: ['M6 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z', 'M18 8a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z', 'M8 18h7.5a3.5 3.5 0 0 0 0-7h-7a3.5 3.5 0 0 1 0-7H16'],
};
</script>

<template>
  <svg class="app-icon" :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path v-for="d in paths[name] || []" :key="d" :d="d" /></svg>
</template>
