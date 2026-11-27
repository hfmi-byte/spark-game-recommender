<script setup>
import { computed, onMounted, ref, nextTick } from 'vue'
import Chart from './Chart.vue'

import Overview from './Overview.vue'
import GameCover from './GameCover.vue'
import GameList from './GameList.vue'
import ExperimentView from './ExperimentView.vue'

const profileRecommendations = ref([])
const initialized = ref(false)
const searched = ref(false)
const profileBusy = ref(false)
const tabs = ['数据总览', '游戏推荐', '用户画像', '游戏分析', '算法实验']
const stage2 = ref(null)
const methods = computed(() => ({
  ...(stage2.value ? { mmr: '冻结 RRF + MMR' } : {}),
  popularity: '热门推荐',
  itemcf: 'ItemCF',
  als_binary: 'ALS 二值',
  als_weighted: 'ALS 时长',
  content: '内容推荐',
  hybrid: stage2.value ? '双路 RRF' : '混合推荐',
}))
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
const applied = ref(null)
const recommendations = ref(null)
const diverse = ref(null)
const profile = ref(null)
const busy = ref(false)
const analysis = ref('genres')
const term = ref('')
const matches = ref([])
const similar = ref([])
const selected = ref(null)
const neighborMethod = ref('itemcf')
const gameFailure = ref('')
let gameRequest = 0
let profileRequest = 0
const analyses = {
  genres: '类型分布',
  tags: '标签分布',
  genre_pairs: '类型共现',
  players_per_game: '长尾分布（玩家数的 log₂ 分组）',
  games_per_user_ranges: '每用户游玩游戏数量',
  minutes_per_user: '每用户累计时长',
}
const analysisRows = computed(() => stats.value[analysis.value] || [])
const format = (value) => (value == null ? '—' : Number(value).toLocaleString('zh-CN'))
const methodName = (key) => methods.value[key] ?? key.replace('mmr_', 'MMR λ=')

async function api(path, parameters = {}) {
  const response = await fetch('/api/' + path + '?' + new URLSearchParams(parameters))
  const payload = await response.json()
  if (!response.ok)
    throw new Error(
      typeof payload.detail === 'string' ? payload.detail : '请求参数无效或服务暂不可用',
    )
  return payload
}

onMounted(async () => {
  try {
    const health = await api('health')
    if (health.status !== 'ready') throw new Error('离线数据尚未发布，请先运行 Spark 实验。')
    status.value = health.mode
    const [summary, release, popular, ids] = await Promise.all([
      api('statistics'),
      api('experiments'),
      api('popular'),
      api('users'),
    ])
    stats.value = summary
    stage2.value = release.stage2
    method.value = release.stage2?.default ?? 'hybrid'
    experiments.value = release.metrics
    hot.value = popular
    users.value = ids
    user.value = ids[0] || ''
  } catch (error) {
    failure.value = error.message
  } finally {
    initialized.value = true
  }
})

function openTab(name) {
  tab.value = name
  if (!user.value) return
  if (name === tabs[1] && !recommendations.value && !busy.value) recommend()
  if (name === tabs[2] && !profile.value && !profileBusy.value) loadProfile()
}

async function recommend() {
  const params = {
    user_id: user.value.trim(),
    algorithm: method.value,
    n: limit.value,
    relevance: relevance.value,
  }
  busy.value = true
  recommendationFailure.value = ''
  recommendations.value = diverse.value = null
  try {
    const showRrf =
      params.algorithm === 'mmr' &&
      params.relevance === stage2.value.candidates.mmr.params.lambda &&
      params.n <= stage2.value.k
    applied.value = { ...params, showRrf }
    ;[recommendations.value, diverse.value] = await Promise.all([
      api('recommendations', params),
      api(
        'recommendations',
        showRrf ? { ...params, algorithm: 'hybrid' } : { ...params, diversify: true },
      ),
    ])
  } catch (error) {
    recommendationFailure.value = error.message
  } finally {
    busy.value = false
  }
}

const comparedLists = computed(() => {
  const stored = recommendations.value
  if (!stored) return []
  const alternate = diverse.value
  const title = stored.ranking === 'frozen_mmr' ? '冻结榜单 · Top 10' : '候选原始排序'
  if (applied.value.showRrf) {
    return [[title, stored, alternate?.items], ['重排前 · 双路 RRF', alternate]]
  }
  const adjusted = applied.value.algorithm === 'mmr' ? '从双路 RRF 调节重排' : 'MMR 重排序'
  return [[title, stored], [adjusted, alternate, stored.items]]
})

