# 系统架构与数据流

```mermaid
flowchart LR
    Raw["本地或 HDFS 原始 Steam 文件"] --> Prep["Spark 清洗与质量审计"]
    Prep --> Tables["Parquet 拥有、正向交互、游戏和质量"]
    Tables --> Split["固定划分"]
    Split --> Recall["热门、ItemCF、ALS 与内容召回"]
    Recall --> Rank["融合与 MMR"]
    Tables --> Stats["用户画像与统计"]
    Rank --> Eval["离线评价"]
    Recall --> Export["SQLite 发布快照"]
    Rank --> Export
    Stats --> Export
    Eval --> Export
    Export --> API["FastAPI"]
    API --> Web["Vue 3 与 ECharts"]
```

ETL 入口读取文本，Python Worker 处理历史单引号格式，后续字段解析、展开、规范化、去重和统计由 Spark DataFrame 执行。质量表记录异常条数、重复数以及正向交互覆盖率。推荐使用正向训练交互，关联失败的游戏仍可出现在协同过滤候选中。

离线工作区包含模型、推荐结果、统计及评价数据。发布步骤逐分区读取 Spark 输出并建立有索引的本地 SQLite 快照。快照通过同目录原子替换发布。全量场景的发布速度受 Driver 单机磁盘、最大分区体积和结果行数限制，可通过控制候选深度、使用独立 SSD 及合理限制分区体积改善。API 只读快照，缺失时返回明确状态。

在线 MMR 仅操作某个已发布的用户候选池。整体分析采用批处理，实验与用户服务使用同一发布版本。真实 Steam 快照包含用户标识和画像，部署在课程内网或受访问控制的环境。
