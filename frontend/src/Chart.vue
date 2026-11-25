<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use } from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([BarChart, GridComponent, TooltipComponent, CanvasRenderer])

const props = defineProps({ labels: Array, values: Array, label: String })
const container = ref()
let chart
let observer

function draw() {
  chart?.setOption({
    animation: false,
    textStyle: { color: '#c4d2dd' },
    grid: { left: 42, right: 14, top: 16, bottom: 50 },
    tooltip: { trigger: 'axis' },
    xAxis: {
      type: 'category',
      data: props.labels,
      axisLabel: { rotate: 20, hideOverlap: true, color: '#b6c5d0' },
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: '#b6c5d0' },
      splitLine: { lineStyle: { color: '#354451' } },
    },
    series: [
      {
        name: props.label,
        type: 'bar',
        data: props.values,
        barMaxWidth: 44,
        itemStyle: { color: '#84aec6' },
      },
    ],
  })
}
onMounted(() => {
  chart = init(container.value)
  observer = new ResizeObserver(() => chart.resize())
  observer.observe(container.value)
  draw()
})
watch(() => [props.labels, props.values, props.label], draw)
onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
})
</script>

<template><div ref="container" class="chart" role="img" :aria-label="label"></div></template>
