# ECS 展示元数据补全

本流程读取首次全量实验使用的原始拥有记录和已经发布的 SQLite，在新目录生成展示快照。独立命令只需要 Spark 扫描原始拥有记录一次任务，以及提交机本地 SQLite 文件的读取权限。无需重新划分数据、训练模型或评价。请预留容纳一份完整 SQLite 副本和名称索引的空间。

## 1. 从历史拥有记录导出名称索引

在仓库根目录激活已部署的 Python 环境，沿用 ECS 已验证的 Spark Standalone、Hadoop 配置与提交脚本。将 SOURCE 设置为**实际发布文件的本地绝对路径**。本项目的 HDFS 运行目录存放候选 Parquet，Driver 报告目录存放 release.sqlite。

```bash
set -euo pipefail
SOURCE=/实际的首次全量实验报告目录/release.sqlite
ITEMS=hdfs://localhost:9000/steam/raw/australian_users_items.json.gz
test -f "$SOURCE"
mkdir -p artifacts/display
WORK=$(mktemp -d "$PWD/artifacts/display/release-XXXXXXXX")
INDEX="hdfs://localhost:9000/steam/display/$(basename "$WORK")/item_names"
export SPARK_MASTER_URL=${SPARK_MASTER_URL:-spark://localhost:7077}

scripts/spark-submit.sh --config configs/experiment-full.toml item-names \
  --items "$ITEMS" --output "$INDEX"
hdfs dfs -cat "$INDEX/part-*.json" > "$WORK/names.jsonl"
hdfs dfs -checksum "$ITEMS" > "$WORK/raw-checksum.txt"
```

对于新版 preprocess 已生成的 `item_names/`，可直接合并其中的 JSON 分片。每条输入记录含用户 ID 和嵌套的 items 数组。对同一 item_id、同一拼写，每个用户最多投一票，票数相同按规范化名称的字典序选取。索引保存所有非空别名及各自的用户数。用户、游戏去重和正向时长判定与历史清洗流程一致。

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
