# 第二阶段验证集实验

首次全量实验在用户的华为云 ECS 上运行，种子 42，正向交互 3,246,352 条，评价用户 59,747 人。用户报告耗时 20 分 58 秒，验证集上 ItemCF 的 Recall@10 为 0.232798、NDCG@10 为 0.140953，原 Content 分别为 0.034094、0.018310。这些数值属于第一阶段。第二阶段仓库测试使用合成数据。

## 先固定实验基准

从同一提交机、同一仓库根目录执行。沿用部署时已验证的 Standalone master、Python、Hadoop 和执行器配置。BASE_REPORT 必须指向首次全量实验在 Driver 本地生成的 run.json。命令从该清单读取 processed 路径，无需重建训练数据。

```bash
export SPARK_MASTER_URL=${SPARK_MASTER_URL:-spark://localhost:7077}
# 沿用 ECS 已验证的 SPARK_PROPERTIES_FILE 和事件日志 URI。
BASE=hdfs://localhost:9000/steam/runs/steam-full-20261125-154905
BASE_REPORT=/实际报告目录/run.json
TAG=$(date +%Y%m%d-%H%M%S)
ROOT=hdfs://localhost:9000/steam/runs/stage2-$TAG
REPORT=$PWD/artifacts/stage2-$TAG
CFG=configs/experiment-full.toml

study() {
  local id=$1
  shift
  scripts/spark-submit.sh --config "$CFG" study "$@" \
    --base-manifest "$BASE_REPORT" --base-run "$BASE" \
    --spark-output "$ROOT/$id" --report "$REPORT/$id"
}
study baseline-content evaluate --input content
study baseline-itemcf evaluate --input itemcf
```

每次调用使用一个新 id；失败后使用另一个 id 保留诊断现场。study 从基准 split Parquet 中读取训练分区及本次需要的留出分区，所有拟合只使用训练交互。候选用户取自原拥有表，候选游戏取自训练目录。study 始终跳过画像重建与 SQLite 发布。原 experiment 命令仍按默认流程发布，增加 `--skip-publish` 可执行完整双划分实验并跳过发布。调参请使用 study。

## Content 诊断与实验

现有实现把 genre 和 tag 分开命名，使用二值 TF、平滑 IDF、L2 归一化与倒排余弦，截取每个种子的前 N 个近邻并将相似度相加。高频词上限可能移除有辨识力的常见标签，统一历史权重可能过度强调偶尔游玩的类别，种子近邻总分不均也可能使某些游戏主导候选。低 Recall 与高 Coverage 本身无法区分这些解释。

```bash
study content-grid content-search --term-caps 250 500 1000
# 独立运行一个组合，并复用与之匹配的近邻文件
study content-confirm content --normalize --history-weight playtime \
  --reuse-neighbors "$REPORT/content-grid/neighbors-content-500-50.json"
```

每个 cap 计算或复用一次近邻，运行二值与 log1p(分钟) 权重、启用与关闭归一化的四种组合。归一化按每个种子保留的正余弦分数总和分配该种子的投票质量。关闭归一化、二值权重、原 cap 对应基线。词频为 d 的倒排代价约为 d²，cap 以上的词被排除。增大 cap 前观察 Shuffle 写入和溢写。固定训练目录、近邻数和候选深度，同时比较 NDCG、Recall、短列表率与 Coverage。

## 分阶段 ALS

```bash
study binary als_binary-search
study duration als_weighted-search
BINARY="$REPORT/binary/$(cat "$REPORT/binary/selected.txt")"
DURATION="$REPORT/duration/$(cat "$REPORT/duration/selected.txt")"
```

两种反馈分别搜索。每种先比较 rank 8、16、32，再在选中的 rank 上比较 alpha 10、20、40，随后比较 regParam 0.01、0.1 以及 maxIter 5、10。其余参数来自 CFG，按验证集 NDCG 优先、Recall 次优先，完全并列保留该阶段首先列出的值。每种反馈共 10 次训练。该方法可能错过参数之间的交互。只需单个配置时运行 `study my-als als_binary`，通过 CFG 选择对应 TOML。独立算法还包括 popularity、itemcf、content 和 als_weighted。

## 融合、重排与封存

```bash
# 所有候选默认取自同一个基准运行，可显式指定已验证的替代来源。
study ablations rrf-search --candidate "als_binary=$BINARY"
study weighted-fusion rrf --weights itemcf=1,als_weighted=1 \
  --candidate "als_weighted=$DURATION"
```

