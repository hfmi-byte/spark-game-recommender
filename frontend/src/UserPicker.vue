<script setup>
import { ref, watch, onBeforeUnmount } from 'vue'
import { api } from './ui'
const props = defineProps({ modelValue: String })
const emit = defineEmits(['update:modelValue'])
const query = ref(props.modelValue),
  results = ref([]),
  open = ref(false),
  error = ref(''),
  searching = ref(false)
let request = 0
watch(
  () => props.modelValue,
  (id) => (query.value = id),
)
watch([query, open], ([q, shown], _, cleanup) => {
  if (!shown) return
  const ctl = new AbortController()
  results.value = []
  searching.value = true
  error.value = ''
  const timer = setTimeout(async () => {
    try {
      const ids = await api('users', { q: q === props.modelValue ? '' : q, limit: 12 }, ctl.signal)
      if (!ctl.signal.aborted) results.value = ids
    } catch (e) {
      if (!ctl.signal.aborted) error.value = e.message
    } finally {
      if (!ctl.signal.aborted) searching.value = false
    }
  }, 120)
  cleanup(() => {
    clearTimeout(timer)
    ctl.abort()
  })
})
function pick(id) {
  request++
  query.value = id
  emit('update:modelValue', id)
  open.value = false
  error.value = ''
}
async function randomUser() {
  const seq = ++request
  try {
    const [id] = await api('users', { sample: true })
    if (seq === request && id) pick(id)
  } catch (e) {
    if (seq === request) error.value = e.message
  }
}
onBeforeUnmount(() => request++)
</script>
<template>
  <div
    class="picker"
    @focusout="
      (e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) {
          open = false
          query = modelValue
        }
      }
    "
    @keydown.esc="open = false"
  >
    <label
      >玩家档案<input
        aria-label="搜索玩家 ID"
        placeholder="搜索玩家 ID"
        maxlength="100"
        v-model="query"
        @focus="open = true"
        @input="open = true"
        @keydown.enter.prevent="
          results.length && pick(results.includes(query) ? query : results[0])
        "
    /></label>
    <button class="secondary" @click="randomUser">随机玩家</button>
    <div v-if="open" class="picker-results">
      <span v-if="searching">搜索中…</span><span v-else-if="!results.length">没有匹配的玩家</span
      ><button v-for="id in results" :key="id" @click="pick(id)">{{ id }}</button>
    </div>
    <span v-if="error" role="alert">{{ error }}</span>
  </div>
</template>
