# Hadoop 与 Spark 部署

首次全量实验所在 ECS 已有原始 items 和 release-01 的 owned。单独更新展示名称时可直接使用这两份输入，命令与验数见 [ECS 展示元数据补全](display-metadata.md)。

## 集群准备

1. 选定 Master 上的 HDFS NameNode 与 Spark Master。配置 Hadoop 的 `fs.defaultFS`，配置 DataNode 与 Spark Workers 的节点名和网络互通，并使用私网或课程内网。为所有节点准备一致的 Java 17/21 和 Python 小版本。
2. 在各 Worker 的相同路径安装 PySpark Worker 所需的 Python 环境和 NumPy。设置 `PYSPARK_PYTHON` 为 Worker 可见的绝对路径，`PYSPARK_DRIVER_PYTHON` 为提交机对应环境。在提交机设置 `HADOOP_CONF_DIR`。
3. 根据实际资源修改 `configs/spark-standalone.properties` 的执行器核数、内存、总核上限及事件日志路径。先用 Spark Master UI 确认 Worker 已注册。

```bash
export SPARK_MASTER_URL=spark://master:7077
export SPARK_PROPERTIES_FILE=configs/spark-standalone.properties
export PYSPARK_PYTHON=/opt/steam-venv/bin/python
export PYSPARK_DRIVER_PYTHON=/opt/steam-venv/bin/python
hdfs dfs -mkdir -p /steam/raw /steam/processed /steam/runs /spark-events
hdfs dfs -put data/raw/australian_users_items.json.gz data/raw/steam_games.json.gz /steam/raw/
hdfs dfs -ls /steam/raw

scripts/spark-submit.sh preprocess \
  --items hdfs://master:9000/steam/raw/australian_users_items.json.gz \
  --games hdfs://master:9000/steam/raw/steam_games.json.gz \
  --output hdfs://master:9000/steam/processed/release-01
scripts/spark-submit.sh experiment \
  --processed hdfs://master:9000/steam/processed/release-01 \
  --spark-output hdfs://master:9000/steam/runs/release-01 \
  --report artifacts/steam-release-01 --mode steam
```

提交脚本分发 Python 包并使用 Standalone client 模式。在 Driver 本机启动 API，或将完整的 SQLite 快照复制到 API 主机后用 `GAME_RECOMMENDER_RELEASE` 指向该文件。前端静态文件及 API 使用同源反向代理。

## 性能基准

```bash
python scripts/benchmark.py --launcher scripts/spark-submit.sh \
  --items hdfs://master:9000/steam/raw/australian_users_items.json.gz \
  --games hdfs://master:9000/steam/raw/steam_games.json.gz \
  --output-root hdfs://master:9000/steam/runs/benchmark \
  --report artifacts/benchmark.json --records "$RAW_USER_LINES" --repeats 3 \
  --profile baseline=spark://single-worker-master:7077 \
  --profile scaled=spark://multi-worker-master:7077
```

`RAW_USER_LINES` 使用实际输入拥有记录行数。为示例中的资源组使用可访问同一 HDFS 的不同 Master，或在同一集群分别执行后对照原始时间。报告中的吞吐和加速比基于实际测量的 ETL 总耗时，包含 Spark 启动与 Parquet 写出。固定输入、Shuffle 配置及缓存条件，另记每组 Worker 数和资源。以 Spark History Server 对照阶段耗时、任务数、Shuffle 读写与溢写。当前 SQLite 发布属于 Driver 工作，单独记录其 I/O 影响。

## 排障

- Python 版本不匹配时核对 Worker 与 Driver 的可执行文件。缺少 JVM 时检查 `JAVA_HOME` 及 `java -version`。
- HDFS 失败时核查 NameNode URI、DataNode 可达性和执行用户对输入、输出及事件日志目录的权限。
- 单个 gzip 文件通常只有一个输入任务。保留原始文件和校验值，必要时在正式加工前将解压后的 JSON Lines 切成多个可独立处理的分片。
- ItemCF Shuffle 或内存异常时检查高活跃用户、历史上限、分区数、执行器日志与数据倾斜。调参前保存基线结果。
- 输出已存在时使用新的版本路径。中断的目录保留供排障，完整快照发布后再切换后端配置。