rrf-search 固定 ItemCF 和二值 ALS，比较二路、加热门、加内容、四路（Content 权重 0、0.25、0.5、1）。热门权重 0.7，其余默认为 1；四路零 Content 与加热门组成等价对照。仅加载正权重来源，缺文件时失败。可另外传 `--candidate content=.../content-500-playtime-1.json` 替换内容路。每个 trial 的行含参数、输出候选条数、计算至 Parquet 落盘的耗时及指标。compute_seconds 含输入检查、首次需要的近邻构建或 ALS 拟合，各 trial 的复用条件应随报告说明。

```bash
# 用这组验证指标选定融合候选，以下以首个二路组合演示。
FUSION="$REPORT/ablations/rrf-0.json"
for l in 0.3 0.6 0.9; do
  for penalty in 0 0.5 1; do
    study "mmr-$l-$penalty" mmr --input "$FUSION" --lambda "$l" --missing-similarity "$penalty"
  done
done
python scripts/summarize_studies.py "$REPORT"/*/metrics.json --out "$REPORT/summary"
# 审阅验证指标，冻结被选 trial 的 JSON。下行路径仅为调用示例。
FROZEN="$REPORT/mmr-0.6-0.5/mmr.json"
study frozen-test final --input "$FROZEN"
```

建议在实验前确定选择标准，例如先满足所需标签覆盖率与有效对比例，再按 NDCG、Recall 选择。汇总只接受同一基准、同一 K 的验证集行。final 读取已生成的验证 trial 清单和候选，只评价测试分区。单独复评验证集可执行 `study check evaluate --input "$FUSION"`。每组保留 metrics.csv、metrics.json；候选清单关联配置、来源和 Parquet 文件签名。旧 run.json 原来没有内容哈希，首次导入依赖原始目录保持只读；路径、文件长度及修改时间指纹能够检测后续常见的误替换，无法证明旧文件的历史来源。HDFS 基准目录与新的实验目录应为同级独立路径。

## 缺标签的解释

原 MMR 把缺标签的相似度设为 0，因此未知内容可能更容易入选。原 ILD 同时排除未知标签对，分母变化可能影响观测值。新增的 missing_similarity 在任意一端缺标签时取常数，0 为原策略，0.5 为中性假设，1 为保守惩罚。这些取值需要验证，不能推断未知游戏的真实相似度。

| 字段 | 分母与含义 |
| --- | --- |
| metadata_rate / tag_rate | 实际返回的 Top-K 推荐条目中，可关联元数据 / 有非空标签的比例 |
| valid_pair_rate | 在全部实际返回的列表内游戏对中，两端均有标签的比例 |
| ild_complete_lists / ild_partial_lists | 分别在全标签、部分缺标签的列表中，先按有效对算用户均值，再取用户均值。至少需要一个有效对 |
| ild_lower_bound | 将未知对距离计为 0，每个至少有两项的列表按全部游戏对归一化后做宏平均 |
| ild_users / ild_pairs | 对原 ILD 有贡献的用户数 / 两端有标签的游戏对数 |

没有可用分母时相应指标为 null。对不同 lambda 同时报告原 ILD、分层统计、下界、覆盖率和相关性，再判断标签缺失是否影响结论。

## 新数据版本从划分开始

首次全量目录可直接导入。对另一个已预处理的数据版本，可以只生成 split 和 run.json，随即运行独立算法。下列示例中的 PROCESSED 应指向该版本的预处理目录。

```bash
BASE="$ROOT/base-split"
BASE_REPORT="$REPORT/base-split/run.json"
scripts/spark-submit.sh --config "$CFG" prepare-study --mode steam \
  --processed "$PROCESSED" --spark-output "$BASE" --report "$REPORT/base-split"
study single-itemcf itemcf
study single-als als_binary
study two-route rrf --weights itemcf=1,als_binary=1 \
  --candidate "itemcf=$REPORT/single-itemcf/itemcf.json" \
  --candidate "als_binary=$REPORT/single-als/als_binary.json"
```

仅有 split 的基准会按需建立近邻。没有预先生成的算法候选必须通过 `--candidate` 传入相应 trial 清单。

需要单独计时或先物化候选时，对单算法、rrf 或 mmr 添加 `--no-evaluate`。结果会标记为 unscored，后续运行 `study score evaluate --input /候选清单.json` 可生成验证指标和 evaluation.json。只有通过验证的清单才能交给 final。

## 本地验收记录

在 32 名合成用户的已物化运行上，实际完成 12 个 Content 组合、两种 ALS 各 10 次训练和 7 个 RRF 消融配置。合并后的 CSV 和 JSON 各有 39 条验证记录。另行运行了 Content → RRF → MMR → 冻结后测试的候选传递，以及只建 split 后独立运行 ItemCF、复用近邻后只写候选再分开评价的流程。上述记录验证运行方式和结果格式。Steam 数据上的参数优劣与耗时需在 ECS 上测定。
