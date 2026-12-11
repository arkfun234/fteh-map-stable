# FTEH 地图开发稳定版

基础为 `b6ea546ad6c91ee0888acbec35f15e61f680ac1d`。该提交包含 `ee6af94` 的地图资产、V1.1 六轴和已有 Gemini 3.8 Flash 隔离生成。新仓库是独立的源码快照，恢复时不依赖原项目。交互地图 HTML、坐标、营业时间缓存采用源项目现行字节。保留旅行计划 Markdown 和既有适配器，已在 Sandbox 和 Live Demo 的结果页接入地图显示开关。

## 运行

在本目录执行。开发副本已装好独立 Python 3.11 环境。冻结备份恢复时在恢复出的开发目录执行：

```powershell
py -3.11 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r .\student-eval-2026\requirements.txt
```

默认采用费用确认的 Live Demo（8505）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-MapStable.ps1
```

进入旅行条件，选择「普通FTEH」或「Psychological V1.1」。心理模式先完成 12 问。提交旅行条件后，确认费用并点击「今回の条件で新しいプランを生成」。成功后打开「旅行ルートマップを表示」，地图会读取本次计划。坐标、营业时间和线路仍使用既有缓存与地图机制。

历史回放可用下列命令在其他空闲端口启动。把 `-Sandbox` 替换成 `-Offline` 可进入离线诊断模式：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-MapStable.ps1 -Sandbox -Port 8506
```

Live Demo 在本地使用 ADC，点击费用确认及生成才提交。一次生成 BigQuery 查询含两个 Embedding 表达式及一次 Gemini 3.8 Flash 生成，图片可能增加一个只读作业。每个作业扫描上限为 1 GB，模型用量另计。使用既有只读客户端和本地去重记录。正式数据库表不在允许的查询范围内。不要把密钥存入项目。旧 Cluster 无法从运行入口启用，相关计算只留给已有离线审计函数。

`MAP_STABLE_SHA256.json` 记录两份源码目录的共同文件清单及 SHA256，环境、Git 元数据和本地验证日志不计入源码清单。
