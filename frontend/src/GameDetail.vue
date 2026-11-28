<script setup>
import { ref } from 'vue'
import { api, resource, fmt, title } from './ui'
import GameCover from './GameCover.vue'
import GameShelf from './GameShelf.vue'
import LoadState from './LoadState.vue'
const props = defineProps({ id: String, mode: String, back: String })
const method = ref('itemcf')
const { data, error, loading, retry } = resource(
  () => props.id,
  (id, s) => api('games/' + encodeURIComponent(id), {}, s),
)
const related = resource(
  () => [props.id, method.value],
  ([id, m], s) => api('games/' + encodeURIComponent(id) + '/similar', { method: m }, s),
)
</script>
<template>
  <a class="back" :href="back || '#/discover'"
    >← {{ back && !back.startsWith('#/discover') ? '返回上一页' : '返回游戏目录' }}</a
  >
  <LoadState :error="error" :loading="loading" @retry="retry"
    ><template v-if="data"
      ><div class="detail-spread">
        <GameCover :game="data" :mode="mode" />
        <div>
          <small>AppID {{ id }}</small>
          <h1>{{ title(data) }}</h1>
          <p>{{ data.genres.join(' / ') || '历史类型未收录' }}</p>
          <div class="fact">
            <strong>{{ fmt(data.train_players) }}</strong
            ><span>位训练集玩家</span>
          </div>
        </div>
      </div>
      <h2>游戏标签</h2>
      <p class="tagline">{{ data.tags.join('　/　') || '暂无历史标签' }}</p>
      <p v-if="mode === 'steam'" class="caption">
        名称来源 ·
        {{
          {
            steam_games: '历史游戏目录',
            'items.item_name': '历史拥有记录',
            steam_store_appdetails: 'Steam 商店',
            wikidata: 'Wikidata',
          }[data.title_source] || '未收录'
        }}
        <span v-if="data.genre_source === 'wikidata'"> · 类型来自 Wikidata</span>
        · 封面来自当前 Steam 素材
        <span v-if="data.store_date">· 商店资料 {{ data.store_date.slice(0, 10) }}</span>
      </p>
      <div v-if="data.wikidata" class="caption">
        <a :href="'https://www.wikidata.org/wiki/' + data.wikidata.qid"
          >Wikidata {{ data.wikidata.qid }}</a
        >
        <p v-if="data.wikidata.release_dates.length">
          发布日期 · {{ data.wikidata.release_dates.join(' / ') }}
        </p>
        <p v-if="data.wikidata.developers.length">
          开发商 · {{ data.wikidata.developers.join(' / ') }}
        </p>
      </div></template
    ></LoadState
  >
  <div class="sect">
    <h2>相关游戏</h2>
    <select aria-label="相似度来源" v-model="method">
      <option value="itemcf">共同游玩</option>
      <option value="content">内容相似</option>
    </select>
  </div>
  <LoadState :loading="related.loading.value" :error="related.error.value" @retry="related.retry"
    ><GameShelf :games="related.data.value || []" :mode="mode"
  /></LoadState>
</template>
