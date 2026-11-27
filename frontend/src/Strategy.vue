<script setup>
import { computed, ref, watch } from 'vue'
import { api, fmt, gameLink, methods, resource, title } from './ui'
import UserPicker from './UserPicker.vue'
import GameList from './GameList.vue'
import LoadState from './LoadState.vue'
const props = defineProps({ user: String, release: Object, mode: String })
defineEmits(['update:user'])
const stage = props.release.stage2,
  config = props.release.manifest.config?.experiment || {}
const pool = Math.min(100, stage?.pool || config.pool || 30)
const bestK = Math.min(pool, stage?.k || config.k || 10)
const bestLambda = stage?.candidates.mmr.params.lambda ?? 0.6
const missing = stage?.candidates.mmr.params.missing_similarity ?? 0
const method = ref('hybrid'),
  n = ref(bestK),
  lambda = ref(bestLambda)
const descriptions = {
  hybrid: stage
    ? '合并 ItemCF 与二值 ALS 的候选，以等权倒数排名累加得分。'
    : '按各路候选的名次与配置权重融合。',
  itemcf: '从共同游玩同一批游戏的玩家中，寻找与历史物品相近的游戏。',
  als_binary: '将正向游玩视为隐式反馈，用潜在因子匹配玩家与游戏。',
  als_weighted: '用游玩时长调整隐式反馈置信度，再计算玩家与游戏的匹配度。',
  content: '按历史游戏的类型和标签召回相似内容。',
  popularity: '按训练集中的玩家数排序，提供热门基准。',
}
const baseline = resource(
  () => [props.user, method.value],
  ([id, m], s) => (id ? api('recommendations', { user_id: id, algorithm: m, n: pool }, s) : null),
)
const depth = computed(() => baseline.data.value?.items.length ?? 0)
watch(baseline.data, (r) => {
  if (r?.items.length) n.value = Math.min(n.value || bestK, r.items.length)
})
const count = computed(() => Math.max(0, Math.min(depth.value, Math.floor(n.value) || 1)))
function bound() {
  n.value = depth.value ? Math.min(depth.value, Math.max(1, Math.floor(n.value) || 1)) : bestK
}
const frozen = computed(
  () =>
    !!stage && method.value === 'hybrid' && lambda.value === bestLambda && count.value <= stage.k,
)
const ranked = resource(
  () => [props.user, method.value, lambda.value, frozen.value],
  ([id, m, l, useFrozen], s) =>
    id
      ? api(
          'recommendations',
          useFrozen
            ? { user_id: id, algorithm: 'mmr', n: stage.k }
            : { user_id: id, algorithm: m, diversify: true, n: pool, relevance: l },
          s,
        )
      : null,
)
const original = computed(() => baseline.data.value?.items.slice(0, count.value) || [])
const adjusted = computed(() => ranked.data.value?.items.slice(0, count.value) || [])
const removed = computed(() =>
  original.value.filter((g) => !adjusted.value.some((r) => r.id === g.id)),
)
function retryBoth() {
  baseline.retry()
  ranked.retry()
}
function reset() {
  method.value = 'hybrid'
  lambda.value = bestLambda
  n.value = baseline.data.value?.algorithm === 'hybrid' ? Math.min(bestK, depth.value) : bestK
}
</script>
<template>
  <div class="pagehead">
    <div>
      <h1>推荐策略对比</h1>
      <p>同一玩家、同一候选池的离线排序回放</p>
    </div>
    <UserPicker :modelValue="user" @update:modelValue="$emit('update:user', $event)" />
  </div>
  <div class="bench-controls">
    <label
      >候选策略<select v-model="method">
        <option v-for="(_, m) in descriptions" :value="m">{{ methods[m] }}</option>
      </select></label
    >
    <label
      >Top-N
      <input
        type="number"
        :min="depth ? 1 : 0"
        :max="depth"
        :disabled="!depth"
        :value="baseline.loading.value ? '' : depth ? n : 0"
        @input="n = $event.target.valueAsNumber"
        @change="bound"
    /></label>
    <label class="slider"
      >相关性权重 λ · {{ lambda.toFixed(2)
      }}<input
        aria-label="相关性权重"
        v-model.number="lambda"
        type="range"
        min="0"
        max="1"
        step="0.05"
      /><span>多样性优先 <i>相关性优先</i></span></label
    >
    <button class="secondary" @click="reset">{{ stage ? '恢复最优配置' : '恢复默认配置' }}</button>
  </div>
  <p class="context">
    {{ descriptions[method] }} 当前候选 {{ baseline.loading.value ? '…' : fmt(depth) }} 款 ·
    缺标签相似度 {{ missing }}。
  </p>
  <LoadState
    :loading="baseline.loading.value || ranked.loading.value"
    :error="baseline.error.value || ranked.error.value"
    @retry="retryBoth"
  >
    <p v-if="baseline.data.value?.fallback || ranked.data.value?.fallback" class="notice">
      此玩家缺少对应候选，展示热门回退结果。
    </p>
    <div class="columns compare">
      <section>
        <div class="sect">
          <h2>原始排序</h2>
          <span>{{ methods[baseline.data.value?.algorithm] }}</span>
        </div>
        <GameList :games="original" :mode="mode" />
      </section>
      <section>
        <div class="sect">
          <h2>重排结果</h2>
          <span>{{ frozen ? '冻结 MMR' : '可调 MMR' }} · λ {{ lambda }}</span>
        </div>
        <GameList :games="adjusted" :original="original" :mode="mode" />
      </section>
    </div>
    <div class="exits">
      <strong>移出榜单 · {{ removed.length }}</strong
      ><a v-for="g in removed" :href="gameLink(g.id)">{{ title(g) }}</a
      ><span v-if="!removed.length">此 Top-N 范围内没有游戏移出。</span>
    </div>
  </LoadState>
</template>
