<script setup>
import Chart from './Chart.vue'
import GameList from './GameList.vue'
defineProps({ stats: Object, hot: Array, mode: String })
defineEmits(['select'])
const number = (n) => (n == null ? '—' : n.toLocaleString('zh-CN'))
const pct = (n) => (n == null ? '—' : (100 * n).toFixed(1) + '%')
</script>
<template>
  <h2>数据总览</h2>
  <dl class="ledger">
    <div
      v-for="[label, key] in [
        ['用户', 'users'],
        ['拥有记录游戏', 'games'],
        ['拥有记录', 'owned_count'],
        ['正向交互', 'positive_count'],
      ]"
      :key="key"
    >
      <dt>{{ label }}</dt>
      <dd>{{ number(stats.quality?.[key]) }}</dd>
    </div>
  </dl>
  <div class="overview-layout">
    <section>
      <h3>热门游戏排行榜</h3>
      <GameList :games="hot" :mode="mode" measure="players" @select="$emit('select', $event)" />
    </section>
    <aside>
      <h3>游戏类型分布</h3>
      <Chart
        v-if="stats.genres?.length"
        :labels="stats.genres.map((r) => r.genre)"
        :values="stats.genres.map((r) => r.count)"
        label="游戏数量"
      />
      <h3>游玩数量分布</h3>
      <Chart
        v-if="stats.games_per_user?.length"
        :labels="stats.games_per_user.map((r) => r.bucket + '–' + (r.bucket + 9))"
        :values="stats.games_per_user.map((r) => r.count)"
        label="用户数"
      />
      <h3>数据质量</h3>
      <dl class="quality">
        <template
          v-for="[label, key] in [
            ['元数据关联率', 'metadata_rate'],
            ['标签覆盖率', 'tag_rate'],
            ['重复记录', 'duplicates'],
            ['解析失败', 'parse_errors'],
            ['无效时长', 'invalid_playtime_rows'],
          ]"
          :key="key"
        >
          <dt>{{ label }}</dt>
          <dd>
            {{ key.endsWith('rate') ? pct(stats.quality?.[key]) : number(stats.quality?.[key]) }}
          </dd>
        </template>
      </dl>
    </aside>
  </div>
</template>
