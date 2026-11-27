<script setup>
import GameCover from './GameCover.vue'
import { gameLink, title } from './ui'
defineProps({ games: Array, mode: String, ranked: Boolean })
</script>
<template>
  <div class="shelf">
    <a v-for="(game, i) in games" :key="game.id" :href="gameLink(game.id)" class="tile">
      <GameCover :game="game" :mode="mode" />
      <div class="tile-caption">
        <span v-if="ranked" class="position">{{ String(i + 1).padStart(2, '0') }}</span>
        <div>
          <b>{{ title(game) }}</b
          ><small>{{
            (game.genres?.length ? game.genres : game.tags || []).slice(0, 3).join(' · ') ||
            'AppID ' + game.id
          }}</small>
        </div>
      </div></a
    >
  </div>
  <p v-if="!games?.length" class="notice">暂无游戏记录。</p>
</template>
