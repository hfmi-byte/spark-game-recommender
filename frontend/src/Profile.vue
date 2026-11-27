<script setup>
import { api, fmt, resource, gameLink, title } from './ui'
import UserPicker from './UserPicker.vue'
import GameShelf from './GameShelf.vue'
import GameCover from './GameCover.vue'
import GameList from './GameList.vue'
import Chart from './Chart.vue'
import LoadState from './LoadState.vue'
const props = defineProps({ user: String, mode: String })
defineEmits(['update:user'])
const { data, error, loading, retry } = resource(
  () => props.user,
  (id, s) =>
    id
      ? Promise.all([
          api('users/' + encodeURIComponent(id), {}, s),
          api('recommendations', { user_id: id, n: 4 }, s),
        ])
      : null,
)
</script>
<template>
  <div class="pagehead">
    <div>
      <h1>玩家画像</h1>
      <p>游戏库与累计游玩记录</p>
    </div>
    <UserPicker :modelValue="user" @update:modelValue="$emit('update:user', $event)" />
  </div>
  <LoadState :error="error" :loading="loading" @retry="retry"
    ><template v-if="data">
      <div class="profile-spread">
        <div class="player-summary">
          <small>玩家档案</small>
          <h2>{{ user }}</h2>
          <div class="hours">
            {{ fmt(data[0].minutes == null ? null : data[0].minutes / 60) }} <small>小时</small>
          </div>
          <p>玩过 {{ fmt(data[0].played) }} 款 <span> / </span> 拥有 {{ fmt(data[0].owned) }} 款</p>
        </div>
        <a v-if="data[0].history?.length" :href="gameLink(data[0].history[0].id)" class="favorite"
          ><GameCover :game="data[0].history[0]" :mode="mode" /><small>游玩时间最长</small
          ><b>{{ title(data[0].history[0]) }}</b></a
        >
      </div>
      <div class="columns">
        <section>
          <h2>游玩时间排行</h2>
          <GameList :games="data[0].history || []" :mode="mode" measure="minutes" />
        </section>
        <section>
          <h2>偏好类型</h2>
          <Chart
            v-if="data[0].genres?.length"
            horizontal
            :labels="data[0].genres.slice(0, 10).map((r) => r.genre)"
            :values="data[0].genres.slice(0, 10).map((r) => r.minutes)"
            label="累计分钟"
          />
          <p v-else class="notice">缺少可归类的游玩时长。</p>
        </section>
      </div>
      <h2>该玩家的推荐回放</h2>
      <p class="caption">基于历史留出划分，可能包含库中游戏。</p>
      <GameShelf :games="data[1].items" :mode="mode" />
    </template>
    <p v-else class="notice">当前快照没有玩家。</p></LoadState
  >
</template>
