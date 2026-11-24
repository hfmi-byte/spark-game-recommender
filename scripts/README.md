# 运行脚本

| 脚本 | 用途 |
| --- | --- |
| `make_demo.py` | 生成可复现的合成 Steam 风格输入 |
| `spark-submit.sh` | 将 Python 包分发给 Spark Worker，并提交预处理或实验 |
| `spark_entry.py` | 供 Spark 提交脚本调用 |
| `benchmark.py` | 重复执行同一 ETL，记录原始耗时、吞吐和加速比 |
| `plot_metrics.py` | 将实验指标导出为 PNG |

从仓库根目录执行。端到端命令见[项目 README](../README.md)，集群配置见[部署指南](../docs/deployment.md)。
