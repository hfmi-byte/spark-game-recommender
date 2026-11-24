# 数据结构与字段映射

以下是逻辑数据契约，包含当前上线字段与可选扩展。原始 ID 作为字符串保留，以便追溯和关联。

| 表 | 粒度及字段 | 原始字段和处理 |
| --- | --- | --- |
| `user_game` | 每用户、游戏一行。 `user_id: string`、`game_id: string`、`playtime_minutes: long?` | 拥有记录的 `user_id`，展开 `items` 后使用 `item_id` 与 `playtime_forever`。按用户和游戏去重，合法时长冲突时取最大值并记录冲突数量 |
| `games` | 每游戏一行。 `game_id: string`、`title: string?`、`genres: array<string>`、`tags: array<string>` | 游戏元数据的 `id`、`title`（缺失时使用 `app_name`）、`genres`、`tags`。数组清除空项并去重 |
| `reviews` | 每条清洗后的评论一行。 `user_id: string`、`game_id: string`、`recommended: boolean?`、`posted_date: date?`、`text: string?` | 展开用户记录的 `reviews`，映射 `item_id`、`recommend`、`posted`、`review` |
| `user_id_map`、`game_id_map` | 原始字符串 ID 到索引的一对一映射 | 统一生成并随数据版本持久化。索引使用非负 32 位整数，适配 MLlib ALS |
| `candidates` | 每用户、游戏、来源一行。 `user_idx: int`、`game_idx: int`、`source: string`、`score: double` | 各路离线召回输出，融合后另存最终分数和排名 |

空 ID 和解析失败的记录单独计数。时长缺失和负值记为未知，零时长保留为拥有关系，正时长用于构建正向交互。评论日期仅描述评论事件。审计报告记录原始和清洗行数、重复和无效行数、正向交互数、元数据关联率及标签覆盖率，并标注各比例的分母。

## 当前落地

`owned`、`positive`、`games` 和 `quality` 为预处理 Parquet 目录。评论保留为后续可选扩展。重复拥有记录按用户和游戏合并，保留最大非负时长。游戏元数据聚合同一游戏的类型与标签，统一去除空项、转小写并排序。

`quality` 为单行统计。坏记录按解析失败的输入行计数。缺 ID 按展开后的行统计，未展开拥有项的占位行也计入。元数据关联率与标签覆盖率以所有正向交互为分母。每种 ALS 模型在自己的目录保存相同规则生成的用户和游戏索引映射。统一候选输出使用原始 `user_id`、`game_id`，附 `source`、`score`、`rank`。

SQLite 中保存目录表、用户画像、热门、近邻、推荐及汇总。未知元数据的推荐保留游戏 ID，由前端显示 ID。原始压缩输入、生成的 Parquet、SQLite 和图表应留在 Git 忽略的运行目录。
