<script setup>
import { computed, onMounted, onBeforeUnmount, ref, watch, nextTick } from 'vue'
import Overview from './Overview.vue'
import Replay from './Replay.vue'
import Profile from './Profile.vue'
import Discover from './Discover.vue'
import GameDetail from './GameDetail.vue'
import Strategy from './Strategy.vue'
import ExperimentView from './ExperimentView.vue'
import Performance from './Performance.vue'
import LoadState from './LoadState.vue'
import { api, resource } from './ui'

const areas = [
  [
    '游戏探索',
    [
      ['overview', '数据总览'],
      ['replay', '个性化推荐'],
      ['profile', '玩家画像'],
      ['discover', '游戏目录'],
    ],
  ],
  [
    '研究工作台',
    [
      ['strategy', '推荐策略对比'],
      ['experiments', '算法实验'],
      ['performance', '分布式性能'],
    ],
  ],
]
const hash = ref(location.hash),
  user = ref(''),
  main = ref()
const back = ref(history.state?.returnTo || '#/discover')
function route(event) {
  const previous = new URL(event.oldURL).hash || '#/overview'
  if (location.hash.startsWith('#/game/')) {
    back.value = history.state?.returnTo || (previous.startsWith('#/game/') ? back.value : previous)
    history.replaceState({ returnTo: previous }, '')
  } else if (history.state?.returnTo) {
    back.value = history.state.returnTo
  }
  hash.value = location.hash
  nextTick(() => {
    window.scrollTo(0, 0)
    main.value?.focus({ preventScroll: true })
  })
}
onMounted(() => window.addEventListener('hashchange', route))
onBeforeUnmount(() => window.removeEventListener('hashchange', route))
const parts = computed(() => hash.value.replace(/^#\/?/, '').split('?')[0].split('/'))
const page = computed(() => parts.value[0] || 'overview')
const active = computed(() => (page.value === 'game' ? 'discover' : page.value))
const area = computed(
  () => areas.find(([, links]) => links.some(([key]) => key === active.value))?.[0],
)
const detail = computed(() => {
  try {
    return decodeURIComponent(parts.value[1] || '')
  } catch {
    return ''
  }
})
const { data, error, loading, retry } = resource(
  () => true,
  async (_, s) => {
    const health = await api('health', {}, s)
    if (health.status !== 'ready') throw Error('离线快照尚未发布')
    const [release, users] = await Promise.all([
      api('experiments', {}, s),
      api('users', { limit: 1 }, s),
    ])
    return { mode: health.mode, release, first: users[0] || '' }
  },
)
watch(data, (x) => {
  if (x && !user.value) user.value = x.first
})
</script>
<template>
  <a class="skip" href="#content" @click.prevent="main.focus()">跳到内容</a>
  <div class="app-shell">
    <aside class="rail">
      <a class="brand" href="#/overview"
        ><i aria-hidden="true"><b></b><b></b><b></b></i>游谱</a
      >
      <nav aria-label="主导航">
        <section v-for="[group, links] in areas" :key="group">
          <h2>{{ group }}</h2>
          <a
            v-for="[key, label] in links"
            :key="key"
            :href="'#/' + key"
            :aria-current="key === active ? 'page' : undefined"
            >{{ label }}</a
          >
        </section>
      </nav>
      <div class="rail-foot">Steam 用户行为研究</div>
    </aside>
    <main id="content" ref="main" tabindex="-1">
      <div class="mast">
        <span>游谱 <b>/</b> {{ area || '导航' }}</span
        ><span v-if="data" class="mode">{{
          data.mode === 'steam' ? 'Steam 历史快照' : '合成数据演示'
        }}</span>
      </div>
      <LoadState :error="error" :loading="loading" @retry="retry"
        ><template v-if="data">
          <Overview v-if="page === 'overview'" :mode="data.mode" />
          <Replay
            v-else-if="page === 'replay'"
            v-model:user="user"
            :mode="data.mode"
            :release="data.release"
          />
          <Profile v-else-if="page === 'profile'" v-model:user="user" :mode="data.mode" />
          <Discover v-else-if="page === 'discover'" :route="hash" :mode="data.mode" />
          <GameDetail v-else-if="page === 'game'" :id="detail" :back="back" :mode="data.mode" />
          <Strategy
            v-else-if="page === 'strategy'"
            v-model:user="user"
            :release="data.release"
            :mode="data.mode"
          />
          <ExperimentView v-else-if="page === 'experiments'" :release="data.release" />
          <Performance v-else-if="page === 'performance'" />
          <p v-else class="notice">找不到此页面。<a href="#/overview">返回总览</a></p>
        </template></LoadState
      >
    </main>
  </div>
</template>
