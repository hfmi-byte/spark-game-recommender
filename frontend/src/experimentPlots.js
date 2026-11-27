import { methods } from './ui'

export const metrics = {
  ndcg: 'NDCG',
  recall: 'Recall',
  ild: 'ILD',
  coverage: '目录覆盖率',
  valid_pair_rate: '有效标签对比例',
  tag_rate: '标签覆盖率',
  ild_lower_bound: 'ILD 下界',
  compute_seconds: '计算耗时（秒）',
  recommend_seconds: '召回耗时（秒）',
}
export function params(r) {
  const p = r.params || {}
  if (p.weights)
    return Object.entries(p.weights)
      .map(([k, w]) => (k === 'itemcf' ? 'ItemCF' : methods[k] || k) + ' × ' + w)
      .join(' + ')
  if (p.lambda != null) return 'λ ' + p.lambda + ' / 缺标签 ' + p.missing_similarity
  if (p.rank != null)
    return 'rank ' + p.rank + ' · α ' + p.alpha + ' · reg ' + p.regParam + ' · iter ' + p.maxIter
  if (p.cap != null)
    return (
      p.cap +
      ' · ' +
      (p.weight === 'binary' ? '二值' : '时长') +
      ' · ' +
      (p.normalize ? '归一化' : '原始')
    )
  return p.input?.split('/').pop() || '—'
}
export function methodLabel(r) {
  return (r.stage ?? 1) === 1 && r.algorithm === 'hybrid'
    ? '一期融合'
    : methods[r.algorithm] || r.algorithm.replace('mmr_', 'MMR λ ')
}
const axis = {
  axisLabel: { color: '#aec1ca' },
  splitLine: { lineStyle: { color: '#2c414f' } },
  axisLine: { lineStyle: { color: '#405563' } },
}
const legend = { top: 0, textStyle: { color: '#c8d3d7' } }
const grid = { top: 50, left: 12, right: 25, bottom: 16, containLabel: true }
export function grouped(labels, series, type = 'bar', horizontal = false) {
  const category = {
    ...axis,
    type: 'category',
    data: labels,
    axisLabel: {
      ...axis.axisLabel,
      hideOverlap: true,
      width: horizontal ? 155 : 85,
      overflow: 'truncate',
    },
    inverse: horizontal,
  }
  const value = { ...axis, type: 'value' }
  return {
    grid,
    legend,
    xAxis: horizontal ? value : category,
    yAxis: horizontal ? category : value,
    series: series
      .filter((s) => s.data.some(Number.isFinite))
      .map((s) => ({ ...s, type, barMaxWidth: 32, symbolSize: 9, connectNulls: false })),
  }
}
export function measured(rows, keys) {
  return keys.map((k) => ({
    name: metrics[k],
    data: rows.map((r) => (Number.isFinite(r[k]) ? r[k] : null)),
  }))
}
export function scatter(rows, x) {
  const points = rows.filter((r) => Number.isFinite(r[x]) && Number.isFinite(r.ild))
  const bounds = {
    min: ({ min, max }) => Math.max(0, min - Math.max((max - min) * 0.12, 0.005)),
    max: ({ min, max }) => Math.min(1, max + Math.max((max - min) * 0.12, 0.005)),
  }
  return {
    legend,
    grid: { ...grid, bottom: 36, right: 50 },
    tooltip: {
      trigger: 'item',
      renderMode: 'richText',
      formatter: (p) =>
        p.data.name +
        '\n' +
        metrics[x] +
        '  ' +
        p.value[0].toFixed(4) +
        '\nILD  ' +
        p.value[1].toFixed(4),
    },
    xAxis: {
      ...axis,
      ...bounds,
      type: 'value',
      scale: true,
      name: metrics[x],
      nameLocation: 'middle',
      nameGap: 28,
      nameTextStyle: { color: '#bfd2d8' },
    },
    yAxis: {
      ...axis,
      ...bounds,
      type: 'value',
      scale: true,
      name: 'ILD',
      nameTextStyle: { color: '#bfd2d8' },
    },
    series: [...new Set(points.map((r) => r.params.missing_similarity))].sort().map((m, i) => ({
      name: '缺标签 ' + m,
      type: 'scatter',
      symbol: ['circle', 'diamond', 'triangle'][i % 3],
      symbolSize: 14,
      data: points
        .filter((r) => r.params.missing_similarity === m)
        .map((r) => ({ name: params(r), value: [r[x], r.ild] })),
    })),
  }
}
