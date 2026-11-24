<script setup>
import { computed, onMounted, ref } from 'vue'
import Chart from './Chart.vue'

const tabs = ['数据总览', '游戏推荐', '用户画像', '游戏分析', '算法实验']
const methods = {
  popularity: '热门推荐', itemcf: 'ItemCF', als_binary: 'ALS 二值',
  als_weighted: 'ALS 时长', content: '内容推荐', hybrid: '混合推荐',
}
const tab = ref(tabs[0])
const status = ref('')
const failure = ref('')
const profileFailure = ref('')
const recommendationFailure = ref('')
const stats = ref({})
const experiments = ref([])
const hot = ref([])
const users = ref([])
const user = ref('')
const method = ref('hybrid')
const limit = ref(10)
const relevance = ref(0.6)
const recommendations = ref(null)
const diverse = ref(null)
const profile = ref(null)
const busy = ref(false)
const metric = ref('recall')
const split = ref('test')
const analysis = ref('genres')
const term = ref('')
const matches = ref([])
const similar = ref([])
const selected = ref(null)
const neighborMethod = ref('itemcf')
const gameFailure = ref('')
let gameRequest = 0
let profileRequest = 0
const labels = { recall: 'Recall', ndcg: 'NDCG', coverage: 'Coverage', ild: 'ILD' }
const analyses = {
  genres: '类型分布', tags: '标签分布', genre_pairs: '类型共现',
  players_per_game: '长尾分布（玩家数的 log₂ 分组）',
  games_per_user: '每用户游玩游戏数量', minutes_per_user: '每用户累计时长',
}
const experimentRows = computed(() => experiments.value.filter(row => row.split === split.value))
const analysisRows = computed(() => stats.value[analysis.value] || [])
const quality = computed(() => stats.value.quality || {})
const format = value => value == null ? '—' : Number(value).toLocaleString('zh-CN')
const ratio = value => value == null ? '—' : (value * 100).toFixed(1) + '%'
const methodName = key => methods[key] ?? key.replace('mmr_', 'MMR λ=')

async function api(path, parameters = {}) {
  const response = await fetch('/api/' + path + '?' + new URLSearchParams(parameters))
  const payload = await response.json()
  if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : '请求参数无效或服务暂不可用')
  return payload
}

onMounted(async () => {
  try {
    const health = await api('health')
    if (health.status !== 'ready') throw new Error('离线数据尚未发布，请先运行 Spark 实验。')
    status.value = health.mode
    const [summary, release, popular, ids] = await Promise.all([
      api('statistics'), api('experiments'), api('popular'), api('users'),
    ])
    stats.value = summary
    experiments.value = release.metrics
    hot.value = popular
    users.value = ids
    user.value = ids[0] || ''
  } catch (error) { failure.value = error.message }
})

async function recommend() {
  const params = { user_id: user.value.trim(), algorithm: method.value, n: limit.value, relevance: relevance.value }
  busy.value = true
  recommendationFailure.value = ''
  recommendations.value = diverse.value = null
  try {
    ;[recommendations.value, diverse.value] = await Promise.all([
      api('recommendations', params), api('recommendations', { ...params, diversify: true }),
    ])
  } catch (error) { recommendationFailure.value = error.message }
  finally { busy.value = false }
}

async function loadProfile() {
  const request = ++profileRequest
  profileFailure.value = ''
  profile.value = null
  try {
    const result = await api('users/' + encodeURIComponent(user.value.trim()))
    if (request === profileRequest) profile.value = result
  } catch (error) { if (request === profileRequest) profileFailure.value = error.message }
}

async function search() {
  const request = ++gameRequest
  gameFailure.value = ''
  matches.value = []
  try {
    const result = await api('games', { q: term.value })
    if (request === gameRequest) matches.value = result
  } catch (error) { if (request === gameRequest) gameFailure.value = error.message }
}

