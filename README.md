# spark-game-recommender

**基于 Spark 的多策略融合游戏推荐与用户行为分析平台**

Spark-Based Hybrid Game Recommendation and User Behavior Analytics Platform

《大数据架构与技术》课程项目“游谱”。项目使用 HDFS 和 Spark 清洗 Steam 拥有记录与游戏元数据，离线生成多路推荐、质量统计及算法比较结果。FastAPI 读取发布快照，Vue 3 和 ECharts 提供游戏探索与研究工作台，支持玩家回放、目录检索、策略对比及分阶段实验分析。

## 功能

- Spark 处理 JSON Lines 和历史 Python 字面量格式，支持本地及 HDFS 输入输出，生成 Parquet 质量与交互表。
- Spark 实现热门、ItemCF、隐式 ALS（二值及对数时长）和 TF-IDF 内容推荐，支持 RRF 与 MMR。
- 固定种子的用户内留出产生可复现的验证及测试划分。输出 Recall@K、NDCG@K、Coverage、ILD 和运行时间。
- 离线流程发布 SQLite 快照。Web 可对比原始与 MMR 排序、检索游戏、查看相似游戏、画像和评价指标。

## 实验结果概要

以下结果来自 Steam 全量数据，运行环境为华为云 ECS（Ubuntu 24.04，Hadoop 3.5.0，Spark 4.0.2 Standalone，Python 3.12.3）。完整过程见课程报告。

| 项目 | 结果 |
| --- | --- |
| 数据规模 | 去重拥有记录 5,094,082 条，正向交互 3,246,352 条，评价用户 59,747 人 |
| 二值 ALS（调参后，测试集） | Recall@10 0.273202，NDCG@10 0.156199 |
| ItemCF + 二值 ALS 的 RRF（测试集） | Recall@10 0.271445，NDCG@10 0.162253 |
| RRF + MMR（λ = 0.6，缺标签相似度 1，测试集） | Recall@10 0.259528，NDCG@10 0.156491，ILD 下界 0.708023 |
| 双节点性能实验（15 次运行） | 双节点六核相对单核，ItemCF 加速比 2.49，ALS 训练加速比 2.71 |

第一阶段全量实验、第二阶段参数实验和双节点性能实验均在服务器上运行，生成的 `artifacts/` 结果目录不在仓库中。实验参数见 `configs/experiment-full.toml` 与 `configs/stage2-release.toml`。

## 本地复现

使用 Python 3.11 或 3.12（实验服务器为 3.12.3）、Java 17 或 21、Node.js 20.19+ 或 22.12+，以下命令从仓库根目录运行。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,spark,api,report]'
python -m pytest
python -m ruff check src scripts tests
npm --prefix frontend ci
npm --prefix frontend run build
```

基础包使用标准库。Spark 组包括 PySpark 4.0.x 和 MLlib 需要的 NumPy。API 组包含 FastAPI 和 ASGI 服务 Uvicorn。开发组包含 pytest、Ruff 及 API 测试客户端使用的 HTTPX。报告组使用 Matplotlib。

```bash
python scripts/make_demo.py data/demo
python -m game_recommender.cli preprocess \
  --items data/demo/items.jsonl --games data/demo/games.jsonl --output data/demo/processed
python -m game_recommender.cli experiment \
  --processed data/demo/processed --spark-output data/demo/run \
  --report artifacts/demo --mode synthetic
python scripts/plot_metrics.py artifacts/demo/metrics.json artifacts/demo/metrics.png
```

Spark 使用新目录写入，复跑时更换 `--output` 与 `--spark-output`。保留每次运行的报告，建议每个新实验使用独立的 `--report`。主要文件是 `metrics.json`、`metrics.csv`、`run.json` 和 `release.sqlite`。Parquet 输出中还保留划分、近邻、候选、画像、ALS 模型及 ID 映射。

在两个终端启动 API 和前端。

```bash
GAME_RECOMMENDER_RELEASE=artifacts/demo/release.sqlite \
  python -m uvicorn game_recommender.api.app:app --host 127.0.0.1 --port 8000
```

```bash
npm --prefix frontend run dev -- --host 127.0.0.1
```

打开 `http://127.0.0.1:5173`。API 文档位于 `http://127.0.0.1:8000/docs`。输入 `demo-01` 可查看合成用户。API 使用 `VITE_API_PROXY` 指定转发目标时，需在启动 Vite 前设置。基础测试不需要 Java，单独运行 `python -m pytest -m 'not spark'`。Spark 单元和集成测试使用独立的小型合成数据。

## Steam 数据与 HDFS

