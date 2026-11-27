<script setup>
import { api, fmt, resource } from './ui'
import LoadState from './LoadState.vue'
const { data, error, loading, retry } = resource(
  () => true,
  (_, s) => api('performance', {}, s),
)
</script>
<template>
  <h1>分布式性能</h1>
  <LoadState :error="error" :loading="loading" @retry="retry"
    ><template v-if="data">
      <div class="sect">
        <h2>多节点 Spark 实验</h2>
        <span>集群运行记录</span>
      </div>
      <div v-if="!data.runs.length" class="pending">
        <span class="status-line"></span>
        <h2>等待多节点实验</h2>
        <p>
          发布同一数据版本与任务在不同集群规模下的实测记录后，此处将展示耗时、吞吐量和相对基准的加速比。
        </p>
      </div>
      <div v-else class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>任务 / 数据版本</th>
              <th>节点</th>
              <th>耗时（秒）</th>
              <th>吞吐（行/秒）</th>
              <th>加速比</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in data.runs" :key="r.run_id">
              <th>{{ r.task }} / {{ r.dataset }}</th>
              <td>{{ fmt(r.nodes) }}</td>
              <td>{{ fmt(r.seconds) }}</td>
              <td>{{ fmt(r.rows_per_second) }}</td>
              <td>{{ fmt(r.speedup) }}</td>
            </tr>
          </tbody>
        </table>
      </div></template
    ></LoadState
  >
</template>
