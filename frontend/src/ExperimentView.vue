<script setup>
import { computed, ref, watch } from 'vue'
import Chart from './Chart.vue'
import { grouped, measured, metrics, methodLabel, params, scatter } from './experimentPlots'
const props = defineProps({ release: Object })
const s2 = props.release.stage2
const sections = s2
  ? {
      als: 'ALS 敏感性',
      content: 'Content 参数',
      rrf: '融合消融',
      mmr: '多样性权衡',
      final: '最终测试',
      phases: '阶段对照',
      records: '全部二期记录',
      base: '第一阶段',
    }
  : { base: '第一阶段' }
const tab = ref(s2 ? 'als' : 'base'),
  feedback = ref('als_binary'),
  variable = ref('rank'),
  target = ref('ndcg'),
  split = ref('validation')
const rows = props.release.metrics || []
const validation = rows.filter((r) => r.stage === 2 && r.split === 'validation'),
  finals = rows.filter((r) => r.stage === 2 && r.split === 'test')
const alsKeys = ['rank', 'alpha', 'regParam', 'maxIter']
const available = computed(() =>
  alsKeys.filter((k) =>
    validation.some((r) => r.algorithm === feedback.value && r.name.includes('-' + k + '-')),
  ),
)
watch(
  available,
  (ks) => {
    if (!ks.includes(variable.value)) variable.value = ks[0]
  },
  { immediate: true },
)
const old = computed(() => rows.filter((r) => (r.stage ?? 1) === 1 && r.split === split.value))
function isSelected(r) {
  const ref = s2?.candidates[r.algorithm]?.receipt
  return (
    (ref && ref === r.report.replace(/\/$/, '') + '/' + r.name + '.json') ||
    (ref && ref.endsWith('/' + r.report.split('/').filter(Boolean).pop() + '/' + r.name + '.json'))
  )
}
const source = computed(() => {
  switch (tab.value) {
    case 'records':
      return split.value === 'test' ? finals : validation
    case 'base':
      return old.value
    case 'als':
      return validation
        .filter(
          (r) => r.algorithm === feedback.value && r.name.includes('-' + variable.value + '-'),
        )
        .sort((a, b) => a.params[variable.value] - b.params[variable.value])
    case 'content':
      return validation
        .filter((r) => r.algorithm === 'content' && r.params.cap != null)
        .sort((a, b) => a.params.cap - b.params.cap)
    case 'rrf':
      return validation.filter((r) => r.algorithm === 'hybrid' && r.params.weights)
    case 'mmr':
      return validation
        .filter((r) => r.algorithm === 'mmr' && r.params.lambda != null)
        .sort(
          (a, b) =>
            a.params.lambda - b.params.lambda ||
            a.params.missing_similarity - b.params.missing_similarity,
        )
    case 'final':
      return finals
    case 'phases':
      return [...old.value, ...(split.value === 'test' ? finals : validation.filter(isSelected))]
    default:
      return []
  }
})
const contentOpts = ['binary', 'playtime'].flatMap((weight) =>
  [false, true].map((norm) => ({ weight, norm })),
)
const metricOptions = computed(() =>
  (tab.value === 'mmr' ? ['ndcg', 'recall'] : ['ndcg', 'recall', 'coverage']).filter((k) =>
    source.value.some((r) => Number.isFinite(r[k])),
  ),
)
const selectedMetric = computed(() =>
  metricOptions.value.includes(target.value) ? target.value : metricOptions.value[0] || 'ndcg',
)
const plot = computed(() => {
  const r = source.value,
    k = selectedMetric.value
  switch (tab.value) {
    case 'als':
      return grouped(
        r.map((x) => String(x.params[variable.value])),
        measured(r, ['recall', 'ndcg']),
        'line',
      )
    case 'content': {
      const caps = [...new Set(r.map((x) => x.params.cap))]
      return grouped(
        caps.map((x) => '上限 ' + x),
        contentOpts.map(({ weight, norm }) => ({
          name: (weight === 'binary' ? '二值' : '时长') + (norm ? ' · 归一化' : ' · 原始'),
          data: caps.map(
            (c) =>
              r.find(
                (x) =>
                  x.params.cap === c && x.params.weight === weight && x.params.normalize === norm,
              )?.[k] ?? null,
          ),
        })),
      )
    }
    case 'rrf':
      return grouped(
        r.map((x) => x.name + ' · ' + params(x)),
        measured(r, [k]),
        'bar',
        true,
      )
    case 'mmr':
      return scatter(r, k)
    case 'phases': {
      const cohort = r.filter((x) => x.stage === 2)
      const labels = [],
        first = [],
        second = []
      for (const x of cohort) {
        const previous = old.value.find(
          (o) =>
            o.k === x.k &&
            o.algorithm === (x.algorithm === 'mmr' ? 'mmr_' + x.params.lambda : x.algorithm),
        )
        if (Number.isFinite(previous?.[k]) && Number.isFinite(x[k])) {
          labels.push(methodLabel(x))
          first.push(previous[k] ?? null)
          second.push(x[k] ?? null)
        }
      }
      return grouped(labels, [
        { name: '第一阶段', data: first },
        { name: '第二阶段 · 入选配置', data: second },
      ])
    }
    default:
      return grouped(r.map(methodLabel), measured(r, ['recall', 'ndcg', 'ild']))
  }
})
const headings = {
  als: '参数变化与命中质量',
  content: '标签频率上限与历史权重',
  rrf: '不同召回组合的贡献',
  mmr: '准确性与列表多样性',
  final: '冻结后的三种策略',
  phases: '同一划分与 K 的阶段对照',
  base: '基准算法对照',
  records: '第二阶段实验记录',
}
const secondary = computed(() =>
  grouped(source.value.map(params), measured(source.value, ['valid_pair_rate', 'ild_lower_bound'])),
)
const cols = computed(() =>
  Object.keys(metrics).filter((k) => source.value.some((r) => r[k] != null)),
)
</script>
<template>
  <div class="pagehead">
    <div>
      <h1>算法实验</h1>
      <p v-if="s2">
        {{ s2.version }} · 二期验证 {{ validation.length }} 组 / 测试 {{ finals.length }} 组
      </p>
      <p v-else>第一阶段快照 · {{ rows.length }} 条离线评价记录</p>
    </div>
  </div>
  <details v-if="s2" class="model-note">
    <summary>冻结模型配置</summary>
    <p>
      二值 ALS · {{ params(s2.candidates.als_binary) }}<br />{{ params(s2.candidates.hybrid) }} ·
      RRF offset {{ s2.rrf_offset }} · 候选池 {{ s2.pool }}<br />{{ params(s2.candidates.mmr) }} ·
      Top {{ s2.k }}
    </p>
  </details>
  <div class="research-tabs">
    <button v-for="(label, key) in sections" :aria-pressed="key === tab" @click="tab = key">
      {{ label }}
    </button>
  </div>
  <div class="sect">
    <h2>{{ headings[tab] }}</h2>
    <span
      >{{
        tab === 'final'
          ? '测试集'
          : ['phases', 'base', 'records'].includes(tab)
            ? split === 'validation'
              ? '验证集'
              : '测试集'
            : '验证集'
      }}
      · Top {{ source[0]?.k ?? '—' }}</span
    >
  </div>
  <div class="inline filters">
    <template v-if="tab === 'als'"
      ><label
        >反馈<select v-model="feedback">
          <option value="als_binary">二值 ALS</option>
          <option value="als_weighted">时长 ALS</option>
        </select></label
      >
      <label
        >参数<select v-model="variable">
          <option v-for="k in available">{{ k }}</option>
        </select></label
      ></template
    >
    <label v-if="['content', 'rrf', 'mmr', 'phases'].includes(tab)"
      >评价指标<select :value="selectedMetric" @change="target = $event.target.value">
        <option v-for="k in metricOptions" :value="k">{{ metrics[k] }}</option>
      </select></label
    >
    <label v-if="['phases', 'base', 'records'].includes(tab)"
      >数据划分<select v-model="split">
        <option value="validation">验证集</option>
        <option value="test">测试集</option>
      </select></label
    >
  </div>
  <div v-if="tab !== 'records'" class="plot-panel">
    <Chart v-if="plot.series.length" :option="plot" :label="headings[tab]" />
    <p v-else class="notice">此快照缺少绘制该对照所需的成对指标。</p>
  </div>
  <template v-if="tab === 'mmr'"
    ><h2>缺标签策略与有效游戏对</h2>
    <p class="caption">有效对比例的分母是列表内全部游戏对；ILD 下界将未知游戏对的距离记为零。</p>
    <Chart v-if="secondary.series.length" :option="secondary" label="有效标签对比例与 ILD 下界"
  /></template>
  <h2>
    实验明细 <small>{{ source.length }} 组</small>
  </h2>
  <div v-if="source.length" class="table-scroll">
    <table>
      <thead>
        <tr>
          <th>实验 / 策略</th>
          <th>参数</th>
          <th v-for="k in cols">{{ metrics[k] }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in source" :key="[r.stage, r.report, r.name, r.algorithm].join('/')">
          <th>
            {{ tab === 'phases' ? (r.stage === 2 ? '二期 · ' : '一期 · ') : '' }}{{ methodLabel(r)
            }}<small>{{ r.name }}</small>
          </th>
          <td>{{ params(r) }}</td>
          <td v-for="k in cols">{{ r[k] == null ? '—' : r[k].toFixed(4) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
  <p v-else class="notice">没有对应的实验记录。</p>
</template>