项目使用 UCSD McAuley Lab 公开的 Steam Video Game and Bundle Data 中的两个文件。[Steam 数据集原始页面](https://cseweb.ucsd.edu/~jmcauley/datasets.html#steam_data)

| 文件 | 内容 | 大小 | SHA-256 |
| --- | --- | --- | --- |
| `australian_users_items.json.gz` | 88,310 名用户的拥有记录与累计游玩时长，共 5,153,209 条 | 73,574,835 B | `44e0569ebb312ee73ad400a83ca478678aea0e5668cdd77b1c5ba8a74fd5667b` |
| `steam_games.json.gz` | 32,135 款游戏的标题、类型与标签 | 2,740,516 B | `717f4653a26585fec8f463f59311a654127c2ed66b07b9f78b4c0ce64961c740` |

下载地址：

```bash
mkdir -p data/raw
curl -L -o data/raw/australian_users_items.json.gz \
  https://mcauleylab.ucsd.edu/public_datasets/data/steam/australian_users_items.json.gz
curl -L -o data/raw/steam_games.json.gz \
  https://mcauleylab.ucsd.edu/public_datasets/data/steam/steam_games.json.gz
```

UCSD 服务器无法访问时，可从 Hugging Face 镜像 `recommender-system/steam-review-and-bundle-dataset` 下载同名文件，并用上表的 SHA-256 校验。课程提交的网盘目录 `dataset/` 中已附带这两个文件，复制到仓库的 `data/raw/` 即可。数据集仅用于课程学习，使用时请引用来源页列出的论文。`australian_user_reviews.json.gz` 是可选增强数据，当前流程未使用。

`australian_users_items.json.gz` 为单个 gzip 文件，Spark 只能用一个任务读取。全量实验时先将其解压，按每 5,000 行切分后放入同一目录，`--items` 指向该目录即可并行读入。

将文件放在 `data/raw/` 或 HDFS。运行相同命令并替换 `--items`、`--games`、`--output` 和 `--spark-output`，真实数据实验使用 `--mode steam`。`--report` 始终为 Driver 本地路径。实验参数在 `configs/experiment.toml`，Spark master 可用 `--master` 或 `GAME_RECOMMENDER_SPARK_MASTER` 设置。HDFS 多节点步骤、基准命令和排障见部署文档。[Hadoop 与 Spark 部署指南](docs/deployment.md)

## 工程目录

```text
configs/                         本地、实验及集群配置
data/samples/                    合成测试样本
scripts/                         演示生成、Spark 提交、基准与制图
src/game_recommender/
  preprocessing/                 Spark 清洗、质量审计
  recommenders/                  热门、ItemCF、ALS、内容相似度
  ranking/                       RRF、MMR
  evaluation/                    划分及离线指标
  analytics/                     用户画像、游戏与行为统计
  api/                           FastAPI
  cli.py、release.py             批处理入口和 SQLite 发布
frontend/                        Vue 3、Vite、ECharts
experiments/                     实验目录说明
tests/                           基础、Spark 及 API 测试
docs/                            架构、数据契约、评价、部署与答辩文档
```

[系统架构](docs/architecture.md) · [数据结构](docs/data-schema.md) · [算法设计](docs/recommenders.md) · [评价方案](docs/evaluation-plan.md) · [开发路线](docs/development-roadmap.md) · [课程报告与演示](docs/course-report.md)

## 参数调优与界面验收

第二阶段的 `study` 命令读取已有 split、近邻和候选，独立运行验证集实验、消融与重排。ECS 命令、候选清单、复用条件和最终测试步骤见[第二阶段实验指南](docs/stage-two.md)。当前八个视图的截图、Chromium 回归及 ECS 预览步骤见[游谱产品设计与验收](docs/product-workbench.md)。

## 更新展示名称及商店元数据

使用已发布的 SQLite 与原始拥有记录，可独立修复缺失游戏名称、按需离线补入商店资料并导出前后覆盖率。HDFS 名称索引、ECS 更新命令及快照切换步骤见[展示元数据补全指南](docs/display-metadata.md)。

使用 `publish-stage2` 从冻结清单和既有 HDFS Parquet 独立发布第二阶段推荐回放。发布输入、ECS 命令、验证集和测试集验数及回滚步骤见[第二阶段快照发布指南](docs/stage-two-release.md)。

使用 `python -m game_recommender.performance` 将双节点 Spark 原始运行 JSON 发布到新 SQLite 快照。导入、验数和切换步骤见[双节点性能报告指南](docs/cluster-performance.md)。

Wikidata 展示补全可按历史目录缺失的 AppID 独立采集，经过 Spark 规范化和审计后发布为新快照。[Wikidata 采集、发布与回滚指南](docs/wikidata-enrichment.md)
