# Wikidata 采集与展示元数据补全

本批实验以 Steam 历史目录的缺失游戏为总体。项目已有统计为 10,978 款拥有记录游戏，其中 1,786 款缺少历史目录匹配。正式采集以前 100 个有效 AppID 为首批样本，按全量正向交互数降序排序，同分按数值 AppID 升序。正向交互来自已清洗 owned 数据中的正时长记录。采集前用名称索引对照正式快照的游戏数、拥有数、正向交互数和历史匹配数。带历史拥有名称的游戏仍可能缺少目录元数据，因此可入选。此分层取样优先覆盖活跃游戏，匹配率用于描述这批游戏。

## 数据来源与采集设计

- Wikidata Query Service 用 `VALUES` 批量传入 AppID，按 [P1733](https://www.wikidata.org/wiki/Property:P1733) 精确匹配。字段包括 QID、英文名称、英文类型 [P136](https://www.wikidata.org/wiki/Property:P136)、英文开发商 [P178](https://www.wikidata.org/wiki/Property:P178) 和发行日期 [P577](https://www.wikidata.org/wiki/Property:P577)。日期保留日级或更精确的最佳等级陈述，显示层保留多条有效日期。
- 同一 AppID 的相同 QID 可返回多行，合并后仍计一个实体。多个 QID 标记为 `ambiguous`，结构化结果只保留这些 QID。其他状态是 `matched`、`no_match`、`failed` 和尚待查询的 `pending`。语言标签、低精度日期及实际覆盖率受 Wikidata 数据完整度影响。
- 每批默认 20 个，串行请求，每次请求之间默认等至少 5 秒，超时时间为 30 秒。429、5xx 和暂时性连接或响应异常可有限重试，默认额外两次。服务器给出的 `Retry-After` 优先于较短的退避间隔，续跑也沿用该时间。持续失败或永久性 HTTP 错误会停止该次采集。使用可联系的项目 User-Agent。 [WDQS 服务说明](https://www.wikidata.org/wiki/Wikidata:SPARQL_query_service/Wikidata_Query_Service/User_Manual) · [Wikimedia User-Agent 规则](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy)
- 每次完成的请求原子写入 `capture/attempts/000001.json` 等文件，包含查询、端点、时间、HTTP 状态、响应正文和耗时。结构化结果在 `results.jsonl`，每个目标一行，可通过 attempt 字段回溯证据；`selection.json` 固定目标及排序依据。JSON 和 CSV 报告中，`requests` 为日志中累计完成的 HTTP 尝试数，`requests_this_run` 为本次新增尝试数，`http_seconds` 为请求、读取和解析耗时之和。日志另记下次允许请求的时间。进程若在写入请求日志前被终止，续跑可重新请求该未记录批次。
- Wikidata 的结构化数据以 CC0 提供。每个展示详情保留到 Wikidata QID 的链接。标签和类型可能随数据更新而变化，复查时使用同一批日志、日期、AppID 集合和代码版本。 [Wikidata 许可](https://www.wikidata.org/wiki/Wikidata:Licensing)

## ECS 步骤

在仓库根目录激活已有 Python 环境，沿用已验证的 Spark Standalone 和 Hadoop 配置。将 `SOURCE` 设为当前线上含集群性能报告的正式快照，`NAMES` 设为同一数据批次的名称索引。可从已有 HDFS item_names 分片导出该索引，或依照展示元数据指南用原始 items 和已清洗 owned 生成。 [历史名称索引导出](display-metadata.md#1-从历史拥有记录导出名称索引)

```bash
set -euo pipefail
SOURCE=/当前线上使用的含性能报告的快照/release.sqlite
NAMES=/同批次已有的名称索引/names.jsonl
BASE=hdfs://localhost:9000/steam/processed/release-01
test -r "$SOURCE"
test -r "$NAMES"
mkdir -p artifacts/wikidata
WORK=$(mktemp -d "$PWD/artifacts/wikidata/campaign-XXXXXXXX")
export SPARK_MASTER_URL=${SPARK_MASTER_URL:-spark://localhost:7077}

python -m game_recommender.wikidata --source "$SOURCE" --names "$NAMES" \
  --out "$WORK/capture" \
  --user-agent 'Youpu-Wikidata-Course/1.0 (https://github.com/hfmi-byte/spark-game-recommender)'
```

若命令返回 2，先检查 `$WORK/capture/collection.json` 和最后一份请求日志。临时故障恢复后，使用原 `WORK` 和同一命令继续，已有的成功、无匹配及歧义记录会直接复用。采集完成后上传 JSONL。若需要评估部分结果，可先归档当前报告，再在独立目录中处理；失败和待查询仍会计入最终报告。

```bash
HDFS="hdfs://localhost:9000/steam/display/wikidata/$(basename "$WORK")"
hdfs dfs -mkdir -p "$HDFS"
hdfs dfs -put "$WORK/capture/results.jsonl" "$HDFS/collected.jsonl"

scripts/spark-submit.sh --config configs/experiment-full.toml preprocess-wikidata \
  --records "$HDFS/collected.jsonl" --processed "$BASE" \
  --output "$HDFS/normalized" --report "$WORK/spark"

NEW="$WORK/release.sqlite"
python -m game_recommender.wikidata_release \
  --source "$SOURCE" --names "$NAMES" --collection "$WORK/capture/collection.json" \
  --spark-report "$WORK/spark" --report "$WORK/report" --out "$NEW"
```

Spark 读取定长模式的 JSONL，规范化空值、空白、类型和日期。按 AppID 汇总 QID，合并重复字段并隔离冲突。拥有表按 AppID 聚合用户—游戏对，再与历史目录去重 ID 关联，用于校验目标与全量口径。计算的主要 Shuffle 来自拥有表分组；历史目录的 ID 用广播关联。HDFS 输出为 `normalized/candidates` Parquet 和 `normalized/audit` JSON 记录。本地报告只携带至多 100 条候选，供 SQLite 发布核对；HDFS 输入及处理输出的路径也可用于本地 Spark 回放。

SQLite 发布采用只读备份，核对目标 AppID、状态计数、候选的正向与拥有计数和全量审计。新快照追加 Wikidata 展示表及报告段。已有的历史名称、类型和 Steam 商店补全字段优先，Wikidata 字段用于填补空白。Wikidata 类型作为展示类型，历史用户标签仍使用原目录标签。

## 报告口径与验收

`capture/collection.json` / CSV 提供目标数、实际请求数、HTTP 总耗时和每种状态计数。`report/enrichment.json` / CSV 还包含如下指标及相应分子、分母。

| 指标 | 口径 |
| --- | --- |
| 新增有效元数据游戏数 | 此前无历史目录或成功商店元数据，且实际新增至少一个描述字段的游戏 |
| 新增字段数量 | 按游戏与字段计数，每个游戏的多值类型、日期和开发商分别各计一项 |
| 游戏元数据覆盖率 | 有元数据的拥有游戏数 ÷ 全部不同拥有游戏 ID 数，含零时长游戏 |
| 正向交互元数据关联率 | 有元数据游戏对应的正向用户—游戏对数 ÷ 全部正向用户—游戏对数 |
| 历史训练目录口径 | `training_catalog` 仅根据历史目录计算；`display.before` 和 `display.after` 展示当前快照基准和补全后结果 |

拥有名称或 QID 单独存在时，不计为新增有效元数据。标签覆盖率仍用历史标签计算。空结果或低匹配率由报告如实呈现。

可在切换前用只读 SQL 核对展示证据、二期报告和性能记录数。在预览环境启动新版 API 和静态站点，使用原 SSH 隧道打开游戏详情。

```bash
sqlite3 -readonly "$NEW" <<'SQL'
SELECT id, qid, title, genres, release_dates, developers FROM wikidata_games LIMIT 10;
SELECT id, CASE id WHEN 'cluster_performance' THEN json_array_length(payload,'$.runs')
                   ELSE json_array_length(payload) END AS records
FROM sections WHERE id IN ('stage2_metrics','cluster_performance');
SQL

export GAME_RECOMMENDER_RELEASE="$NEW"
python -m uvicorn game_recommender.api.app:app --host 127.0.0.1 --port 8016
```

在 ECS 另一个终端启动前端预览，再从本机转发预览端口。

```bash
# ECS
npm --prefix frontend ci
npm --prefix frontend run build
VITE_API_PROXY=http://127.0.0.1:8016 npm --prefix frontend run preview -- --host 127.0.0.1 --port 4176
# 本机
ssh -N -L 4176:127.0.0.1:4176 ECS主机别名
```

核实二期 57 条评价与 15 条性能记录、典型 AppID 的来源链接以及元数据覆盖报告。若报告有可发布的匹配，可将其 AppID 传入浏览器检查，例如运行 `UI_URL=http://127.0.0.1:4176 WIKIDATA_APPID=实际匹配的ID node frontend/tests/wikidata.mjs`。完成后使生产 API 指向 `NEW`，部署本 PR 的前端产物。回滚时将环境变量恢复为 `SOURCE`，重启 API 并将静态文件恢复到原部署目录。原始和新快照分别保留。 [SSH 隧道预览步骤](product-workbench.md#ecs-预览切换与回滚)

本地测试使用 Mock HTTP 和合成 SQLite、Parquet。真实采集量、匹配率和覆盖率由 ECS 上生成的报告提供。