async function showGame(id) {
  const request = ++gameRequest
  gameFailure.value = ''
  selected.value = null
  similar.value = []
  try {
    const results = await Promise.all([
      api('games/' + encodeURIComponent(id)),
      api('games/' + encodeURIComponent(id) + '/similar', { method: neighborMethod.value }),
    ])
    if (request === gameRequest) [selected.value, similar.value] = results
  } catch (error) { if (request === gameRequest) gameFailure.value = error.message }
}
</script>

<template>
  <header>
    <div class="shell heading">
      <div><h1>Steam 游戏推荐与行为分析</h1><p>Apache Spark · Steam 游戏目录与用户行为</p></div>
      <strong v-if="status" class="mode">{{ status === 'synthetic' ? '合成数据演示' : 'Steam 数据发布' }}</strong>
    </div>
  </header>
  <nav class="shell" aria-label="主导航">
    <button v-for="name in tabs" :key="name" :class="{active: tab === name}" :aria-pressed="tab === name" @click="tab = name">{{ name }}</button>
  </nav>
  <main class="shell">
    <p v-if="failure" role="alert" class="error">{{ failure }}</p>
    <datalist id="user-ids"><option v-for="id in users" :key="id" :value="id" /></datalist>
    <section v-if="tab === tabs[0]">
      <h2>数据总览</h2>
      <div class="cards">
        <article v-for="[label, key] in [['拥有记录用户', 'users'], ['拥有记录游戏', 'games'], ['拥有记录', 'owned_count'], ['正向交互', 'positive_count']]" :key="key">
          <span>{{ label }}</span><strong>{{ format(quality[key]) }}</strong>
        </article>
      </div>
      <article>
        <h3>清洗与覆盖</h3>
        <dl><dt>元数据关联率</dt><dd>{{ ratio(quality.metadata_rate) }}</dd>
          <dt>标签覆盖率</dt><dd>{{ ratio(quality.tag_rate) }}</dd>
          <dt>重复记录</dt><dd>{{ format(quality.duplicates) }}</dd>
          <dt>解析失败</dt><dd>{{ format(quality.parse_errors) }}</dd>
          <dt>无效游玩时长</dt><dd>{{ format(quality.invalid_playtime_rows) }}</dd></dl>
      </article>
    </section>
    <section v-if="tab === tabs[1]">
      <h2>游戏推荐</h2>
      <form @submit.prevent="recommend">
        <label>用户 ID<input v-model="user" list="user-ids" required></label>
        <label>推荐算法<select v-model="method"><option v-for="[key, name] in Object.entries(methods)" :key="key" :value="key">{{ name }}</option></select></label>
        <label>Top-N<input v-model.number="limit" type="number" min="1" max="100" required></label>
        <label>MMR 相关性权重 {{ relevance }}<input v-model.number="relevance" type="range" min="0" max="1" step="0.05"></label>
        <button :disabled="busy">{{ busy ? '读取中' : '比较推荐' }}</button>
      </form>
      <p v-if="recommendationFailure" role="alert" class="error">{{ recommendationFailure }}</p>
      <p v-if="recommendations?.fallback" role="status">{{ recommendations.fallback === 'unknown_user' ? '未知用户，已展示全局热门游戏。' : '该算法暂无候选，已切换到热门推荐。' }}</p>
      <div v-if="recommendations" class="columns">
        <article v-for="[title, result] in [['原始排序', recommendations], ['MMR 重排序', diverse]]" :key="title">
          <h3>{{ title }}</h3><p v-if="!result?.items.length">暂无候选</p>
          <ol><li v-for="game in result?.items" :key="game.id">{{ game.title || '游戏 ' + game.id }} <small>{{ game.tags.join(' · ') }}</small></li></ol>
        </article>
      </div>
    </section>
    <section v-if="tab === tabs[2]">
      <h2>用户画像</h2>
      <form @submit.prevent="loadProfile"><label>用户 ID<input v-model="user" list="user-ids" required></label><button>查看画像</button></form>
      <p v-if="profileFailure" role="alert" class="error">{{ profileFailure }}</p>
      <article v-if="profile">
        <h3>{{ profile.user_id }}</h3>
        <dl><dt>拥有游戏</dt><dd>{{ format(profile.owned) }}</dd><dt>玩过游戏</dt><dd>{{ format(profile.played) }}</dd><dt>总游玩时间（分钟）</dt><dd>{{ format(profile.minutes) }}</dd></dl>
        <Chart v-if="profile.genres?.length" :labels="profile.genres.map(row => row.genre)" :values="profile.genres.map(row => row.minutes)" label="偏好类型游玩时长（分钟）" />
        <p v-else>没有可用于绘制类型偏好的元数据。</p>
      </article>
    </section>
    <section v-if="tab === tabs[3]">
      <h2>游戏分析</h2>
      <div class="columns">
        <article>
          <label>统计维度<select v-model="analysis"><option v-for="[key, label] in Object.entries(analyses)" :key="key" :value="key">{{ label }}</option></select></label>
          <Chart v-if="analysisRows.length" :labels="analysisRows.map(row => String(row.genre ?? row.tag ?? row.bucket ?? (row.left + ' × ' + row.right)))" :values="analysisRows.map(row => row.count)" :label="analyses[analysis]" />
          <p>高活跃用户（至少 100 款） {{ format(stats.activity?.[0]?.high_activity_users) }}</p>
          <p>至多 5 位玩家的游戏 {{ format(stats.long_tail?.[0]?.games_with_at_most_5_players) }}</p>
        </article>
        <article><h3>热门游戏</h3><ol><li v-for="game in hot" :key="game.id"><button class="link" @click="showGame(game.id)">{{ game.title || game.id }}</button> <small>{{ game.score }} 位训练玩家</small></li></ol></article>
      </div>
      <form @submit.prevent="search"><label>标题或游戏 ID<input v-model="term"></label><button>搜索</button></form>
      <p v-if="gameFailure" role="alert" class="error">{{ gameFailure }}</p>
      <ul v-if="matches.length" class="matches"><li v-for="game in matches" :key="game.id"><button class="link" @click="showGame(game.id)">{{ game.title || game.id }}</button></li></ul>
      <article v-if="selected"><h3>{{ selected.title || selected.id }}</h3><p>{{ selected.tags.join(' · ') }}</p>
        <label>相似度来源<select v-model="neighborMethod" @change="showGame(selected.id)"><option value="itemcf">ItemCF</option><option value="content">内容</option></select></label>
        <ol><li v-for="game in similar" :key="game.id"><button class="link" @click="showGame(game.id)">{{ game.title || game.id }}</button></li></ol>
        <p v-if="!similar.length">暂无相似游戏</p>
      </article>
    </section>
    <section v-if="tab === tabs[4]">
      <h2>算法实验</h2>
      <div class="controls">
        <label>数据划分<select v-model="split"><option value="test">测试集</option><option value="validation">验证集</option></select></label>
        <label>评价指标<select v-model="metric"><option v-for="[key, label] in Object.entries(labels)" :key="key" :value="key">{{ label }}</option></select></label>
      </div>
      <article v-if="experimentRows.length">
        <Chart :labels="experimentRows.map(row => methodName(row.algorithm))" :values="experimentRows.map(row => row[metric])" :label="labels[metric]" />
        <table><thead><tr><th>算法</th><th>Recall</th><th>NDCG</th><th>Coverage</th><th>ILD</th></tr></thead>
          <tbody><tr v-for="row in experimentRows" :key="row.algorithm"><th>{{ methodName(row.algorithm) }}</th><td>{{ ratio(row.recall) }}</td><td>{{ ratio(row.ndcg) }}</td><td>{{ ratio(row.coverage) }}</td><td>{{ ratio(row.ild) }}</td></tr></tbody>
        </table>
      </article>
    </section>
  </main>
</template>
