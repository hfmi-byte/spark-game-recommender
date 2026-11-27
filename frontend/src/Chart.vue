<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use } from 'echarts/core'
import { BarChart, LineChart, ScatterChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([
  LineChart,
  ScatterChart,
  BarChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  CanvasRenderer,
])

const props = defineProps({
  labels: Array,
  values: Array,
  label: String,
  horizontal: Boolean,
  option: Object,
})
const container = ref()
let chart
let observer

function draw() {
  const categories = {
    type: 'category',
    data: props.labels,
    inverse: props.horizontal,
    axisLabel: {
      rotate: props.horizontal ? 0 : 25,
      hideOverlap: true,
      width: props.horizontal ? 150 : undefined,
      overflow: 'truncate',
      color: '#b6c5d0',
    },
  }
  const valueAxis = {
    type: 'value',
    axisLabel: { color: '#b6c5d0' },
    splitLine: { lineStyle: { color: '#354451' } },
  }
  chart?.setOption(
    {
      color: ['#74c9cf', '#e6bb80', '#9caee4', '#dd989b'],
      animation: false,
      textStyle: { color: '#c4d2dd' },
      grid: { left: props.horizontal ? 5 : 4, right: 18, top: 10, bottom: 6, containLabel: true },
      tooltip: { trigger: 'axis', renderMode: 'richText' },
      xAxis: props.horizontal ? valueAxis : categories,
      yAxis: props.horizontal ? categories : valueAxis,
      series: [
        {
          name: props.label,
          type: 'bar',
          data: props.values,
          barMaxWidth: 44,
          itemStyle: { color: '#73bac1' },
        },
      ],
      ...props.option,
    },
    { notMerge: true },
  )
}
onMounted(() => {
  chart = init(container.value)
  observer = new ResizeObserver(() => chart.resize())
  observer.observe(container.value)
  draw()
})
watch(() => [props.labels, props.values, props.label, props.horizontal, props.option], draw)
onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
})
</script>

<template>
  <div
    ref="container"
    class="chart"
    :style="horizontal ? { height: Math.max(120, labels.length * 25 + 40) + 'px' } : undefined"
    role="img"
    :aria-label="label"
  ></div>
</template>
