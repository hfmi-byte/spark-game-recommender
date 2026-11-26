# ECS 展示元数据补全

本流程读取首次全量实验使用的原始拥有记录和已经发布的 SQLite，在新目录生成展示快照。名称导出读取 HDFS，后续展示快照更新在提交机本地执行。无需重新划分数据、训练模型或评价。请预留容纳一份完整 SQLite 副本和名称索引的空间。

## 1. 从历史拥有记录导出名称索引

在仓库根目录激活已部署的 Python 环境，沿用 ECS 已验证的 Spark Standalone、Hadoop 配置与提交脚本。将 SOURCE 设置为**实际发布文件的本地绝对路径**。本项目的 HDFS 运行目录存放候选 Parquet，Driver 报告目录存放 release.sqlite。

```bash
set -euo pipefail
SOURCE=/实际的首次全量实验报告目录/release.sqlite
ITEMS=hdfs://localhost:9000/steam/raw/items
OWNED=hdfs://localhost:9000/steam/processed/release-01/owned
test -f "$SOURCE"
mkdir -p artifacts/display
WORK=$(mktemp -d "$PWD/artifacts/display/release-XXXXXXXX")
INDEX="hdfs://localhost:9000/steam/display/$(basename "$WORK")/item_names"
export SPARK_MASTER_URL=${SPARK_MASTER_URL:-spark://localhost:7077}

scripts/spark-submit.sh --config configs/experiment-full.toml item-names \
  --items "$ITEMS" --owned "$OWNED" --output "$INDEX"
hdfs dfs -cat "$INDEX/part-*.json" > "$WORK/names.jsonl"
hdfs dfs -ls -R "$ITEMS" > "$WORK/raw-files.txt"
hdfs dfs -ls -R "$OWNED" > "$WORK/owned-files.txt"
```

若同一版本的预处理目录已有完整的 `item_names/`，可直接合并其 JSON 分片。新导出默认拒绝写入已有索引目录。重试时使用新的 `WORK` 和 `INDEX`，可以保留失败作业的现场。

**输入与验数。** `--owned` 应指向与原始 items 同一批次、每个用户与游戏组合只有一行的完整 owned 表，包含零时长记录。名称投票只读取原始 items。对同一 AppID 和同一规范化拼写，每个不同用户计一票；解码 HTML 实体、合并空白后排除空名称。输出保留全部别名，按票数降序、名称升序排序。每款游戏的 owners 和 positive 取自 owned，分别为行数和时长大于零的行数。没有名称票的游戏也会输出。对首次全量发布，可在生成 SQLite 前运行下列核对，三个预期数字来自该次发布的统计。

```bash
python - "$WORK/names.jsonl" <<'PYTHON'
import json
import sys

games = owners = positive = 0
with open(sys.argv[1], encoding="utf-8") as rows:
    for line in rows:
        row = json.loads(line)
        games += 1
        owners += row["owners"]
        positive += row["positive"]
print(f"games={games} owners={owners} positive={positive}")
if (games, owners, positive) != (10978, 5094082, 3246352):
    sys.exit("请核对原始数据、owned 与首次全量发布的版本")
PYTHON
```

**执行计划与磁盘开销。** 旧版本在本地物理计划中有两次原始文本扫描。名称分支的 `Generate explode(record.items)` 保留了父记录，过滤和投影各执行一次名称 `BatchEvalPython`。含有大量游戏的用户可能让 Python UDF 等待队列为每个子项暂存整份游戏数组，与 ECS 日志中的 `DiskRowQueue.add` 溢写位置吻合。新版本通过 RDD `mapPartitions` 在同一个 Python worker 内逐行解析 JSON 或历史 Python 字典，展开并规范化名称。使用 `--owned` 时，Python 仅输出 `user_id, game_id, name`，Spark 从 Parquet 仅读取 `game_id, playtime_minutes`。旧命令仍可省略 `--owned`，此时名称和拥有统计共享缓存的扁平行，并额外按用户和游戏去重时长。缓存可能占用本地磁盘，已有 owned 时优先复用。

解析工作随输入字节和嵌套条目数增长，单条用户记录仍需能放入 worker 内存。精确投票仍有 Shuffle：Spark 先按游戏、名称、用户去重，再合并局部计数。游戏维度的最终排序只收集该游戏的不同拼写，热点游戏拥有者多时仍会产生较多去重数据，异常多的别名会增大单键内存。ECS 配置使用 64 个初始 SQL Shuffle 分区；输入读取并行度还受文件切分影响，单个 gzip 文件无法切分。验收时可在 Spark UI 对照输入阶段各 task 的记录数、耗时，以及聚合阶段的 Shuffle Read/Write、Disk Spill 和失败次数。

本地压力回归使用 6 个合成输入分片、1,024 名用户和 1,051,027 条去重拥有记录，覆盖具有 3,475 款不同游戏的长历史、跨文件重复投票、热门游戏别名平票和空白名称。可用 `python -m pytest -q tests/test_spark_pipeline.py -k item_name` 复跑名称相关测试。在 Spark 4.0.5 的 `local[2]` 下，使用 `experiment-full.toml` 和 `--owned` 的提交脚本导出 3,475 个游戏，事件日志记录 10 次成功 task 尝试、0 次失败、Task Metrics 中 Disk Bytes Spilled 合计 0。该计数只涵盖 Spark 上报的任务溢写。全量作业的实际耗时与磁盘用量需在 ECS 上记录。

