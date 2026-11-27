# 双节点 Spark 性能报告

华为云两台 ECS 各有 4 vCPU 和 16 GiB RAM。HDFS 使用 1 个 NameNode 和 2 个 DataNode，输入和实验输出均以双副本存储。Spark Standalone 有 1 个 Master，每次试验使用最多 2 个 Worker。每个 Worker 为 Spark 提供 3 核和 8 GiB 内存。软件版本为 Hadoop 3.5.0、Spark 4.0.2、Python 3.12.3，Shuffle 分区数为 64。

各次运行共享同一训练划分。ItemCF 使用 `history_cap=50` 和 `neighbors=50`。Binary ALS 使用 rank 32、alpha 10、regParam 0.01、maxIter 10、seed 42，用户和物品各 8 个分块。环境和算法参数来自 [实验配置](../configs/cluster-performance.toml)，每次运行的资源分布、耗时与输出规模来自原始 JSON。

| 组别 | 参与 Worker 节点 | Executor 总核数 | 重复次数 |
| --- | ---: | ---: | ---: |
| A | 1 | 1 | 3 |
| B | 1 | 3 | 3 |
| C | 2 | 3 | 6 |
| D | 2 | 6 | 3 |

A 是单核基准。B 的 3 核集中在一个节点，C 的 3 核分布在两个节点。B 和 C 的 Executor 布局及内存分配均不同，隔离跨节点通信影响需要额外的控制变量实验。JSON 的 `distribution` 按主机汇总 Executor 核数。单个 Executor 的核数和内存应查 Spark 提交参数、配置或事件日志。每个 Worker 的 8 GiB 是资源上限。

## 在 ECS 导入并发布

进入已合并或已取出 PR #6 的源码目录，激活部署用 Python 环境，从仓库根目录运行。路径指向已有的发布快照和 15 份原始运行 JSON。

```bash
set -euo pipefail
ROOT=/opt/projects/spark-game-recommender
SOURCE="$ROOT/artifacts/releases/stage2-eepFhvYd/release.sqlite"
RECORDS="$ROOT/artifacts/benchmarks"
test -r "$SOURCE"
test -d "$RECORDS"
DEST=$(mktemp -d "$ROOT/artifacts/releases/stage2-performance-XXXXXXXX")
NEW="$DEST/release.sqlite"

PYTHONPATH="$PWD/src" python -m game_recommender.performance \
  --source "$SOURCE" --records "$RECORDS" \
  --config configs/cluster-performance.toml --out "$NEW"
```

导入器检查 A 至 D 的次数为 3、3、6、3，`run_id` 和 `application_id` 各自唯一。每份 JSON 的 `nodes`、`cores` 必须与主机核数映射一致，单个 Worker 的分配须符合资源上限。ItemCF 近邻数、ALS 用户因子数和物品因子数逐次核对为 372,627、68,403 和 10,041。耗时必须为有限正数。校验通过后，在 SQLite 备份副本中加入性能段，保留原始 JSON 对象、文件名和原文件的 SHA-256。新文件提交完成后才出现在目标路径，已存在的目标路径会被拒绝。导入过程仅需要 Python 和 SQLite。

可在切换前检查新快照的指标、原始记录数和第二阶段实验段。以下命令要求本机安装 SQLite CLI。

```bash
sqlite3 -readonly "$NEW" <<'SQL'
SELECT json_array_length(json_extract(payload,'$.runs')) AS performance_runs
  FROM sections WHERE id='cluster_performance';
SELECT json_extract(value,'$.group') AS group_id,
       json_extract(value,'$.repeats') AS runs,
       round(json_extract(value,'$.workloads.itemcf.mean_seconds'),3) AS itemcf_mean,
       round(json_extract(value,'$.workloads.als.mean_seconds'),3) AS als_mean,
       round(json_extract(value,'$.workloads.itemcf.sample_sd_seconds'),3) AS itemcf_sd,
       round(json_extract(value,'$.workloads.als.sample_sd_seconds'),3) AS als_sd
  FROM sections, json_each(sections.payload,'$.groups') WHERE sections.id='cluster_performance';
SELECT json_extract(value,'$.split') AS split,count(*) AS trials
  FROM sections,json_each(sections.payload) WHERE sections.id='stage2_metrics' GROUP BY split;
SQL
```

预览时同时使用此 PR 的 API 和新构建的前端，将 `GAME_RECOMMENDER_RELEASE` 指向 `$NEW`，沿用 [ECS 预览与回滚步骤](product-workbench.md#ecs-预览切换与回滚)。通过现有 SSH 隧道打开性能页，检查全部 15 次运行和 C 组筛选后的 6 条记录，并核对第二阶段 54 组验证和 3 组测试。可对预览地址执行以下浏览器回归。

```bash
UI_URL=http://127.0.0.1:4176 node frontend/tests/performance.mjs
```

切换生产 API 时记录原 SQLite 路径。回滚时将 `GAME_RECOMMENDER_RELEASE` 恢复为 `$SOURCE` 并重启 API。

## 计时与计算口径

计时覆盖算法计算及结果写入。Spark 启动和最终验数在计时之外。所有指标由导入时读取的原始耗时计算，页面仅在显示时四舍五入。

| 指标 | 公式 |
| --- | --- |
| 平均耗时 | 组内全部耗时的算术均值 |
| 样本标准差 | 对组内耗时使用分母为 n−1 的样本标准差 |
| 加速比 | 同算法 A 组均值 ÷ 当前组均值 |
| 理想加速比 | 当前组总核数 ÷ A 组总核数 |
| 并行效率 | 加速比 ÷ 理想加速比 |
| 耗时降幅 | 1 − 当前组均值 ÷ A 组均值 |

吞吐量需要计时范围内的准确输入行数，近邻数和因子数用于验数。Shuffle 实测量待从事件日志提取。页面展示的 64 是分区配置。

`GET /api/performance` 的 v2 响应读取 `sections.cluster_performance`，包含环境、算法配置、分组指标、各节点核数分布和带文件指纹的完整运行记录。旧快照继续返回原 v1 响应。性能表的重复次数表示该组参与计算的原始 JSON 数量。

[本地合成记录截图](screens/product/performance-campaign.png)