async function loadProfile() {
  const request = ++profileRequest
  profileFailure.value = ''
  profile.value = null
  try {
    profileBusy.value = true
    const [result, recs] = await Promise.all([
      api('users/' + encodeURIComponent(user.value.trim())),
      api('recommendations', { user_id: user.value.trim(), n: 5 }),
    ])
    if (request === profileRequest) profileRecommendations.value = recs.items
    if (request === profileRequest) profile.value = result
  } catch (error) {
    if (request === profileRequest) profileFailure.value = error.message
  } finally {
    if (request === profileRequest) profileBusy.value = false
  }
}

async function search() {
  const request = ++gameRequest
  gameFailure.value = ''
  matches.value = []
  searched.value = false
  try {
    const result = await api('games', { q: term.value })
    if (request === gameRequest) {
      matches.value = result
      searched.value = true
    }
  } catch (error) {
    if (request === gameRequest) gameFailure.value = error.message
  }
}

async function showGame(id) {
  tab.value = tabs[3]
  const request = ++gameRequest
  gameFailure.value = ''
  selected.value = null
  similar.value = []
  try {
    const results = await Promise.all([
      api('games/' + encodeURIComponent(id)),
      api('games/' + encodeURIComponent(id) + '/similar', { method: neighborMethod.value }),
    ])
    if (request === gameRequest) {
      ;[selected.value, similar.value] = results
      await nextTick()
      document.querySelector('#detail')?.scrollIntoView({ block: 'nearest' })
    }
  } catch (error) {
    if (request === gameRequest) gameFailure.value = error.message
  }
}
</script>