## 2. 独立生成仅使用历史资料的展示快照

```bash
python -m game_recommender.display --source "$SOURCE" --names "$WORK/names.jsonl" \
  --out "$WORK/historical.sqlite" > "$WORK/historical-coverage.json"
```

显示名称优先级依次为历史游戏目录、拥有记录中的 item_name、离线采集的 Steam 商店名称。AppID 72850 的结果由输入数据决定。核对时可查询所选名称、来源及别名票数。

```bash
sqlite3 -header -column "$WORK/historical.sqlite" \
  "SELECT id,title,title_source,aliases FROM display_games WHERE id='72850';"
```

## 3. 可选的 Steam 商店补全

只需要历史名称时，可直接部署上一步的快照。需要当前商店资料时，在可访问 Steam 的 ECS 提交机上批量执行以下命令。每批按正向交互数优先查询有效 AppID，针对历史目录中缺名称或类型的条目，串行调用英语、美国地区的 appdetails。每个请求间隔至少 2 秒，429 和临时错误按退避策略重试；429 响应中的 Retry-After 优先。成功响应会核对返回的 AppID。返回不可用时保留状态；连续临时故障耗尽重试会停止本批，已写入的缓存可用于续跑。

```bash
CACHE="$WORK/store-cache"
python -m game_recommender.steam_store --source "$SOURCE" --names "$WORK/names.jsonl" \
  --cache "$CACHE" --limit 100 --interval 2 --retries 3
# 如需查询下一批，重复上一命令，复用同一个 CACHE。
python -m game_recommender.display --source "$SOURCE" --names "$WORK/names.jsonl" \
  --cache "$CACHE" --out "$WORK/with-store.sqlite" > "$WORK/store-coverage.json"
```

每个缓存文件保存 AppID、请求 URL、采集时间、来源、状态及提取的资料。同一缓存目录跳过已记录的成功和不可用项，刷新时另建缓存目录。类型可由商店补全；appdetails 的 genres 是商店分类，不计入历史用户标签。历史名称与当前商店资料分别保留，浏览器的 CDN 封面反映当前素材。合成模式不执行商店查询或发起封面请求。

## 4. 核对覆盖率及切换

报告对 before 与 after 使用相同统计总体。每项均提供分子、分母及比例。

| 统计总体 | 分母 | 分子口径 |
| --- | --- | --- |
| owned_games | 去重拥有记录中的不同游戏 ID 数，包含零时长游戏 | 分别统计有非空名称、有元数据记录、有非空历史标签的游戏数 |
| positive_interactions | 去重后时长大于零的用户—游戏对数 | 按每款游戏的正向交互条数累计上述三项 |

仅从 item_name 找到名称会提高名称覆盖率。元数据覆盖率要求匹配历史游戏目录或成功获取该 AppID 的商店记录。标签覆盖率要求历史 tags 非空。原始正向交互元数据关联率 87.30% 属于历史训练数据质量。全量补全后的结果以 ECS 导出的 JSON 为准。

更新程序核验拥有记录数、游戏数、正向交互数和原始元数据匹配数。SQLite 通过只读连接备份到新文件，展示资料写入独立的 display_games 表和 display 汇总。原有 games、候选、模型结果、评价指标和原始质量统计保留。新文件完成后才发布到指定路径，已有路径会被拒绝。API 在本地快照查询标题和类别，在线 MMR 沿用原始标签。新快照预计算全部用户的游玩数量区间；旧快照通过画像重建区间，包含零游玩用户和 1280 款以上的长尾。

```bash
export GAME_RECOMMENDER_RELEASE="$WORK/historical.sqlite"  # 或 "$WORK/with-store.sqlite"
python -m uvicorn game_recommender.api.app:app --host 127.0.0.1 --port 8001
# 另一终端核对
curl -fsS http://127.0.0.1:8001/api/games/72850
curl -fsS http://127.0.0.1:8001/api/statistics
```

核对后，在原 API 服务配置中将 GAME_RECOMMENDER_RELEASE 指向所选新文件并重启，确保服务运行用户有读取权限。前端按原流程执行 `npm --prefix frontend ci` 和 `npm --prefix frontend run build`，部署新的 dist。回滚时将 API 配置指回首次快照。

## 合成回放

使用 30 个拥有记录游戏、256 条正向交互的合成快照，为缺目录的一款合成游戏补入原始行为名称，未调用外部商店。按游戏计名称由 28/30 变为 29/30，元数据与标签均保持 28/30。按正向交互计名称由 224/256 变为 256/256，元数据与标签均保持 224/256。此回放用于检查名称补全和统计口径。

生产构建通过 Playwright/Chromium 的五页验收，覆盖 1440×900、1920×1080 和 390×844。另以拦截图片请求验证无标题 AppID 72850 会尝试加载封面，失败后回到固定尺寸占位。[合成快照总览截图](screens/display-overview.png)
