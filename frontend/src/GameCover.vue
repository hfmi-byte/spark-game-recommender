<script setup>
import { computed, ref, watch } from 'vue'
const props = defineProps({ game: Object, mode: String })
const failed = ref(false)
const loaded = ref(false)
const url = computed(() =>
  props.mode === 'steam' &&
  /^[1-9][0-9]{0,9}$/.test(props.game.id) &&
  Number(props.game.id) <= 4294967295
    ? 'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/' +
      props.game.id +
      '/header.jpg'
    : '',
)
watch(url, () => {
  failed.value = false
  loaded.value = false
})
</script>
<template>
  <div class="cover" :aria-label="game.title || game.id">
    <i aria-hidden="true"></i><span>{{ game.id }}</span>
    <img
      v-if="url && !failed"
      :src="url"
      alt=""
      :title="'当前 Steam CDN 封面 · AppID ' + game.id"
      loading="lazy"
      referrerpolicy="no-referrer"
      :class="{ loaded }"
      @load="loaded = true"
      @error="failed = true"
    />
  </div>
</template>
