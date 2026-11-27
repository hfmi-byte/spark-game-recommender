<script setup>
import { computed, ref, watch } from 'vue'
import { api, resource } from './ui'
import GameShelf from './GameShelf.vue'
import LoadState from './LoadState.vue'
const props = defineProps({ route: String, mode: String })
const term = computed(() => new URLSearchParams(props.route.split('?')[1] || '').get('q') || '')
const input = ref(term.value)
watch(term, (q) => (input.value = q))
function search() {
  location.hash =
    '/discover' + (input.value.trim() ? '?' + new URLSearchParams({ q: input.value.trim() }) : '')
}
const { data, error, loading, retry } = resource(
  () => term.value,
  (q, s) => (q ? api('games', { q, limit: 48 }, s) : api('popular', { n: 24 }, s)),
)
</script>
<template>
  <div class="pagehead">
    <div>
      <h1>游戏目录</h1>
      <p>探索历史游戏与相关作品</p>
    </div>
    <form class="inline" @submit.prevent="search">
      <input
        aria-label="标题或 AppID"
        placeholder="搜索标题或 AppID"
        v-model="input"
        maxlength="100"
      /><button>搜索</button>
    </form>
  </div>
  <LoadState :error="error" :loading="loading" @retry="retry"
    ><div v-if="data">
      <div class="sect">
        <h2>{{ term ? '搜索结果' : '从热门游戏开始' }}</h2>
        <span>显示 {{ data.length }} 款</span>
      </div>
      <GameShelf :games="data" :mode="mode" /></div
  ></LoadState>
</template>
