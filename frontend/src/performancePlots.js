import { grouped } from './experimentPlots'

export const workloads = { itemcf: 'ItemCF', als: 'Binary ALS' }

export function runtimePlot(groups) {
  return grouped(
    groups.map((group) => group.group),
    Object.entries(workloads).map(([key, name]) => ({
      name,
      data: groups.map((group) => group.workloads[key].mean_seconds),
    })),
  )
}

export function scalingPlot(groups) {
  const series = Object.entries(workloads).flatMap(([key, name], index) => {
    const color = ['#74c9cf', '#e6bb80'][index]
    const data = groups.map((group) => ({
      name: group.group,
      value: [group.cores, group.workloads[key].speedup],
    }))
    return [
      {
        name,
        type: 'line',
        data: data.filter((point) => point.name !== 'C'),
        itemStyle: { color },
      },
      {
        name: name + ' · C',
        type: 'scatter',
        data: data.filter((point) => point.name === 'C'),
        symbol: 'diamond',
        symbolSize: 11,
        itemStyle: { color },
      },
    ]
  })
  const frame = runtimePlot(groups)
  const end = Math.max(...groups.map((group) => group.cores))
  return {
    ...frame,
    grid: { ...frame.grid, top: 60, bottom: 38 },
    xAxis: {
      ...frame.yAxis,
      name: 'Executor 总核数',
      nameLocation: 'middle',
      nameGap: 28,
      nameTextStyle: { color: '#a9bac4' },
      min: 1,
      max: end,
      interval: 1,
    },
    tooltip: {
      trigger: 'item',
      renderMode: 'richText',
      formatter: (point) =>
        point.seriesName +
        ' / ' +
        point.name +
        '\n' +
        point.value[0] +
        ' 核 · ' +
        point.value[1].toFixed(3) +
        '×',
    },
    series: [
      ...series,
      {
        name: '理想线性',
        type: 'line',
        data: [
          [1, 1],
          [end, end],
        ],
        lineStyle: { type: 'dashed', color: '#a9bac4' },
        itemStyle: { color: '#a9bac4' },
        symbol: 'none',
      },
    ],
  }
}

export function repeatPlot(groups, runs, workload) {
  const categories = groups.map((group) => group.group)
  const points = runs.map(({ group, record }) => ({
    name: record.run_id,
    value: [group, record[workload + '_seconds']],
  }))
  const frame = runtimePlot(groups)
  return {
    ...frame,
    tooltip: {
      trigger: 'item',
      renderMode: 'richText',
      formatter: ({ seriesName, name, value }) =>
        seriesName + ' / ' + name + '\n' + value[1].toFixed(3) + ' 秒',
    },
    yAxis: { ...frame.yAxis, scale: true },
    series: [
      { name: '单次运行', type: 'scatter', data: points, symbolSize: 9 },
      {
        name: '组均值',
        type: 'scatter',
        symbol: 'diamond',
        symbolSize: 13,
        data: groups.map((group, i) => [categories[i], group.workloads[workload].mean_seconds]),
      },
    ],
  }
}
