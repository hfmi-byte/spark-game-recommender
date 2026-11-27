# 游谱设计与 Chromium 验收

游谱分为游戏探索和研究工作台。侧栏保留两个区域的入口，窄屏改为两行分组导航。推荐、画像和对比页共用当前玩家；游戏链接可直接打开，目录搜索词保存在 URL 中，浏览器后退可回到原搜索。没有修改模型、候选、实验指标或发布快照。

## 视觉规范

深蓝灰背景上用浅色正文、青色选中状态和少量沙色数值。统一的颜色、字号、栏间距和焦点颜色集中在 `frontend/src/style.css`。正文采用系统中文字体，数值使用等宽数字。目录以封面和标题组织，研究页使用共享图例、轴色和单位，缺失指标显示为“—”。键盘可以访问导航、搜索结果、游戏链接和所有研究控件。

Steam 模式根据有效 AppID 请求当前 CDN 封面。历史标题、类型、时长取自快照。加载失败时仍保留原尺寸和 AppID；合成模式在所有页面使用明确标识的编号占位图。截图中的编号图是合成样本的展示方式。

## 页面验收

下表为本地 Chromium 实际页面截图。游戏探索的列表、画像和分布来自已有的 32 玩家合成 SQLite。冻结模型的排序、最终测试与参数恢复使用 PR #5 的合成发布快照。另在隔离的浏览器页面向实验视图输入已有的合成验证报告，核对专业图表；没有向数据库写入这些报告。

| 页面 | 核对的层次与操作 | 截图 |
| --- | --- | --- |
| 数据总览 | 先读正向交互量与总体规模，再看训练热榜。活跃度、玩家数长尾、累计时长可切换；下方保留目录维度与质量口径。 | [总览](screens/product/overview.png) |
| 个性化推荐 | 玩家选择器与封面榜单在首屏。普通页面无算法表单。新快照逐项核对冻结名次；旧快照读取原混合结果。 | [冻结回放](screens/product/replay-frozen.png) · [旧快照](screens/product/replay.png) · [窄屏](screens/product/replay-mobile.png) |
| 玩家画像 | 玩家 ID、累计小时和时间最长的游戏形成首屏，继续查看时间排行、偏好类型与推荐。搜索和随机切换均使用实际快照中的玩家。 | [画像](screens/product/profile.png) |
| 游戏目录 | 在热门目录中按标题或 AppID 检索，打开游戏后可返回原查询。 | [目录](screens/product/discover.png) |
| 游戏详情 | 封面、历史标题、训练玩家数优先，标签与两种相关游戏来源分开显示。 | [详情](screens/product/detail.png) |
| 推荐策略对比 | 左侧始终为原始候选，右侧始终为重排。榜内显示升降及新入榜，另列移出游戏。Top-N 上限来自此玩家、此算法实际返回的深度。恢复最优配置回到双路 RRF、冻结 λ 和 K。 | [冻结对照](screens/product/strategy-frozen.png) · [调节 λ](screens/product/strategy.png) |
| 算法实验 | ALS 按搜索步骤比较一个参数；Content 按词频上限、历史权重及归一化分组；RRF 单列权重；MMR 横轴为准确性、纵轴为 ILD，另图展示有效标签对比例和 ILD 下界。最终测试与验证选参分开。阶段对照按相同划分、K、算法家族与入选清单配对。全部二期记录可按划分查表。 | [ALS](screens/product/experiments.png) · [Content](screens/product/content.png) · [RRF](screens/product/rrf.png) · [MMR](screens/product/mmr.png) · [最终测试](screens/product/final.png) · [一期](screens/product/baseline.png) |
| 分布式性能 | 尚无已发布的多节点测量，页面显示待接入状态。 | [性能](screens/product/performance.png) |

**截图数据边界。** 专项图表取自已有的 10 组二值 ALS、10 组时长 ALS、12 组 Content、7 组 RRF 与 1 组 MMR 合成验证报告。散点图中的一个点就是该报告的一次观测。三组最终测试截图使用合成发布回归样本，其中只有已提供的指标会被绘制。真实 54 组验证、3 组测试的页面数值将在 ECS 验收。

## 交互回归

