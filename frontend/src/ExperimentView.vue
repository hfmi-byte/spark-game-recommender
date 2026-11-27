<script setup>
import { computed, ref, watch } from 'vue'
import Chart from './Chart.vue'

const props = defineProps({
  rows: Array,
  methodName: Function,
  stageTwo: Object,
})
const stage = ref(props.stageTwo ? 2 : 1)
const split = ref('validation')
const group = ref('als_binary')
const metric = ref('ndcg')
const metrics = {
  recall: 'Recall',
  ndcg: 'NDCG',
  coverage: '目录覆盖率',
  ild: 'ILD',
  ild_lower_bound: 'ILD 下界',
  valid_pair_rate: '有效标签对比例',
  tag_rate: '标签覆盖率',
  compute_seconds: '计算耗时（秒）',
  recommend_seconds: '召回耗时（秒）',
}
const groups = {
  als_binary: '二值 ALS',
  als_weighted: '时长 ALS',
  content: '内容参数',
  hybrid: '融合消融',
  mmr: '多样性权衡',
  other: '基准与其他',
}
const rows = computed(() =>
  props.rows.filter((r) => (r.stage ?? 1) === stage.value && r.split === split.value),
)
const grouped = computed(() => stage.value === 2 && split.value === 'validation')
const family = (r) => (r.algorithm in groups ? r.algorithm : 'other')
const available = computed(() =>
  Object.keys(groups).filter((g) => rows.value.some((r) => family(r) === g)),
)
watch(available, (values) => {
  if (!values.includes(group.value)) group.value = values[0]
})
const selected = computed(() =>
  rows.value.filter((r) => !grouped.value || family(r) === group.value),
)
const columns = computed(() =>
  Object.entries(metrics).filter(([k]) => selected.value.some((r) => r[k] != null)),
)
const plotted = computed(() =>
  columns.value.some(([k]) => k === metric.value) ? metric.value : columns.value[0]?.[0],
)
const numeric = (n) => (n == null ? '—' : n.toFixed(4))
function label(r) {
  if (stage.value === 1 && r.algorithm === 'hybrid') return '混合推荐'
  if (!grouped.value) return props.methodName(r.algorithm)
  const p = r.params || {}
  if (p.lambda != null) return `λ ${p.lambda} · 缺标签 ${p.missing_similarity}`
  if (p.weights) return settings(r)
  return r.name
}
function settings(r) {
  const p = r.params || {}
  if (p.weights)
    return Object.entries(p.weights)
      .map(([k, v]) => `${props.methodName(k)} × ${v}`)
      .join(' + ')
  if (p.lambda != null) return `λ ${p.lambda} · 缺标签相似度 ${p.missing_similarity}`
  if (p.rank != null) return `rank ${p.rank} · α ${p.alpha} · reg ${p.regParam} · iter ${p.maxIter}`
  if (p.cap != null) return `上限 ${p.cap} · ${p.weight} · ${p.normalize ? '归一化' : '原始权重'}`
  return p.input?.split('/').pop() || '—'
}
</script>
<template>
  <h2>算法实验</h2>
  <div class="controls">
    <label v-if="stageTwo"
      >实验阶段<select v-model="stage">
        <option :value="1">第一阶段 · 基准</option>
        <option :value="2">第二阶段 · 参数实验</option>
      </select></label
    >
    <label
      >数据划分<select v-model="split">
        <option value="validation">验证集</option>
        <option value="test">测试集</option>
      </select></label
    >
    <label v-if="grouped"
      >实验组<select v-model="group">
        <option v-for="key in available" :key="key" :value="key">
          {{ groups[key] }}
        </option>
      </select></label
    >
    <label
      >评价指标<select :value="plotted" @change="metric = $event.target.value">
        <option v-for="[key, title] in columns" :key="key" :value="key">
          {{ title }}
        </option>
      </select></label
    >
    <span class="context"
      >离线评价 · Top {{ selected[0]?.k ?? '—' }} · {{ selected.length }} 组</span
    >
  </div>
  <p v-if="stage === 2" class="context">
    {{ stageTwo.version }} ·
    {{ split === 'validation' ? '验证集用于选参' : '冻结配置后的测试集评价' }}
  </p>
  <details v-if="stage === 2" class="context">
    <summary>冻结发布配置</summary>
    <p>ItemCF + Binary ALS · {{ settings(stageTwo.candidates.als_binary) }}</p>
    <p>
      {{ settings(stageTwo.candidates.hybrid) }} · RRF offset {{ stageTwo.rrf_offset }} · 候选池
      {{ stageTwo.pool }}
    </p>
    <p>{{ settings(stageTwo.candidates.mmr) }} · Top {{ stageTwo.k }}</p>
  </details>
  <template v-if="selected.length">
    <h3>{{ metrics[plotted] }} 对比</h3>
    <Chart
      :labels="selected.map(label)"
      :values="selected.map((r) => r[plotted])"
      :label="metrics[plotted]"
      :horizontal="grouped"
    />
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>算法 / 实验</th>
            <th v-if="stage === 2">参数</th>
            <th v-for="[k, title] in columns" :key="k">{{ title }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in selected" :key="[r.report, r.name, r.algorithm].join('/')">
            <th>{{ label(r) }}</th>
            <td v-if="stage === 2">{{ settings(r) }}</td>
            <td v-for="[k] in columns" :key="k" :class="{ emphasis: k === plotted }">
              {{ numeric(r[k]) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
  <p v-else class="notice">当前划分没有可用实验结果。</p>
</template>
