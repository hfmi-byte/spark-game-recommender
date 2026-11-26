<script setup>
import GameCover from './GameCover.vue'
const props = defineProps({ games: Array, mode: String, measure: String, original: Array })
defineEmits(['select'])
function movement(id, index) {
  const previous = props.original.findIndex((game) => game.id === id)
  if (previous < 0) return '新入榜'
  const delta = previous - index
  return delta > 0 ? '↑ ' + delta : delta < 0 ? '↓ ' + -delta : '—'
}
</script>
<template>
  <ol class="catalog">
    <li v-for="(game, index) in games" :key="game.id">
      <button @click="$emit('select', game.id)">
        <span class="rank">{{ String(index + 1).padStart(2, '0') }}</span>
        <GameCover :game="game" :mode="mode" />
        <span class="game-name"
          ><b>{{ game.title || '游戏 ' + game.id }}</b>
          <small>{{
            measure === 'minutes'
              ? '游戏 ID ' + game.id
              : (game.genres?.length ? game.genres : game.tags || []).join(' / ') || '类型未收录'
          }}</small></span
        >
        <span v-if="original" class="movement">{{ movement(game.id, index) }}</span>
        <span v-if="measure === 'players'" class="value"
          >{{ game.score }}<small>训练玩家</small></span
        >
        <span v-if="measure === 'minutes'" class="value"
          >{{ game.playtime_minutes }}<small>分钟</small></span
        >
      </button>
    </li>
  </ol>
  <p v-if="!games?.length" class="notice">暂无游戏记录</p>
</template>