- Chromium 在 1440×900、1920×1080 和 390×844 遍历总览、推荐、画像、目录、详情、策略、实验、性能八个视图，检查水平溢出、控制台和页面异常。
- 验证玩家搜索、随机抽取、目录检索、详情与浏览器返回、切换相似度来源、热榜与分布维度、阶段及划分切换。
- 在冻结合成快照上对照 API 检查实际游戏 ID 与顺序、Top-N 越界收紧、恢复最优配置、重排名次和移出集合，以及三组最终测试。单独拦截图片验证可用 AppID 缺标题时仍发起封面请求，解码失败回到占位。
- 合成快照全程无 Steam 图片请求。无发布数据时有明确的错误与重试入口。

可将 `UI_URL` 指向正在运行的站点，`CHROMIUM` 指向本机 Chromium。浏览器脚本使用项目已有的 Playwright。普通回归使用有历史列表的 demo 快照，冻结回归使用发布命令生成的新快照。

```bash
UI_URL=http://127.0.0.1:4175 SCREENSHOTS=/tmp/youpu-demo node frontend/tests/visual.mjs
UI_URL=http://127.0.0.1:4176 SCREENSHOTS=/tmp/youpu-frozen node frontend/tests/stage-two.mjs
```

答辩可从总览的规模和长尾开始，选择玩家进入推荐与游戏详情，再到策略页调整 λ、观察同一份候选池中谁进榜、谁移出。最后进入实验页，通过验证集解释选择，再展示冻结后的测试结果。多节点实验独立呈现进度。

## 只读接口

`GET /api/users` 保持原数组响应，支持 `q` 不区分大小写匹配玩家 ID，以及 `sample=true` 从全体玩家随机返回一个 ID。空库返回空数组。所有用户输入仍使用绑定参数。

`GET /api/performance` 的 v1 响应由 `schema_version` 和 `runs` 组成。旧快照以及未发布性能实验的快照返回空数组。后续发布器可以在新快照的 `sections` 中增加 `cluster_performance` 段，当前 API 只读。每条测量记录的契约如下。

| 字段 | 口径 |
| --- | --- |
| run_id、task、dataset | 测量 ID、任务与不可变输入版本 |
| nodes、seconds | 实际参与计算的工作节点数和同一计时范围的墙钟秒数 |
| rows_per_second | 同一计时范围处理的输入行数除以秒数 |
| speedup、baseline_run_id | 可比基准耗时除以当前耗时及引用的基准 ID；缺少可比基准时为 null |

接入时应保存输入规模、Spark 配置和计时范围以供复核。现有 ALS 等算法的单机计算秒数继续留在算法实验明细中。

## ECS 预览、切换与回滚

在 ECS 使用已安装项目依赖的 Python 环境。从仓库根目录执行。以下以新的 Git worktree 独立构建预览版本，沿用线上 SQLite，前后端仅监听本机回环地址。

```bash
cd /opt/projects/spark-game-recommender
export GAME_RECOMMENDER_RELEASE=/opt/projects/spark-game-recommender/artifacts/releases/stage2-eepFhvYd/release.sqlite
REPORT=/opt/projects/spark-game-recommender/artifacts/stage2-20261126-201517
test -r "$GAME_RECOMMENDER_RELEASE" && test -r "$REPORT/summary/validation.json"
git fetch origin refs/pull/6/head
PREVIEW=/opt/projects/youpu-pr6-preview
git worktree add --detach "$PREVIEW" FETCH_HEAD
cd "$PREVIEW"
npm --prefix frontend ci
npm --prefix frontend run build
PYTHONPATH="$PWD/src" python -m uvicorn game_recommender.api.app:app --host 127.0.0.1 --port 8016
```

在 ECS 第二个终端运行前端预览。在本机使用原有 SSH 身份与隧道打开站点。

```bash
# ECS
cd /opt/projects/youpu-pr6-preview
VITE_API_PROXY=http://127.0.0.1:8016 npm --prefix frontend run preview -- --host 127.0.0.1 --port 4176 --strictPort
# 本机另一个终端，替换为已配置的 SSH 主机别名
ssh -N -L 4176:127.0.0.1:4176 ECS主机别名
```

在本机打开 `http://127.0.0.1:4176`，以 `UI_URL=http://127.0.0.1:4176` 运行上述冻结回归脚本。该脚本在 Steam 模式下读取实际玩家，核对 54 组验证、3 组测试与冻结榜单；截图输出请保存在本机的未跟踪目录。在真实网络环境检查封面加载及断网回退，再按页面表逐项复查。确认后，将静态站点目录切到新构建的 `frontend/dist`，API 服务切到同一提交的包并重启，保留既有同源 `/api` 反代和快照路径。回滚时将静态目录及 API 代码版本一起切回 PR #5。发布和回滚均无需写入 SQLite 或访问 Spark。
