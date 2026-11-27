<script setup>
import { computed, ref } from 'vue'
import Chart from './Chart.vue'
import GameList from './GameList.vue'
import LoadState from './LoadState.vue'
import { api, fmt, pct, resource } from './ui'
defineProps({ mode: String })
const { data, error, loading, retry } = resource(
  () => true,
  (_, s) => Promise.all([api('statistics', {}, s), api('popular', { n: 8 }, s)]),
)
const stats = computed(() => data.value?.[0] || {}),
  q = computed(() => stats.value.quality || {})
const dims = {
  games_per_user_ranges: '游玩款数',
  players_per_game: '每款玩家数',
  minutes_per_user: '累计时长',
}
const dim = ref('games_per_user_ranges')
const bins = computed(() => stats.value[dim.value] || [])
const labels = computed(() =>
  bins.value.map((r) =>
    dim.value === 'players_per_game'
      ? r.bucket === 0
        ? '1'
        : 2 ** r.bucket + '–' + (2 ** (r.bucket + 1) - 1)
      : (r.label ?? r.bucket + ' 分起'),
  ),
)
const taxonomy = ref('genres')
const symbols = computed(() => (stats.value[taxonomy.value] || []).slice(0, 10))
</script>
<template>
  <h1>数据总览</h1>
  <LoadState :error="error" :loading="loading" @retry="retry"
    ><template v-if="data">
      <div class="ledger">
        <div class="major">
          <small>正向游玩记录</small><strong>{{ fmt(q.positive_count) }}</strong>
        </div>
        <div>
          <small>拥有记录</small><strong>{{ fmt(q.owned_count) }}</strong>
        </div>
        <div>
          <small>历史玩家</small><strong>{{ fmt(q.users) }}</strong>
        </div>
        <div>
          <small>拥有记录游戏</small><strong>{{ fmt(q.games) }}</strong>
        </div>
      </div>
      <div class="overview-grid">
        <section>
          <div class="sect">
            <h2>热门游戏</h2>
            <a href="#/discover">浏览目录 ↗</a>
          </div>
          <p class="caption">按训练集中有正向交互的玩家数排序</p>
          <GameList :games="data[1]" :mode="mode" measure="players" />
        </section>
        <section class="instrument">
          <div class="sect"><h2>活跃度与长尾</h2></div>
          <div class="switches">
            <button v-for="(label, key) in dims" :aria-pressed="dim === key" @click="dim = key">
              {{ label }}
            </button>
          </div>
          <Chart
            v-if="bins.length"
            :labels="labels"
            :values="bins.map((r) => r.count)"
            :label="dim === 'players_per_game' ? '游戏数' : '玩家数'"
          />
          <p v-else class="notice">暂无分布记录。</p>
          <div class="fact">
            <strong>{{ fmt(stats.activity?.[0]?.high_activity_users) }}</strong
            ><span>位玩家玩过至少 100 款游戏</span>
          </div>
          <div class="fact">
            <strong>{{ fmt(stats.long_tail?.[0]?.games_with_at_most_5_players) }}</strong
            ><span>款游戏仅有 1–5 位正向玩家</span>
          </div>
        </section>
      </div>
      <div class="columns">
        <section>
          <div class="sect">
            <h2>目录分布</h2>
            <select v-model="taxonomy" aria-label="目录分布维度">
              <option value="genres">游戏类型</option>
              <option value="tags">游戏标签</option>
              <option value="genre_pairs">类型共现</option>
            </select>
          </div>
          <Chart
            v-if="symbols.length"
            horizontal
            :labels="symbols.map((r) => r.genre ?? r.tag ?? r.left + ' × ' + r.right)"
            :values="symbols.map((r) => r.count)"
            label="游戏数量"
          />
        </section>
        <section>
          <h2>数据质量</h2>
          <dl class="facts">
            <template
              v-for="[key, label] in [
                ['metadata_rate', '元数据关联率'],
                ['tag_rate', '历史标签覆盖率'],
                ['duplicates', '重复拥有记录'],
                ['invalid_playtime_rows', '无效时长记录'],
                ['parse_errors', '解析失败'],
              ]"
              ><dt>{{ label }}</dt>
              <dd>{{ key.endsWith('rate') ? pct(q[key]) : fmt(q[key]) }}</dd></template
            >
          </dl>
          <p class="caption">关联率与标签覆盖率按正向交互计。</p>
          <p v-if="stats.display_coverage" class="caption">
            展示名称覆盖 {{ pct(stats.display_coverage.after.owned_games.name_rate) }} ·
            按拥有记录游戏计
          </p>
        </section>
      </div>
    </template></LoadState
  >
</template>
