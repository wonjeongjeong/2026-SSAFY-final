<script setup>
defineProps({ message: { type: String, default: '' } });
</script>

<template><div class="toast" role="status" :hidden="!message">{{ message }}</div></template>
