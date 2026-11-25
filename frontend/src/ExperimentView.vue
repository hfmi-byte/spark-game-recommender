<script setup>
import { computed, ref } from 'vue'
import Chart from './Chart.vue'
const props = defineProps({ rows: Array, methodName: Function })
const split = ref('validation')
const metric = ref('ndcg')
const metrics = {
  recall: 'Recall',
  ndcg: 'NDCG',
  coverage: '目录覆盖率',
  ild: 'ILD',
  valid_pair_rate: '有效标签对比例',
  tag_rate: '标签覆盖率',
  recommend_seconds: '召回耗时（秒）',
}
const selected = computed(() => props.rows.filter((r) => r.split === split.value))
const columns = computed(() =>
  Object.entries(metrics).filter(([k]) => selected.value.some((r) => r[k] != null)),
)
const numeric = (n) => (n == null ? '—' : n.toFixed(4))
</script>
<template>
  <h2>算法实验</h2>
  <div class="controls">
    <label
      >数据划分<select v-model="split">
        <option value="validation">验证集</option>
        <option value="test">测试集</option>
      </select></label
    >
    <label
      >评价指标<select v-model="metric">
        <option v-for="[key, title] in columns" :key="key" :value="key">{{ title }}</option>
      </select></label
    >
    <span class="context">离线评价 · Top {{ selected[0]?.k ?? '—' }}</span>
  </div>
  <template v-if="selected.length">
    <h3>{{ metrics[metric] }} 对比</h3>
    <Chart
      :labels="selected.map((r) => methodName(r.algorithm))"
      :values="selected.map((r) => r[metric])"
      :label="metrics[metric]"
    />
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>算法</th>
            <th v-for="[k, title] in columns" :key="k">{{ title }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in selected" :key="r.algorithm">
            <th>{{ methodName(r.algorithm) }}</th>
            <td v-for="[k] in columns" :key="k" :class="{ emphasis: k === metric }">
              {{ numeric(r[k]) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
  <p v-else class="notice">当前划分没有可用实验结果。</p>
</template>
