# 观澜 2.2.1 联动扩展

这个目录包含增量源码、合并工具和验收脚本。完整应用需要队内授权的 2.2.1 两个原包。请保留原始包，在可写的本地目录操作，勿将生成的项目、竞赛数据、账号或运行环境上传到公开仓库。

## Windows 一次合并，后续直接使用

1. 把队友的 01、02 两包解压到同一文件夹，让 Project 和 Runtime 并列。将本目录 guanlan-linkage 放在它们旁边，另留至少 6 GiB。停止旧版服务。
2. 双击 guanlan-linkage 下的 Merge-Windows.cmd。脚本从未修改的 Project 复制一份，接入扩展、修正数据时间并重算统计。看到 Ready 后再关窗口。首次需要几分钟。
3. 以后双击 Start-Merged.cmd。默认打开 http://127.0.0.1:18821/ ，端口被占用时按启动窗口显示的地址访问。原来的 Start.cmd 仍然启动原版。
4. 打开「资产联动」，点击 2025 年 4 月 8 日案例，核对四条报价和新闻归档，再点「查看同期市场状态」。进入历史回放后可以从同一天返回联动。

合并程序按 2.2.1 的接入位置校验，冲突时停止，输出先写入 Merged.building，成功后改名。如果已有 Merged 或上次的临时目录，请用新的路径，保留现场便于核查。脚本跳过原始 Git 历史和会话。完整版和运行产生的资料仅保存在队内。

## 命令行复核

以下命令在 Project、Runtime、guanlan-linkage 所在文件夹执行。已经双击完成合并的同学跳过第一行。

~~~powershell
.\Runtime\python.exe -E -s -B -X utf8 .\guanlan-linkage\merge.py Project Merged
Set-Location .\Merged
..\Runtime\python.exe -E -s -B -X utf8 -m coverage run --source=src,services -m pytest -q -p no:cacheprovider --tb=short
..\Runtime\python.exe -E -s -B -X utf8 -m coverage report --precision=2
..\Runtime\python.exe -E -s -B -X utf8 ..\guanlan-linkage\check_push.py
~~~

最后一条在随机回环端口启动临时实例，以隔离的操作库测试 110 个订阅者和 12 轮确认。另有三种独立检查，各自使用新启动的本机实例，避免在同一分钟共用限额。以下默认端口为 18821，按实际端口替换。请在 Merged 下执行。HTTP 负载脚本需要已有 Node.js 环境。

~~~powershell
node ..\guanlan-linkage\check_local.cjs 18821
..\Runtime\python.exe -E -s -B -X utf8 ..\guanlan-linkage\check_subscribers.py 18821
..\Runtime\python.exe -E -s -B -X utf8 ..\guanlan-linkage\check_pairs.py 18821
~~~

## 接口与部署

通过 POST /api/guest 获取会话。GET /api/context/linkage 读取两段联动和近 72 小时新闻，参数为含时间的 as_of、标的 a 和 b、窗口 window（20 或 60）。同一路径下的 /article/{record_id} 按时间读取新闻原文，/quotes 加上 start 和 end 查询两个交易日的报价。查询均先检查登录，网关转到 data-service。本机只缓存只读结果，索引不可用时按时点查库。数据库重建后在项目目录执行 python -m services.linkage_index 并重启。

默认分钟限额为每 IP 150 次访客登录、2400 次访客 API 请求和每访客主体及 IP 150 次推送连接。GUEST_RPM、VIEWER_RPM 和 VIEWER_WS_RPM 可分别调整。既有 AUTH_RPM、API_RPM 显式设置继续生效，专用变量优先。管理员登录仍为每 IP 每分钟 30 次。该配置面向本机和受控评测网。常态流量、反向代理地址、重连高峰要另测。

分布式验收使用全新环境及全新卷，确保原始包位于项目约定目录。执行 python tools/accept_cluster.py --output results/live.json，核查每个来源的计数、Flink 快照和检查点。已有集群需要重建旧的社媒投影。单机 SQLite 修复不会更新旧卷。更多步骤见原项目 README 和 docs/平台运行.md。

测试结果与待验证项见 [验收记录](REVIEW.md)。
