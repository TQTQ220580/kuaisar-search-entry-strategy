# 短视频搜推联动：高潜品类筛选与搜索入口试点

用 KuaiSAR-small 的公开推荐和搜索日志回答三个问题：哪些品类值得先试搜索入口、现有入口的搜索质量如何、怎样验证入口优化的增量。

## 关键发现

| 业务问题 | 结果 |
| --- | --- |
| 哪些品类优先试？ | 发现期筛出影视和短剧、音乐、二次元。验证期三类以已分类推荐记录的 18.1% 贡献 26.8% 的主动搜索记录。 |
| 差异有多大？ | 高潜组 2,695 / 447,762 = 6.02‰，其他已分类内容 7,345 / 2,020,812 = 3.63‰，约 1.66 倍。按 18,345 位用户聚类估计，率差 2.38‰（95% CI 2.05–2.72‰）。 |
| 搜索入口的问题在哪？ | 推荐流相关词入口 12,535 个搜索会话的结果点击率为 60.8%。在 10,284 个可观察会话中，39.7% 的会话后 5 分钟内出现同用户的下一次搜索。再搜也可能是继续探索。 |
| 如何验证上线效果？ | 在影视和短剧场景固定按用户 1:1 分流。比较有目标场景搜索且点击至少一条结果的入组用户占比，监控推荐人均观看时长和负反馈率。试点尚未执行。 |

## 分析路径

1. 对账 7,493,101 条推荐记录和 3,171,231 条搜索结果记录，覆盖同一批 25,877 位用户。按内容 ID 关联一级品类，按用户 ID 和会话 ID 聚合到 267,608 个搜索会话。
2. 用 2023 年 5 月 23–27 日筛选。品类须有至少 50,000 条推荐记录、100 条主动搜索记录，再按主动搜索率取前三。5 月 28–30 日留出验证。未分类记录保留在全量描述中，验证对照使用同期其他已分类内容。
3. 会话只要任一结果的点击计数为正，就记为有点击。再搜从同一用户的下一个会话计算，排除当前时间戳有并列的会话，统一保留 10 分钟观察窗。推荐时间是系统分发时间，品类筛选直接使用推荐记录自带的主动搜索标记。
4. 历史结果用于确定试点优先级。入口间存在用户、场景和意图差异，策略增量由随机试点估计。

## 文件与复现

- [HTML 分析报告](report.html)可下载后在浏览器打开，包含品类、入口和试点方案。
- [分析脚本](analyze.py)由 DuckDB 完成数据对账、品类筛选、聚类区间和入口指标计算。[报告脚本](render_report.py)读取聚合 JSON 生成 HTML。
- [聚合结果](results/)包括 [审计](results/audit.csv)、[品类明细](results/categories.csv)、[验证期规模](results/holdout.csv)、[逐日结果](results/holdout_by_date.csv)、[不确定性](results/holdout_uncertainty.csv)、[入口对比](results/sources.csv)和 [metrics.json](results/metrics.json)。

下载发布方的 [KuaiSAR.zip](https://zenodo.org/records/8181109/files/KuaiSAR.zip) 后，在本目录运行下列命令。需要 Python 3.10+，建议准备 4 GB 可用磁盘。脚本核验归档 MD5 和原始行数，临时解压三个 CSV 供分析。聚合 CSV 使用 UTF-8 BOM，概率列为 0–1 小数，per_thousand 列以千分为单位。

```text
python -m pip install -r requirements.txt
python analyze.py KuaiSAR.zip --output results
python render_report.py results/metrics.json report.html
```

## 数据来源

Sun 等，*KuaiSAR: A Unified Search And Recommendation Dataset*，CIKM 2023。[论文](https://doi.org/10.1145/3583780.3615123) · [官网](https://kuaisar.github.io/) · [字段说明](https://kuaisar.github.io/detailed_statistics.html)。

原始日志由发布方按 CC BY-NC-SA 4.0 提供。此仓库包含分析代码、报告和聚合结果。
