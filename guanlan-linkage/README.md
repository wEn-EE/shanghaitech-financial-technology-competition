# 观澜 2.2.1 联动扩展

供持有 2.2.1 完整包的队友使用。这里仅提供增量源码、合并脚本和验证用例。请在本机完成操作，保留原始两包，停止正在运行的服务。把两包解压到同一文件夹，Project 和 Runtime 应并列。以下在该目录运行，替换脚本路径。目标目录必须是新目录，完整副本建议预留 6 GiB。

~~~powershell
.\Runtime\python.exe -B -X utf8 C:\path\guanlan-linkage\merge.py .\Project .\Merged
Set-Location .\Merged
..\Runtime\python.exe -E -s -B -X utf8 -m pytest -q
..\Runtime\python.exe -E -s -B -X utf8 -m services.run
~~~

打开 http://127.0.0.1:8000/#linkage ，选择两种资产、20 或 60 期。点击案例日期，核对滚动相关性、去掉单期后的变化和历史新闻。点「查看同期市场状态」进入同一天的回放。网关沿用 data-service，接口为 GET /api/context/linkage，需访客会话和含时间的 as_of。服务启动时加载本地索引，索引不可用时按时点查询数据库。重建数据库后运行 python -m services.linkage_index 并重启服务。

合并仅适配未修改的 2.2.1。脚本检查接入位置，发生冲突时停止。若执行失败，保留输入，从另一空路径重新生成。请勿将生成的项目、数据、会话或运行环境上传到公开仓库。
