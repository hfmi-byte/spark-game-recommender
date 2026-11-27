# 从第二阶段冻结候选发布推荐回放

在 **ECS 原实验仓库的根目录**运行。输入包括历史名称补全后的 SQLite、指向 `hdfs://localhost:9000/steam/runs/steam-full-20261125-154905` 的首次全量报告 `run.json`、提交机上的第二阶段报告目录，以及原位置的 HDFS Parquet。保留原实验使用的 Python、Hadoop 和 Spark Standalone 环境设置。清单中的相对路径按原工作目录解析。

## 发布新文件

```bash
set -euo pipefail
export SPARK_MASTER_URL=${SPARK_MASTER_URL:-spark://localhost:7077}
REPORT="$PWD/artifacts/stage2-20261126-201517"
BASE_REPORT=/实际的首次全量实验报告目录/run.json
SOURCE=/实际的历史元数据补全目录/historical.sqlite
test -r "$SOURCE" && test -r "$BASE_REPORT"
mkdir -p artifacts/releases
DEST=$(mktemp -d "$PWD/artifacts/releases/stage2-XXXXXXXX")
NEW="$DEST/release.sqlite"

scripts/spark-submit.sh --config configs/experiment-full.toml publish-stage2 \
  --source "$SOURCE" --study-dir "$REPORT" --base-manifest "$BASE_REPORT" --out "$NEW"
```

`configs/stage2-release.toml` 指定 5 份候选清单、54 行验证集汇总和 3 份单独的测试报告。第二阶段的 Binary ALS 取 rank 32、alpha 10、regParam 0.01、maxIter 10。ItemCF 和 Binary ALS 等权融合，RRF offset 60，保留 30 个候选。冻结 MMR 取 λ=0.6、缺标签相似度 1.0、Top-10。时长 ALS 和 Content 使用各自入选清单的实际参数。第一阶段的热门、ItemCF 榜单、相似游戏、画像、展示名称、覆盖率报告和统计均来自源快照。

发布器从原 `run.json`、split、games、owned 重算 Study 身份，核对快照来源、候选签名、深度、清单之间的输入引用、试验目录中的 `_STUDY` 身份标记、参数与报告划分。本地报告目录和 HDFS 目录可以采用不同的目录名。旧签名是 Parquet 路径、字节数和修改时间的指纹，依赖原始实验目录保持只读。复制或重新物化 Parquet 可能导致校验失败。若提示版本或签名冲突，应核对原始报告和 HDFS 路径。

Spark 只扫描已经物化的候选，按分区送至 Driver。SQLite 写入仍受提交机磁盘吞吐限制，需为新数据库和事务临时文件预留空间。输出在目标目录内构建，事务提交及连接关闭后才创建目标文件。已有目标路径会被拒绝。

## 切换前验收

```bash
sqlite3 -readonly "$NEW" <<'SQL'
SELECT json_extract(payload,'$.version') AS version,
       json_extract(payload,'$.default') AS default_algorithm
FROM sections WHERE id='stage2';
SELECT json_extract(value,'$.split') AS split, count(*) AS trials
FROM sections, json_each(sections.payload)
WHERE sections.id='stage2_metrics' GROUP BY split;
SELECT json_extract(payload,'$.coverage.after.owned_games.name') AS named,
       json_extract(payload,'$.coverage.after.owned_games.denominator') AS owned_games
FROM sections WHERE id='display';
SQL

GAME_RECOMMENDER_RELEASE="$NEW" python -m uvicorn game_recommender.api.app:app \
  --host 127.0.0.1 --port 8001
```

另开终端核对历史用户的冻结榜单和可调重排。用户 ID 从当前快照读取。

```bash
API=http://127.0.0.1:8001/api
USER_ID=$(curl -fsS "$API/users?limit=1" | python -c 'import json,sys; print(json.load(sys.stdin)[0])')
curl -fsSG "$API/recommendations" --data-urlencode "user_id=$USER_ID"
curl -fsSG "$API/recommendations" --data-urlencode "user_id=$USER_ID" \
  -d algorithm=mmr -d diversify=true -d relevance=0.3
```

应看到 54 组 validation、3 组 test，拥有游戏名称的分子与分母相等。默认榜单以候选 Parquet 中的名次返回，至多 10 款。`algorithm=hybrid` 读取双路 RRF。`diversify=true` 在所选原始候选池重排；当请求与冻结 λ 和深度匹配时直接读取已存名次。其他调节从上游 RRF 池开始，使用原始历史标签和同一缺标签策略。未知用户回退到热门列表。接口的 `context=offline_holdout` 表示离线留出评价回放，游戏可能已在用户库中。

## 上线与回滚

构建前端并将新的 dist 部署到既有静态站点。将现有 API 服务配置的 `GAME_RECOMMENDER_RELEASE` 设为 `NEW` 的绝对路径并重启该服务。记录原配置中的 SQLite 路径与前端版本。进入“算法实验”，切换阶段与划分，在第二阶段验证集查看 ALS、Content、融合消融、MMR 多样性指标，在测试集查看三组冻结结果。

```bash
npm --prefix frontend ci
npm --prefix frontend run build
```

回滚时将服务的 `GAME_RECOMMENDER_RELEASE` 恢复为原快照的绝对路径并重启。新版前端可读取第一阶段快照，此时默认回到原混合推荐。HDFS 和 Driver 报告目录在发布期间均只读。
