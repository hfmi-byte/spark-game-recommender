# 游谱界面与验收

游谱用于课程研究中的 Steam 离线快照浏览。首页的主体是游戏排行，旁边保留类型、游玩数量分布和清洗统计。推荐页把原排名与 MMR 并列展示；画像按累计分钟排列历史游戏；详情以封面和训练集玩家数定位条目；实验页默认显示验证集，并允许切换测试集、指标及耗时。

以 Impeccable 的认知负荷、任务路径及信息层次评审为主，参照 Anthropic frontend-design 的领域内容优先原则，以及 unslop 的逐屏校正方法。参考 Steam Store、Library 的封面与目录组织，以及 SteamDB 的数据表阅读方式。已直接读取三个设计项目的规范和 Steam Inspired UI 项目说明。在线 Store 和 SteamDB 页面在本环境的直接请求未成功。样式和组件均为本项目编写。[Impeccable](https://github.com/pbakaus/impeccable) · [frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design) · [unslop](https://github.com/heydamir/unslop) · [Steam Inspired UI](https://github.com/Fabian-Kleine/steam-inspired-ui-library)

## 视觉约定

- `style.css` 定义深蓝灰画布、表面、文字、辅助文字、蓝色强调、分隔线、键盘焦点，以及字号、间距和圆角。排行靠编号、封面和标题定位，数值采用等宽数字。导航支持键盘焦点与窄屏横向滚动。
- 源游戏表保留 id、title、genres、tags；当前发布结构没有图片字段。steam 模式按有效的非零数字 AppID 尝试当前 Steam CDN 封面，缺名称的游戏也可加载。图片延迟加载，尚未加载或解码失败时使用固定宽高比的编号占位。合成模式只渲染占位，不请求外部图片。
- 新发布的用户画像含游玩时长前 20 款游戏。旧 SQLite 可继续读取，缺少历史时显示该版本的可用范围。游戏详情的玩家数取自训练期流行度。实验页只显示实际返回的指标。
- 首轮评审发现游戏详情落在统计图下方、双列表的名次差异需要手动寻找。第二轮将详情靠近搜索入口，增加位次变化与新入榜提示，并让游玩时长与游戏 ID 在画像中直接可见。

## 浏览器检查

使用实际 FastAPI 和合成 SQLite 发布，Playwright 驱动 Chromium，覆盖 1440×900、1920×1080、390×844。脚本逐页操作、切换算法和数据集、检查控制台、文档宽度和合成模式网络请求。封面失败及未发布状态另用拦截响应验证。安装阶段在 frontend 执行 npm ci，从仓库根目录启动 API 和 Vite 后执行下面命令。

```bash
UI_URL=http://127.0.0.1:5173 CHROMIUM=/usr/bin/chromium node frontend/tests/visual.mjs
```

| 页面 | 初始版本 | 最终版本 |
| --- | --- | --- |
| 数据总览 | [之前](screens/before-overview.png) | [之后](screens/after-overview.png) |
| 游戏推荐 | [之前](screens/before-recommendations.png) | [之后](screens/after-recommendations.png) |
| 用户画像 | [之前](screens/before-profile.png) | [之后](screens/after-profile.png) |
| 游戏分析 | [之前](screens/before-games.png) | [之后](screens/after-games.png) |
| 算法实验 | [之前](screens/before-experiments.png) | [之后](screens/after-experiments.png) |

本次验收使用本地 Chromium、生产构建和真实的合成快照 API。五页在三种视口均通过文档宽度检查，正常路径的浏览器控制台错误数为 0。测试实际切换了推荐算法、相似度来源、评价指标和验证/测试划分；额外验证了外部图片无法解码时的固定尺寸占位，以及快照未发布时的提示。