<template>
  <header>
    <div class="shell heading">
      <h1><span class="mark" aria-hidden="true">▥</span> 游谱</h1>
      <span class="product">Steam 游戏研究台</span>
      <span class="mode">{{
        status === 'synthetic'
          ? '合成数据演示'
          : status === 'steam'
            ? 'Steam 离线快照'
            : '读取发布状态'
      }}</span>
    </div>
  </header>
  <nav class="shell" aria-label="主导航">
    <button
      v-for="name in tabs"
      :key="name"
      :class="{ active: tab === name }"
      :aria-pressed="tab === name"
      @click="openTab(name)"
    >
      {{ name }}
    </button>
  </nav>
  <main class="shell">
    <p v-if="failure" role="alert" class="error">{{ failure }}</p>
    <datalist id="user-ids"><option v-for="id in users" :key="id" :value="id" /></datalist>
    <p v-if="!initialized" role="status">正在读取离线快照…</p>
    <template v-if="initialized && !failure">
      <Overview
        v-if="tab === tabs[0]"
        :stats="stats"
        :hot="hot"
        :mode="status"
        @select="showGame"
      />
      <section v-if="tab === tabs[1]">
        <h2>游戏推荐</h2>
        <p class="context">离线留出评价回放 · 候选可能包含该用户已拥有的游戏。</p>
        <form @submit.prevent="recommend">
          <label>用户 ID<input v-model="user" list="user-ids" required /></label>
          <label
            >推荐算法<select v-model="method">
              <option v-for="[key, name] in Object.entries(methods)" :key="key" :value="key">
                {{ name }}
              </option>
            </select></label
          >
          <label
            >Top-N<input v-model.number="limit" type="number" min="1" max="100" required
          /></label>
          <label
            >MMR 相关性权重 {{ relevance
            }}<input v-model.number="relevance" type="range" min="0" max="1" step="0.05"
          /></label>
          <button :disabled="busy">{{ busy ? '读取中' : '比较推荐' }}</button>
        </form>
        <p v-if="busy" role="status">正在读取推荐列表…</p>
        <p v-if="recommendationFailure" role="alert" class="error">{{ recommendationFailure }}</p>
        <p v-if="recommendations?.fallback" role="status">
          {{
            recommendations.fallback === 'unknown_user'
              ? '未知用户，已展示全局热门游戏。'
              : '该算法暂无候选，已切换到热门推荐。'
          }}
        </p>
        <p v-if="recommendations && applied" class="context">
          {{ applied.user_id }} · {{ methodName(recommendations.algorithm) }} · Top
          {{ applied.n }} · λ {{ applied.relevance }}
        </p>
        <div v-if="recommendations" class="columns">
          <article v-for="[title, result, original] in comparedLists" :key="title">
            <h3>{{ title }}</h3>
            <p v-if="!result?.items.length">暂无候选</p>
            <GameList
              :games="result?.items"
              :original="original"
              :mode="status"
              @select="showGame"
            />
          </article>
        </div>
      </section>
      <section v-if="tab === tabs[2]">
        <h2>用户画像</h2>
        <form @submit.prevent="loadProfile">
          <label>用户 ID<input v-model="user" list="user-ids" required /></label
          ><button>查看画像</button>
        </form>
        <p v-if="profileFailure" role="alert" class="error">{{ profileFailure }}</p>
        <p v-if="profileBusy">正在读取游戏库…</p>
        <article v-if="profile">
          <h3>{{ profile.user_id }}</h3>
          <dl class="library-counts">
            <dt>拥有游戏</dt>
            <dd>{{ format(profile.owned) }}</dd>
            <dt>玩过游戏</dt>
            <dd>{{ format(profile.played) }}</dd>
            <dt>总游玩时间（分钟）</dt>
            <dd>{{ format(profile.minutes) }}</dd>
          </dl>
          <div class="columns">
            <section>
              <h3>游玩时长排行</h3>
              <GameList
                v-if="'history' in profile"
                :games="profile.history || []"
                :mode="status"
                measure="minutes"
                @select="showGame"
              />
              <p v-else class="notice">此快照未收录逐游戏历史。</p>
            </section>
            <section>
              <h3>偏好类型 · 分钟</h3>
              <Chart
                v-if="profile.genres?.length"
                horizontal
                :labels="profile.genres.map((row) => row.genre)"
                :values="profile.genres.map((row) => row.minutes)"
                label="偏好类型游玩时长（分钟）"
              />
              <p v-else>没有可用于绘制类型偏好的元数据。</p>
              <h3>推荐回放</h3>
              <p class="context">按历史留出划分展示，可能包含库中游戏。</p>
              <GameList :games="profileRecommendations" :mode="status" @select="showGame" />
            </section>
          </div>
        </article>
      </section>
      <section v-if="tab === tabs[3]">
        <h2>游戏分析</h2>
        <form @submit.prevent="search">
          <label>标题或游戏 ID<input v-model="term" /></label><button>搜索</button>
        </form>
        <p v-if="gameFailure" role="alert" class="error">{{ gameFailure }}</p>
        <ul v-if="matches.length" class="matches">
          <li v-for="game in matches" :key="game.id">
            <button class="link" @click="showGame(game.id)">{{ game.title || game.id }}</button>
          </li>
        </ul>
        <p v-if="searched && !matches.length">未找到匹配的游戏。</p>
        <article v-if="selected" id="detail">
          <div class="detail-head">
            <GameCover :game="selected" :mode="status" />
            <div>
              <h3>{{ selected.title || selected.id }}</h3>
              <p v-if="status === 'steam'" class="context">
                名称来源
                {{
                  {
                    steam_games: '历史游戏目录',
                    'items.item_name': '历史拥有记录',
                    steam_store_appdetails: 'Steam 商店',
                  }[selected.title_source] || '未收录'
                }}
                · 封面来自当前 Steam 素材
                <span v-if="selected.genre_source === 'steam_store_appdetails'">
                  · 类型来自商店补全</span
                >
                <span v-if="selected.store_date">
                  · 商店采集 {{ selected.store_date.slice(0, 10) }}</span
                >
              </p>
              <p>{{ selected.tags.join(' · ') || '暂无标签' }}</p>
              <small
                >游戏 ID {{ selected.id }} · 训练玩家 {{ format(selected.train_players) }}</small
              >
            </div>
          </div>
          <label
            >相似度来源<select v-model="neighborMethod" @change="showGame(selected.id)">
              <option value="itemcf">ItemCF</option>
              <option value="content">内容</option>
            </select></label
          >
          <GameList :games="similar" :mode="status" @select="showGame" />
        </article>
        <div class="columns">
          <article>
            <label
              >统计维度<select v-model="analysis">
                <option v-for="[key, label] in Object.entries(analyses)" :key="key" :value="key">
                  {{ label }}
                </option>
              </select></label
            >
            <Chart
              v-if="analysisRows.length"
              :horizontal="['genres', 'tags', 'genre_pairs'].includes(analysis)"
              :labels="
                analysisRows.map((row) =>
                  String(
                    row.genre ?? row.tag ?? row.label ?? row.bucket ?? row.left + ' × ' + row.right,
                  ),
                )
              "
              :values="analysisRows.map((row) => row.count)"
              :label="analyses[analysis]"
            />
            <p>高活跃用户（至少 100 款） {{ format(stats.activity?.[0]?.high_activity_users) }}</p>
            <p>
              至多 5 位玩家的游戏 {{ format(stats.long_tail?.[0]?.games_with_at_most_5_players) }}
            </p>
          </article>
          <article>
            <h3>热门游戏</h3>
            <GameList
              :games="hot.slice(0, 5)"
              :mode="status"
              measure="players"
              @select="showGame"
            />
          </article>
        </div>
      </section>
      <ExperimentView
        v-if="tab === tabs[4]"
        :rows="experiments"
        :stage-two="stage2"
        :method-name="methodName"
      />
    </template>
  </main>
</template>
