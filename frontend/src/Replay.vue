<script setup>
import { api, resource } from './ui'
import UserPicker from './UserPicker.vue'
import GameShelf from './GameShelf.vue'
import LoadState from './LoadState.vue'
const props = defineProps({ user: String, mode: String, release: Object })
defineEmits(['update:user'])
const { data, error, loading, retry } = resource(
  () => props.user,
  (id, s) =>
    id ? api('recommendations', { user_id: id, n: props.release.stage2?.k || 10 }, s) : null,
)
</script>
<template>
  <div class="pagehead">
    <div>
      <h1>个性化推荐</h1>
      <p>历史留出回放，列表可能包含玩家已拥有的游戏。</p>
    </div>
    <UserPicker :modelValue="user" @update:modelValue="$emit('update:user', $event)" />
  </div>
  <LoadState :loading="loading" :error="error" @retry="retry"
    ><div v-if="data">
      <div class="sect">
        <h2>{{ user }} 的推荐榜单</h2>
        <span
          >{{ data.fallback ? '热门回退' : release.stage2 ? '冻结 RRF + MMR' : '混合推荐' }} ·
          {{ data.items.length }} 款</span
        >
      </div>
      <GameShelf :games="data.items" :mode="mode" ranked />
    </div>
    <p class="notice" v-else>当前快照没有玩家。</p></LoadState
  >
</template>
