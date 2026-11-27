<script setup>
import { computed, ref } from 'vue'
import Chart from './Chart.vue'
import LoadState from './LoadState.vue'
import { api, fmt, pct, resource } from './ui'
import { repeatPlot, runtimePlot, scalingPlot, workloads } from './performancePlots'

const { data, error, loading, retry } = resource(
  () => true,
  (_, signal) => api('performance', {}, signal),
)
const workload = ref('itemcf')
const filter = ref('')
const env = computed(() => data.value?.environment)
const records = computed(() =>
  data.value?.runs.filter((run) => !filter.value || run.group === filter.value),
)
const runtime = computed(() => runtimePlot(data.value.groups))
const scaling = computed(() => scalingPlot(data.value.groups))
const repeats = computed(() => repeatPlot(data.value.groups, data.value.runs, workload.value))
const seconds = (value) => value.toFixed(3)
</script>

<template>
  <div class="pagehead">
    <div>
      <h1>分布式性能</h1>
      <p>固定训练划分上的 ItemCF 与 Binary ALS</p>
    </div>
  </div>
  <LoadState :error="error" :loading="loading" @retry="retry">
    <template v-if="data">
      <div v-if="!data.runs.length" class="pending">
        <span class="status-line"></span>
        <h2>等待多节点实验</h2>
        <p>发布实测报告后，此处将展示资源布局、耗时和相对基准的加速比。</p>
      </div>
      <template v-else-if="data.schema_version === 2">
        <div class="sect">
          <h2>集群架构</h2>
          <span>{{ env.provider }} · {{ data.runs.length }} 次运行</span>
        </div>
        <div class="cluster-topology">
          <div>
            <small>计算 · Spark {{ env.spark }}</small
            ><strong
              >{{ env.spark_masters }} 个 Master → 最多 {{ env.max_workers }} 个 Worker</strong
            ><span>每 Worker 提供 {{ env.worker_cores }} 核 / {{ env.worker_memory_gib }} GiB</span>
          </div>
          <div>
            <small>存储 · Hadoop {{ env.hadoop }}</small
            ><strong>{{ env.namenodes }} 个 NameNode → {{ env.datanodes }} 个 DataNode</strong
            ><span>HDFS 输入和输出均为 {{ env.hdfs_replication }} 副本</span>
          </div>
        </div>
        <p class="context">
          {{ env.ecs_instances }} 台 ECS，各 {{ env.ecs_vcpus }} vCPU / {{ env.ecs_ram_gib }} GiB
          RAM · Python {{ env.python }} · {{ env.shuffle_partitions }} 个 Shuffle 分区
        </p>
        <details class="model-note">
          <summary>固定的算法参数与输出规模</summary>
          <p>
            ItemCF history_cap={{ data.itemcf.history_cap }}，neighbors={{
              data.itemcf.neighbors
            }}
            · {{ fmt(data.output_counts.itemcf_rows) }} 条近邻
          </p>
          <p>
            Binary ALS rank={{ data.als.rank }}，alpha={{ data.als.alpha }}，regParam={{
              data.als.regParam
            }}，maxIter={{ data.als.maxIter }}，seed={{ data.als.seed }}，用户/物品分块
            {{ data.als.numUserBlocks }} / {{ data.als.numItemBlocks }} ·
            {{ fmt(data.output_counts.als_users) }} 个用户因子、{{
              fmt(data.output_counts.als_items)
            }}
            个物品因子
          </p>
        </details>
        <div class="sect">
          <h2>运行耗时与扩展性</h2>
          <span>基准 {{ data.baseline }} · 1 节点 / 1 核</span>
        </div>
        <p class="caption">计时从算法计算到结果写入结束。Spark 启动和最终验数在计时之外。</p>
        <div class="columns">
          <section class="plot-panel">
            <h3>平均耗时（秒）</h3>
            <Chart :option="runtime" label="两种算法的平均耗时" />
          </section>
          <section class="plot-panel">
            <h3>理想与实测加速比</h3>
            <Chart :option="scaling" label="理想与实测加速比曲线" />
            <p class="caption">折线连接 A、B、D。与 B 同为 3 核的 C 组用菱形显示。</p>
          </section>
        </div>
        <div class="table-scroll">
          <table class="performance-table">
            <caption>
              分组指标
            </caption>
            <thead>
              <tr>
                <th scope="col">组别</th>
                <th scope="col">节点 / 总核</th>
                <th scope="col">各节点 Executor 核数</th>
                <th scope="col">重复</th>
                <th scope="col">算法</th>
                <th scope="col">均值 ± 样本标准差（秒）</th>
                <th scope="col">加速比</th>
                <th scope="col">并行效率</th>
                <th scope="col">耗时降幅</th>
              </tr>
            </thead>
            <tbody v-for="group in data.groups" :key="group.group">
              <tr v-for="(result, key) in group.workloads" :key="key">
                <th scope="row">{{ group.group }}</th>
                <td>{{ group.nodes }} / {{ group.cores }}</td>
                <td>{{ group.core_layouts.map((layout) => layout.join(' + ')).join(' / ') }}</td>
                <td>{{ group.repeats }}</td>
                <td>{{ workloads[key] }}</td>
                <td>
                  {{ seconds(result.mean_seconds) }} ± {{ seconds(result.sample_sd_seconds) }}
                </td>
                <td>{{ result.speedup.toFixed(3) }}×</td>
                <td>{{ pct(result.efficiency) }}</td>
                <td>{{ pct(result.time_reduction) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="context">
          B、C 同为 3 核，Executor
          布局和内存分配有差异。比较耗时时需同时考虑这些资源差异和跨节点通信。
        </p>
        <div class="sect">
          <h2>重复运行波动</h2>
          <select v-model="workload" aria-label="波动图算法">
            <option v-for="(name, key) in workloads" :key="key" :value="key">{{ name }}</option>
          </select>
        </div>
        <p class="caption">
          纵轴为耗时（秒）。圆点是单次运行，菱形是组均值。C 组保留全部 6 次测量。
        </p>
        <div class="plot-panel"><Chart :option="repeats" label="每次运行耗时及组均值" /></div>
        <div class="sect">
          <h2>运行记录</h2>
          <label
            >组别<select v-model="filter" aria-label="筛选组别">
              <option value="">全部</option>
              <option v-for="group in data.groups" :key="group.group">{{ group.group }}</option>
            </select></label
          >
        </div>
        <div class="table-scroll">
          <table class="performance-table">
            <thead>
              <tr>
                <th scope="col">组别 / 运行 ID</th>
                <th scope="col">Executor 资源分布</th>
                <th scope="col">ItemCF（秒）</th>
                <th scope="col">ALS（秒）</th>
                <th scope="col">原始记录</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="run in records" :key="run.record.run_id">
                <th scope="row">
                  {{ run.group }} / {{ run.record.run_id
                  }}<small>{{ run.record.application_id }}</small>
                </th>
                <td>
                  <div v-for="(cores, host) in run.worker_cores" :key="host">
                    {{ host }} · {{ cores }} 核
                  </div>
                </td>
                <td>{{ seconds(run.record.itemcf_seconds) }}</td>
                <td>{{ seconds(run.record.als_seconds) }}</td>
                <td>
                  <details>
                    <summary>{{ run.file }}</summary>
                    <small>SHA-256 {{ run.sha256 }}</small>
                    <pre>{{ JSON.stringify(run.record, null, 2) }}</pre>
                  </details>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="caption">
          Worker 核数和内存是供给上限。表中的 Executor 核数按所在节点合计。单个 Executor
          的核数和内存请查 Spark 配置或事件日志。
        </p>
      </template>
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
            <tr v-for="run in data.runs" :key="run.run_id">
              <th>{{ run.task }} / {{ run.dataset }}</th>
              <td>{{ fmt(run.nodes) }}</td>
              <td>{{ fmt(run.seconds) }}</td>
              <td>{{ fmt(run.rows_per_second) }}</td>
              <td>{{ fmt(run.speedup) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </LoadState>
</template>

<style scoped>
.cluster-topology {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 16px;
}
.cluster-topology div {
  display: grid;
  gap: 6px;
  padding: 16px 20px;
  background: var(--surface);
  border-left: 2px solid var(--aqua);
}
.cluster-topology span {
  color: var(--muted);
  font-size: var(--small);
}
.plot-panel h3 {
  margin: 0 0 8px;
}
.performance-table caption {
  text-align: left;
  color: var(--muted);
  padding: 6px 12px;
}
.performance-table summary {
  cursor: pointer;
  color: var(--aqua);
  text-align: left;
}
.performance-table pre {
  max-width: 320px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  text-align: left;
}
</style>
