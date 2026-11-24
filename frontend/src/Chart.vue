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
    grid: { left: 48, right: 20, top: 16, bottom: 70 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: props.labels, axisLabel: { rotate: 30, hideOverlap: true } },
    yAxis: { type: 'value' },
    series: [{ name: props.label, type: 'bar', data: props.values, itemStyle: { color: '#187b71', borderRadius: [4, 4, 0, 0] } }],
  })
}
onMounted(() => {
  chart = init(container.value)
  observer = new ResizeObserver(() => chart.resize())
  observer.observe(container.value)
  draw()
})
watch(() => [props.labels, props.values, props.label], draw)
onBeforeUnmount(() => { observer?.disconnect(); chart?.dispose() })
</script>

<template><div ref="container" class="chart" role="img" :aria-label="label"></div></template>
