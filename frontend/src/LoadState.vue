<script setup>
defineProps({ error: String, loading: Boolean })
defineEmits(['retry'])
</script>
<template>
  <p v-if="error" class="notice" role="alert">
    {{ error }} <button @click="$emit('retry')">重试</button>
  </p>
  <p v-else-if="loading" class="notice" role="status">正在读取快照…</p>
  <slot v-else />
</template>
