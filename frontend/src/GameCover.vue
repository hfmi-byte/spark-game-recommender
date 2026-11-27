<script setup>
import { computed, ref, watch } from 'vue'
const props = defineProps({ game: Object, mode: String })
const state = ref('loading')
const id = computed(() => String(props.game.id))
const url = computed(() =>
  props.mode === 'steam' && /^[1-9]\d{0,9}$/.test(id.value) && +id.value <= 4294967295
    ? 'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/' +
      id.value +
      '/header.jpg'
    : '',
)
watch(url, () => (state.value = 'loading'))
const tone = computed(
  () => Array.from(id.value).reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 0) % 6,
)
</script>
<template>
  <div class="cover" :class="'tone-' + tone">
    <div class="cover-print" aria-hidden="true">
      <i></i><b>{{ id.slice(-4) }}</b
      ><small>{{ mode === 'synthetic' ? '合成样本' : '封面暂缺' }} / {{ id }}</small>
    </div>
    <img
      v-if="url && state !== 'error'"
      :src="url"
      alt=""
      loading="lazy"
      referrerpolicy="no-referrer"
      :class="{ loaded: state === 'loaded' }"
      @load="state = 'loaded'"
      @error="state = 'error'"
    />
  </div>
</template>
