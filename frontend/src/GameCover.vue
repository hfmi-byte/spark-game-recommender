<script>
import { shallowReactive } from 'vue'

const sources = [
  'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps',
  'https://shared.akamai.steamstatic.com/store_item_assets/steam/apps',
  'https://cdn.cloudflare.steamstatic.com/steam/apps',
]
// Share the next candidate across covers and visits in this page session.
const nextSourceByGame = shallowReactive(new Map())
</script>

<script setup>
import { computed, ref, watch } from 'vue'
const props = defineProps({ game: Object, mode: String })
const loaded = ref(false)
const id = computed(() => String(props.game.id))
const sourceIndex = computed(() => nextSourceByGame.get(id.value) ?? 0)
const url = computed(() => {
  if (props.mode !== 'steam' || !/^[1-9]\d{0,9}$/.test(id.value) || +id.value > 4294967295)
    return ''
  const base = sources[sourceIndex.value]
  return base ? `${base}/${id.value}/header.jpg` : ''
})
watch(url, () => (loaded.value = false))

function coverLoaded(event) {
  if (event.currentTarget.getAttribute('src') === url.value) loaded.value = true
}

function tryNextSource(event) {
  // A late error from another instance of this cover must not skip the next CDN.
  if (event.currentTarget.getAttribute('src') === url.value)
    nextSourceByGame.set(id.value, sourceIndex.value + 1)
}

const tone = computed(
  () => Array.from(id.value).reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 0) % 6,
)
</script>
<template>
  <div class="cover" :class="'tone-' + tone">
    <div v-if="!url" class="cover-print" aria-hidden="true">
      <i></i><b>{{ id.slice(-4) }}</b
      ><small>{{ mode === 'synthetic' ? '合成样本' : '封面暂缺' }} / {{ id }}</small>
    </div>
    <img
      v-else
      :key="url"
      :src="url"
      alt=""
      loading="lazy"
      referrerpolicy="no-referrer"
      :class="{ loaded }"
      @load="coverLoaded"
      @error="tryNextSource"
    />
  </div>
</template>
