# 第40章　Docker容器化与可复现环境

答辩现场，队友把查询程序换成了新镜像。看板能打开，右上角也是绿色，他便说“昨天的数据都还在”。评委只问了一句：“次日第86422秒，甲窗的复核事项已经登记了吗？”如果程序连到一份空库，或者在新机器上重新算了一遍并把首次时间写成现在，这两套系统同样可能显示绿色，回答却完全不同。

第39章已经给了这道题可以核对的答案。在“预警库提交成功、发送方确认前退出”的运行里，甲窗位置3首次登记在86420秒，乙窗位置4直到86425秒才登记。本章把这次运行的四个数据库封存，做一个可以重建的只读服务。交付的标准是换掉进程或容器之后，仍能回答过去某一秒究竟有哪些判读。由此出发理解镜像、卷、网络和健康检查，每个术语都有一个具体问题可回答。

**先修知识。** 会运行前章 Python 示例，能区分文件和进程，了解 SQLite 的一次提交、HTTP 状态码及数据的首次可见时间。不要求用过 Docker。所有股金报价和逻辑秒来自教材的人工案例。

**学习目标。** 学完应能画出镜像、容器可写层、宿主目录和命名卷之间的读写关系；说明确切代码、基础镜像、配置和输入各由什么标识；区分进程存活、接口就绪与金融结果正确；能在本机运行快照实验，再在有 Docker Engine 与 Compose 的机器上按相同判据验收重建。

## 40.1 镜像、容器、层、卷和网络

### “把程序装进去”究竟装了什么

假设你把 `snapshot.py` 发给队友。对方有源码，还需要解释器、SQLite 支持、运行命令，以及告诉程序到哪里找数据。把整台开发机器复制给队友可以带走这些东西，也可能把无关缓存、个人路径和旧数据库带进去。Docker 镜像（image）提供一个更具体的交付单元：描述运行程序所需的文件系统内容以及默认用户、入口命令等配置。容器（container）是按镜像和运行配置创建的实例。启动两个同镜像实例，就有两组进程和各自的运行状态；它们可以指向同一个只读数据卷，也可以各自使用完全不同的数据库。

容器里运行的仍是操作系统进程。Linux 的命名空间（namespace）限制进程看到的进程号、挂载和网络等视图；控制组（control group，cgroup）提供资源计量和限制。镜像本身不会为每个进程配备一套独立内核。Windows 上运行 Linux 容器需要能提供 Linux 内核的环境，常见实现经由虚拟机或 WSL 2。仅仅能在 Windows 里输入 `wsl`，不能据此断定系统已经具有可用的容器引擎。核对环境要分别看客户端命令、服务端连接、目标操作系统及处理器架构。

可以把容器生命周期写成一组实验操作。创建是在一份镜像上分配实例身份和运行设置；启动使其中的入口程序开始执行；停止使进程结束，但实例仍在；删除实例会释放它自己的可写层。同一个实例停止再启动时，在可写层中建的文件通常还在。**用“重启还能看到文件”验证持久化会得到假阳性。真正有区分力的实验是删换实例后再读同一个业务位置。** 镜像标签、容器名字和数据卷的名字是三个不同的身份。[Docker 的镜像层说明](https://docs.docker.com/get-started/docker-concepts/building-images/understanding-image-layers/) · [Docker 卷文档](https://docs.docker.com/engine/storage/volumes/)

### 为什么在下一层删除文件不能缩小上一层

一次构建可产生一系列只读文件系统层。运行时从下到上组合这些变化，再给实例提供可写视图。在一个层里复制了大型行情文件，下一层再删除，最后视图里看不见文件，早先那层仍然含有其内容。类似地，在 Dockerfile 里先复制含口令的配置、再删除它，删除操作也不能抹掉旧层的字节。运行时的新增文件与修改通常留在实例可写层；挂载卷的路径则把访问转到另外的存储位置。

算一次共享层对空间的影响。设本地有 n 个镜像版本，每个都基于同一组未压缩的基础层 B，每版还有独有层 A，粗略忽略元数据、压缩与文件系统差异。独立复制的估计是 n 乘 (B+A)。按内容相同的层只存一份时，基础层只计一次，得到

```math
S_{\mathrm{shared}}=B+nA,\qquad
S_{\mathrm{saved}}=(n-1)B.
```

若 B=120 MiB、A=4 MiB、n=3，两种估计分别为372与132 MiB，相差240 MiB。这道题不能直接用于估算三份不同日期的数据库。数据库若放在各自的卷里，要另外计入；若每次将整库复制进新镜像层，哪怕只增加一行，也不能用“基础层共享”推断只会多占这一行。镜像压缩传输量、节点解压占用量、构建缓存和运行卷使用量是四个不同指标。

构建缓存（build cache）与运行数据持久化也要分开。把不常变的基础环境放在前面，频繁改动的应用代码放在后面，代码编辑通常只需重做后面的步骤。若在安装依赖之前执行 `COPY . .`，一个无关笔记的改动也可能让后续安装失去缓存。本章应用只用标准库，构建上下文缩到一个小目录，再用 `.dockerignore` 做允许清单。比赛数据、用户目录和上游实验账本都没有理由进入构建上下文。[Docker 构建实践](https://docs.docker.com/build/building/best-practices/)

### 为每类文件选一个所有者

| 内容 | 由谁产生 | 本章放在哪里 | 换实例后的预期 |
|---|---|---|---|
| 解释器、标准库、查询程序 | 基础镜像维护者和项目作者 | 镜像只读层 | 相同摘要及项目源码应得到约定的运行内容 |
| 已封存的四库与校验清单 | 准备快照的宿主程序 | 作为只读绑定挂载提供给初始化服务 | 可以用原快照重做一次安装 |
| 供服务读取的完整快照 | 初始化服务验证后发布 | 命名卷内 `/state/current` | 同一项目重建 API 容器时继续可用 |
| 请求连接、线程、临时变量 | 正在运行的服务 | 进程内存 | 随进程退出而消失，客户端需要重连 |
| 应用日志 | 运行进程 | 标准输出和错误输出 | 保留多久由日志驱动和采集策略决定 |

**绑定挂载（bind mount）**把宿主已知路径映射到容器路径。这里宿主已经有可信的输入包，绑定挂载适合把它交给初始化任务。**命名卷（named volume）**由引擎按卷身份管理。初始化任务对其读写，API 对同一卷只读。文件看似都位于容器内的 `/state`，但能否在重建后留下，取决于创建实例时这个路径到底指向哪种存储。挂载还会遮住镜像中原来位于同一路径的内容。一个空挂载可能让原本随镜像提供的文件突然无法访问；不要让程序悄悄新建空数据库来掩盖路径错误。[Docker 卷生命周期](https://docs.docker.com/engine/storage/volumes/)

“卷还在”和“可以从灾难恢复”也不同。把容器移到另一台没有该卷的节点，只复用了卷名，未必复用了数据；主机磁盘坏掉时，同盘上的镜像和卷可能一起丢失。要回答“恢复到哪一笔”，还需要独立的备份、输入日志、快照边界和恢复演练。对一个只读演示，封存快照可以重新安装；对持续接入的线上系统，还要回放快照之后的事件。

### 三个地址，三位观察者

`127.0.0.1` 指发起连接者自己的回环接口。宿主浏览器访问 `127.0.0.1:18040`，经过映射到 API 容器的8080端口。健康检查程序在 API 容器内部，访问 `127.0.0.1:8080` 即可。同一 Compose 网络里的审计容器则使用服务名 `api:8080`；若它照抄浏览器的地址，访问的会是自己。服务端监听 `0.0.0.0:8080` 表示愿意从容器网络接口接收请求，宿主发布端口绑定 `127.0.0.1` 则限制宿主侧的入口，两处配置分别控制不同边界。

启停后容器地址可能变化，内部调用者应解析服务名并准备重新建立连接。已有 TCP 连接不会因为名字仍为 api 就自动迁移到新实例。对浏览器看板，这会落回第38章的恢复问题：记住最后可靠处理的位置，在重连后从它继续。对这里的只读历史 GET，可以带同一个截止秒重试；前提是查询仍指向同一份快照。[Compose 网络说明](https://docs.docker.com/compose/how-tos/networking/)

## 40.2 依赖锁定、健康检查与最小权限镜像

### 同一条构建命令可以得到不同的东西

复现实验至少要回答五个问题：运行哪份源码，针对哪个平台，使用哪个基础镜像，读取哪份数据，采用哪套配置。`python:3.13-slim-bookworm` 是一个标签，将来可以指向带安全修复的新内容。同一标签还可以通过多平台索引指向不同架构的镜像清单。内容摘要（digest）则标识具体内容。本章在线查询了官方 Python 镜像仓库，取得该标签对应的 linux/amd64 平台清单摘要，将它直接写入 Dockerfile，并在 Compose 固定平台。这样未来照读章稿时仍知道选择了哪份基础镜像。ARM 节点若要原生运行，应选相应清单并重做验收；把 amd64 指令集模拟跑起来会改变性能条件。[Docker 对固定基础镜像的说明](https://docs.docker.com/build/building/best-practices/#pin-base-image-versions)

锁定基础镜像解决的是基础内容的身份。它不会自动固定构建器版本、源码、外部下载、时间戳或 CPU 数值特性，也不能证明两个构建产物的每一个字节相同。本章采用一个适度的复现目标：源文件、基础清单、平台和输入包可识别，两次运行对七个历史查询给出同样的结构化结果。若项目新增 NumPy 或训练框架，还应记录传递依赖及平台对应制品的哈希，保留模型权重、种子和数值容差。只写“Python 3”或导出一份不分平台的包名列表，都不足以解释两个机器得分不同的原因。

本机用于准备数据的是已有 Anaconda Python 3.13.5、SQLite 3.45.3。Linux 镜像内部解释器和 SQLite 有自己的构建来源。我们把跨环境边界选在 SQLite 数据文件与 HTTP 契约上，避免把 Windows 的 Anaconda 安装目录原样复制到 Linux 镜像。运行应用没有第三方 Python 包，故没有人为添加一个空的依赖安装步骤。基础镜像固定以后仍需主动安排升级：更换摘要、保留旧清单、运行同一批查询和恢复实验，通过后再推广。

### 三道验收分别问什么

| 观察层次 | 检查 | 能发现什么 | 仍需谁回答 |
|---|---|---|---|
| 存活（liveness） | `GET /live`，进程能处理请求 | 端口无响应、进程已退出等 | 数据库能否服务要看下一项 |
| 就绪（readiness） | `GET /ready`，实际打开只读库并执行历史查询 | 库路径错误、表不可读、查询无法执行 | 快照是否是比赛那一份要做业务验收 |
| 业务验收 | 按已知时间边界比较全部位置、首次秒和开启位 | 漏行、重复开启、回写首次秒、使用未来事实 | 延迟和并发上限需另做负载试验 |

不要把 `/ready` 做成固定返回200，也不要让每个五秒探针都把全部数据库算一遍哈希。完整性校验在初始化和 API 启动时执行，周期探针只执行小查询。这样遇到文件在运行期间被移走的情况，可以返回503；而正在启动且还没装好数据的服务，不会因为端口刚刚监听就被当成可读。这里数据库连接使用 URI 的 `mode=ro`，路径消失会显式报错，避免创建一份新的空库。

估算探针自身的成本。设有 M 个副本，每个间隔 I 秒探测一次，每次占用数据库连接 c 秒。均匀错开、耗时稳定且忽略调度误差时，每秒约有 M/I 次探测，平均占用连接数约为

```math
q_{\mathrm{probe}}\simeq\frac{M}{I},\qquad
L_{\mathrm{probe}}\simeq\frac{Mc}{I}.
```

60个副本、5秒一次、每次20毫秒，约每秒12次、平均占0.24条连接。如果60个副本都在同一秒醒来，短时并发可以远高于平均值。特别是数据库已经缓慢时，探针也会变慢。健康状态是按实际调度、超时、宽限期和连续失败次数更新的，不能承诺磁盘在某一秒失效后立刻显示红色。Compose 的依赖条件可用于启动顺序；服务运行后依赖失效，客户端仍需自行处理错误和重连。Docker 的 unhealthy 标记本身也没有“自动修好数据”的语义。[Compose 启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)

### 把权限写成可检查的设置

本章镜像以数值 UID、GID 10001运行。构建时先创建具有相应所有权的 `/state` 目录，使初始化器能在新卷写入；API 使用同一镜像但只读挂载该卷。已有卷的权限可能来自过去的部署，因此第一次启动应检查实际挂载的所有者。遇到 `permission denied` 时先核对有效 UID、挂载模式和父目录权限。整库设成任何人可写会扩大能更改金融证据的范围，还可能掩盖“本应只读的 API 在写库”这一真正问题。

Compose 为三个角色都设置只读根文件系统，移除额外 Linux capabilities，禁止通过执行程序提升权限。解释器不写 `.pyc`，服务绑8080高端口。数据库读者不需要访问原始输入绑定目录，审计客户端甚至不需要挂数据卷；它应从接口观察系统，就像真实使用者。将来若引入凭据，应按运行角色注入，并区分可读范围，避免将凭据复制到镜像或记录在交付清单。这里是无需凭据的本机教学服务。

镜像文件和上下文允许清单如下。唯一复制的业务文件是下一节的 `snapshot.py`。

```dockerfile
FROM python:3.13-slim-bookworm@sha256:1284ed9f6807edb3fb05db99bce501971395b964ea445bc6d19d4eb5712ffeb6
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN install -d -o 10001 -g 10001 /state
COPY snapshot.py /app/snapshot.py
USER 10001:10001
ENTRYPOINT ["python", "/app/snapshot.py"]
```

```text
*
!Dockerfile
!snapshot.py
```

这两份文件放在同一构建目录。`ENTRYPOINT` 的数组形式直接把启动参数交给 Python；Compose 的 `command` 只补角色参数。若 ENTRYPOINT 已包含解释器和脚本，command 又重复写一遍 Python，程序会把第二个解释器名字当作业务动作。遇到这种启动即退出的问题，先把最终参数逐项展开，比调整健康检查的等待时间更有效。

## 40.3 本地多服务编排与数据持久化

### 用哪一刻的四份库制作快照

四个数据库分别保存接入收据、特征发布、状态事实和预警判读。复制正在写入的四个文件可能获得四个不同时刻的世界；SQLite 若在使用预写日志，只复制主文件还可能遗漏已提交的内容。本章先运行第39章的提交后退出实验，等恢复完成、投递义务归零、上游停止写入，再逐库调用 SQLite 在线备份接口导出。四份库之所以属于同一业务切面，是因为这一段时间业务状态保持不变；备份接口对单个库提供的一致读取，不能自行扩展为四库全局事务。[Python sqlite3 备份接口](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)

如果平台不能暂停写入，可以让每个子流在明确的业务位置建立检查点，把依赖位置与快照一起登记。恢复时先装载各自快照，再从记录的位置回放，直到目标业务边界完成；某些接口在追平前只能标注旧版本。只在四个文件名上都写同一天日期，无法证明“预警事项所引用的特征版已经在备份里”。

准备程序只调用前章已验证的 `after` 路径，在新的临时目录运行，导出至新的目标目录，拒绝覆盖已有包。给每个文件计算 SHA-256，把文件名和摘要写入 manifest。哈希可以发现文件和清单不匹配；若有人同时替换全部文件与清单，单靠同目录哈希无法证明来源。跨组织交换时可经可信渠道分发清单摘要或验签，并保留上游来源与代码提交。本例信任本机准备程序，使用固定七个历史查询再作语义复核。

```python
"""Produce a sealed teaching snapshot from the chapter 39 after-commit run."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from snapshot import NAMES, digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch39"))
from workflow_lab import experiment


def prepare(log, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp)
        run, bundle = root / "run", root / "bundle"
        run.mkdir()
        bundle.mkdir()
        experiment(log, run, "after")
        hashes = {}
        for name in NAMES:
            with closing(sqlite3.connect((run / name).as_uri() + "?mode=ro", uri=True)) as src:
                with closing(sqlite3.connect(bundle / name)) as dst:
                    src.backup(dst)
            hashes[name] = digest(bundle / name)
        manifest = {"format": 1, "case": "ch39-after", "files": hashes}
        (bundle / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf8")
        bundle.rename(destination)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
```

### 安装应能重做，服务应能换掉

初始化器先校验输入，向命名卷内一个新目录复制，再核对副本。验证通过后才把完整目录改名成 `current`。临时目录与目标在同一卷，单个发布者使用一次目录改名完成可见性切换。若进程在改名前退出，读者不会把半份快照当成 current；实际硬退出可能留下临时目录，应在确认没有活动初始化器后单独回收。若改名后、向外报告成功前退出，下一次安装重新验证 current，内容相同就返回 reused。这是第39章“提交后丢回执”的文件系统版本。这个方案面向一个初始化者和不可变快照；同时在线替换多版本、断电落盘保证、跨文件系统移动都需要专门设计，不能从一次改名推得。

API 启动时校验快照清单，之后只以只读连接查询 `alert.db`。看清 SQL 的条件：要复现“判读已经登记”的历史，筛选 `seen<=at`。若换成报告可见秒，第86422秒便会提前展示到86425秒才登记的位置4。审计客户端按完整的预期三元组核对七个时点，既检查那项是否出现，也检查重放有没有改动首次秒。它是进程外部的读者，无须接触数据库。

```python
"""Install once, serve read-only, and audit the chapter 39 snapshot."""
import hashlib
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

NAMES = ("source.db", "feature.db", "state.db", "alert.db")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(folder):
    m = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    if m["format"] != 1 or m["case"] != "ch39-after" or set(m["files"]) != set(NAMES):
        raise ValueError("unexpected snapshot contract")
    for name in NAMES:
        if digest(folder / name) != m["files"][name]:
            raise ValueError("digest mismatch: " + name)
    return m


def install(seed, state):
    expected = verify(seed)
    state.mkdir(parents=True, exist_ok=True)
    target = state / "current"
    if target.exists():
        if verify(target) != expected:
            raise ValueError("existing volume belongs to another snapshot")
        return "reused"
    with TemporaryDirectory(dir=state) as tmp:
        draft = Path(tmp) / "bundle"
        draft.mkdir()
        for name in (*NAMES, "manifest.json"):
            shutil.copyfile(seed / name, draft / name)
        if verify(draft) != expected:
            raise ValueError("source changed during install")
        draft.rename(target)
    return "installed"


def report(folder, at):
    uri = (folder / "alert.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute("SELECT pos,seen,opened FROM history WHERE seen<=? ORDER BY pos",
                          (at,)).fetchall()
    return {"at": at, "rows": rows}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        req = urlsplit(self.path)
        if req.path == "/live":
            return self.reply(200, {"live": True})
        if req.path not in ("/ready", "/history"):
            return self.reply(404, {"error": "path"})
        try:
            if req.path == "/ready":
                report(self.server.folder, 0)
                return self.reply(200, {"ready": True})
            q = parse_qs(req.query, keep_blank_values=True)
            if set(q) != {"at"} or len(q["at"]) != 1:
                raise ValueError()
            at = int(q["at"][0])
            if not 0 <= at < 2**63:
                raise ValueError()
            result = report(self.server.folder, at)
        except ValueError:
            return self.reply(400, {"error": "at"})
        except sqlite3.Error:
            return self.reply(503, {"error": "store unavailable"})
        self.reply(200, result)

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def audit(base):
    expected = [[0,190,0], [1,193,0], [2,248,1], [3,86420,1], [4,86425,0]]
    for t in (189, 190, 86419, 86420, 86422, 86424, 86425):
        with urlopen(f"{base}/history?at={t}", timeout=3) as r:
            actual = json.load(r)
        if actual != {"at": t, "rows": [row for row in expected if row[1] <= t]}:
            raise ValueError(f"wrong historical answer at {t}")
    print("7 historical probes passed")


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "install":
        print(install(*map(Path, args)))
    elif action == "serve":
        folder = Path(args[0]) / "current"
        verify(folder)
        with ThreadingHTTPServer((args[1], int(args[2])), Handler) as server:
            server.folder = folder
            print("listening", server.server_port, flush=True)
            server.serve_forever()
    elif action == "audit":
        audit(args[0])
    else:
        raise SystemExit("use install, serve or audit")
```

### 编排文件如何表达工作顺序

初始化任务 seed 有成败明确的结束点。api 在它成功完成后启动，校验并打开数据，再由健康探针持续检查。audit 是外部读者，在 api 健康之后运行七个查询并退出。若把三个角色都当成“永远不该退出的守护进程”，一次正确结束的验收反而会触发无意义的重启。反之，若只检查 seed 的进程是否曾经启动，而不看退出码，API 可能在快照尚未发布时就去读 current。

```yaml
x-runtime: &runtime
  image: textbook-ch40:local
  platform: linux/amd64
  read_only: true
  cap_drop: [ALL]
  security_opt: ["no-new-privileges:true"]

services:
  seed:
    <<: *runtime
    build: .
    command: ["install", "/seed", "/state"]
    volumes:
      - type: bind
        source: ${CH40_SEED:?provide snapshot directory}
        target: /seed
        read_only: true
        bind:
          create_host_path: false
      - ledger:/state
  api:
    <<: *runtime
    depends_on:
      seed:
        condition: service_completed_successfully
    command: ["serve", "/state", "0.0.0.0", "8080"]
    volumes: ["ledger:/state:ro"]
    ports: ["127.0.0.1:18040:8080"]
    healthcheck:
      test: ["CMD", "python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/ready', timeout=2).close()"]
      interval: 5s
      timeout: 3s
      retries: 3
      start_period: 5s
  audit:
    <<: *runtime
    depends_on:
      api:
        condition: service_healthy
    command: ["audit", "http://api:8080"]
volumes:
  ledger: {}
```

四个文件和允许清单均在[本章代码目录](./code/ch40)。以仓库根目录为起点，先用已有 Anaconda 生成输入包。下面给本次实验分配独立目录和 Compose 项目名。在同一 PowerShell 窗口完成后续步骤，保留相同的环境变量，避免第二次运行意外选到另一个卷。

```powershell
$lab = (Resolve-Path '教材/code/ch40').Path
$log = Get-ChildItem 教材/code/ch29/runs -Filter log.db -Recurse |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
$runId = [guid]::NewGuid().ToString('N')
$env:CH40_SEED = Join-Path $env:TEMP "ch40-seed-$runId"
$env:COMPOSE_PROJECT_NAME = "ch40-$runId"
D:/Anaconda/python.exe -X utf8 "$lab/prepare.py" $log.FullName $env:CH40_SEED
```

若刚克隆仓库，先按[第29章](./29_第29章_消息队列、发布订阅与Kafka接入.md)生成 `log.db`。准备时会打印第39章的工作流验证结果。历史文件和 Docker 构建上下文分开，故重做输入包不必重新安装解释器。Docker 主机需要可用的 Linux 容器引擎、Compose v2，并能取得固定摘要的镜像或已有本地缓存。以下命令是该环境上的验收入口。

```powershell
docker version
docker compose version
docker compose -f "$lab/compose.yaml" config
docker compose -f "$lab/compose.yaml" build seed
docker compose -f "$lab/compose.yaml" up -d api
docker compose -f "$lab/compose.yaml" run --rm audit
docker compose -f "$lab/compose.yaml" ps -a
Invoke-RestMethod 'http://127.0.0.1:18040/history?at=86422' | ConvertTo-Json -Depth 5
```

请先核对 config 展开的绑定源、项目名和 API 的只读卷。初次安装预期 seed 正常退出，api 健康，audit 打印 `7 historical probes passed`。若宿主18040端口已占用，只需修改映射左侧的宿主端口并同步宿主查询地址；审计服务与健康探针仍用容器端口8080。用下面的第二次验收区分“同一个容器重新启动”与“创建新容器后仍读到原结果”。

```powershell
$oldApi = docker compose -f "$lab/compose.yaml" ps -q api
$oldVolume = (docker inspect $oldApi | ConvertFrom-Json).Mounts | Where-Object Destination -eq /state | Select-Object -ExpandProperty Name
docker compose -f "$lab/compose.yaml" up -d --no-deps --force-recreate api
$newApi = docker compose -f "$lab/compose.yaml" ps -q api
$newVolume = (docker inspect $newApi | ConvertFrom-Json).Mounts | Where-Object Destination -eq /state | Select-Object -ExpandProperty Name
if (-not $oldVolume -or $oldVolume -ne $newVolume) { throw 'State volume changed' }
if ($oldApi -eq $newApi) { throw 'API instance was not replaced' }
docker compose -f "$lab/compose.yaml" run --rm audit
docker compose -f "$lab/compose.yaml" down
```

普通 down 结束本次项目的容器与网络，命名卷可以供同一项目下次使用。初学者容易在两种互相相反的情况里误判：换了容器 ID 便以为数据必丢；换了项目名却以为同名的 `ledger` 仍指上一份卷。排查时记下**实际容器 ID、实际卷名、实际清单身份和历史查询结果**。同一快照可以重新初始化出相同的历史结果，因此单凭返回值相同也不能证明物理卷就是原来那一份。要证明使用同一卷，可在重建前后用 `docker inspect` 对两个在运行时取得的容器记录其 Mounts 中 `/state` 对应的 Name；重建前应先取旧实例的挂载信息。

### 本机运行结果及其边界

本机 Windows 和 Ubuntu 24.04 WSL 中未找到可用的 Docker、Podman 或 nerdctl 命令，也未发现检查的常用引擎套接字。因此本轮没有安装运行时或拉取镜像层。基础清单摘要已通过官方镜像仓库元数据核对，Compose 文件用已有 PyYAML 解析并核对三个服务。Docker 构建、Linux UID 与卷权限、Compose DNS 和真实容器替换仍待有引擎的主机验收。下面是本轮实际完成的应用层对照；在现有机器上可以不经 Docker 复现它。

```powershell
$state = Join-Path $env:TEMP "ch40-state-$runId"
D:/Anaconda/python.exe -X utf8 "$lab/snapshot.py" install $env:CH40_SEED $state
D:/Anaconda/python.exe -X utf8 "$lab/snapshot.py" serve $state 127.0.0.1 18040
```

最后一条会在前台服务。在另一窗口从仓库根目录运行 `D:/Anaconda/python.exe -X utf8 教材/code/ch40/snapshot.py audit http://127.0.0.1:18040`。结束第一个服务进程，保留 `$state`，再执行 install、serve 和 audit。本轮自动验收使用操作系统分配的临时端口，做了两次独立进程启动与真实 HTTP 请求。

| 操作 | 本机实测 | 它检验的性质 |
|---|---|---|
| 首次安装、对同一目录再安装 | `installed`，后续 `reused` | 已封存版本可重复挂接 |
| 更换 API 进程，两次完整审计 | 各7/7通过 | 读者结果依赖持久快照，进程内存可丢弃 |
| 第86422秒查询 | 位置0、1、2、3；位置3首次秒86420，开启位1 | 不提前使用位置4 |
| 第86425秒查询 | 增加位置4，首次秒86425，开启位0 | 持续达标没有再开一次 |
| 在实验副本临时移走预警库 | `/live` 返回200，`/ready` 返回503 | 探针能区分进程存活与数据可读 |
| 非法截止秒、未知路径 | 分别400、404 | 调用错误可区分于存储错误 |
| 在输入包副本末尾改动一个字节，再尝试安装 | 拒绝并指明 `alert.db` 摘要不符，原 current 仍通过校验 | 拒绝损坏输入且保住已安装快照 |

本次四份备份文件大小为源库16384、特征库16384、状态库12288、预警库12288字节，合计57344字节，即56 KiB，不含清单。准备包与卷各存一份便约占112 KiB，加上文件系统元数据、临时副本和老版本还会增加。不能根据样本只有五次判读，就把整套系统容量估为五行 JSON 的长度。生产库还会有索引、日志、页内空闲、备份保留和压缩等因素。

### 从答辩故障现象反推排查顺序

**宿主能访问，但审计容器报连接拒绝。** 先确认 audit 是否把地址误写为 localhost，再查服务是否同网、端口是否为容器侧8080、api 是否监听所有容器接口。宿主端口发布成功只能说明宿主路径的一部分通了。用容器内真正的客户端对同一端点做审计，比只展示宿主浏览器截图更有说服力。

**挂卷后报无权访问。** 先看错误发生在 seed 写临时目录，还是 api 读快照。前者检查卷目录的权限和初始化用户；后者检查挂载点、快照子目录的遍历权限和文件可读性。把 API 改成 root 既不能解决错误卷名，也会使以后绕过权限的行为难以察觉。若目录确需修复，应对已识别的卷作一次明确的维护操作，再恢复常规运行身份。

**就绪检查通过，业务审计失败。** 这很可能是有表、能查、但读错了历史。检查请求实际的截止时刻、清单身份、查询用 seen 还是 visible，以及旧接口是否仍在另一个端口响应。若七个边界点都正确，仍只能说明这个有限样本通过；加入并发读、磁盘配额、跨机恢复或长日志时要各设计新的验收问题。

**升级后需要回退。** 先确定变的是代码、数据格式还是数据版本。旧镜像回退只能恢复旧代码。若新程序已不可逆地改了卷内表结构，启动旧镜像可能马上失败。本章采用不可变输入和只读 API，便于旧版本按原清单验证。对需要迁移的写服务，可先增加兼容字段、双版本读取、小范围验证，再切换写入；同时保留可恢复的数据副本与迁移记录。一次 compose up 成功不足以证明回退路线可走通。

## 本章总结

容器可替换的前提是把可丢弃的运行状态和有审计价值的业务历史放在合适位置。镜像提供运行程序与默认设置，卷保留独立生命周期的数据，服务名解决同网定位，健康探针回答进程能否接受工作，业务审计才回答甲窗究竟何时开启了事项。本章所有检查最终落在同一条记录上：位置3首次秒86420，位置4首次秒86425。只要把后者提前展示，即使镜像构建成功、端口可访问、进程持续存活，竞赛系统仍然答错了金融问题。

## 分层练习与详细参考答案

**1．基础理解。** 同学A在 API 容器的普通路径写了一份数据库，停止并启动同一容器，记录还在。她由此断定卷配置正确。设计一个能反驳这项结论的实验。

**解。** 在可写根文件系统的独立教学实例上，即使完全不挂卷，停止再启动也可能保留普通路径里的文件。因此这组现象不能区分两种机制。先记下旧实例 ID 和目标路径的挂载来源，再用同一镜像创建不同实例，检查新实例的挂载来源及历史记录。对本章只读 API，试图写普通镜像路径还应直接失败。持久化验收至少需要换实例身份、核对存储身份、复查业务内容三个观察量。

**2．空间推导。** 四个版本共享一个150 MiB基础层，每版新增5 MiB独有层。另有两个各80 MiB的命名卷。如果报告“总共170 MiB”，遗漏了什么？若每个版本各多了一份独有的40 MiB输入层，估计又是多少？

**解。** 150+4×5=170 MiB只估了镜像层。两个卷再加160 MiB，合计330 MiB。若四份输入层内容确实各不相同，还要加4×40=160 MiB，总计490 MiB。这里用相同未压缩口径且忽略缓存与元数据。不能把镜像仓库显示的压缩下载体积与数据库文件大小直接作同口径加减。

**3．网络诊断。** 宿主映射改为 `127.0.0.1:19040:8080`。请分别写出宿主、API 健康探针、审计容器应访问的历史或就绪地址。更换宿主端口能否修复容器内错误的服务名？

**解。** 宿主可访问 `http://127.0.0.1:19040/history?at=86422`。API 内探针仍访问 `http://127.0.0.1:8080/ready`。审计容器仍访问 `http://api:8080/history?at=86422`。三者分别经过宿主映射、本实例回环和 Compose 网络。若服务名写错，应改内部目标或服务别名并检查两个服务是否共享网络；更换宿主映射不会修复内部解析。

**4．依赖与重现。** 两队用了同一 Git 提交、同一镜像标签和同一随机种子，报告中的判读秒不同。按成本由低至高列出你会核对的证据。

**解。** 先取两队的输入清单和查询截止，比较原始文件摘要、报告身份和判读时间字段。再核对实际运行的镜像 ID、基础镜像摘要、目标平台以及展开后的挂载、规则配置和时钟约定。最后再检查运行库、CPU 数值差异、并发调度与故障注入时刻。若 A 运行的是第39章提交前退出，B 运行的是提交后退出，两者完全可以产生相同的五个开启位却有不同的首次秒。对于这个例子，调整随机种子无法解决根因。

**5．编程与时钟。** 将 `report` 中的筛选字段从 `seen` 改为 `visible`，保持 SELECT 返回字段不变。七个探测点中，手算至少哪几个会失败。为什么只验终态会漏掉它？

**解。** 在86419秒，两个修订的公开秒都已到，正确的两个首次登记秒却都还没到，因此错误程序多出3、4。在86420、86422、86424秒，正确结果有3而没有4，错误程序已返回4。86425秒及之后两行都出现，终态恢复一致。189秒及190秒不受这项变更影响。于是七个点中四个会失败。可先在 sqlite3 的只读连接对照 `SELECT pos FROM history WHERE visible<=?` 与 `SELECT pos FROM history WHERE seen<=?`，找出第一个不同的位置，再追它的业务版本。

**6．健康检查预算。** 120个副本每3秒检查一次，每次占连接0.05秒。求平均探测率和连接占用。若依赖故障后每次查询都等到2秒超时，继续沿用平均占用的正常值会出现什么误判？

**解。** 正常检测率约40次每秒，占用约40×0.05=2条连接。若仍然维持该发起速率，2秒等待对应约80个在途探测，比正常多了40倍。若实现是在每次探测完成后再等3秒，实际发起率还会下降，需要按真实调度重算。无论哪种策略，都应检查并发峰值、失败后的等待和被探测库的承受能力。仅看正常状态每次查询很快，容易漏掉故障自我放大的风险。

**7．快照与恢复。** 假设状态库已经标明位置3投递完成，但备份的预警库只到位置2。四份文件分别校验都成功。能否据此发布该快照？如何修复？

**解。** 文件字节可能都完好，但这不是一个可安全接续的业务边界。恢复后若发送方只处理未完成项，位置3可能不再重投。应核对发送端确认位置和接收端连续前缀，选一组匹配的检查点，或用不可变事件重放并通过接收端幂等事务补齐。记录恢复实际发生时间；不能把事后补上的行伪装成当时确实已向用户展示。若只为研究生成假想状态，应明确是重建结果。正确的哈希能回答文件是否被改动，业务对账才能回答几份文件能不能放在一起。

**8．工程取舍。** 有人提议把四库直接 COPY 到镜像中，让答辩电脑只需获得一个交付物。什么时候可以接受，什么时候应保留独立卷？

**解。** 若内容是允许公开、规模很小、永不写入的一份课程示例，并愿意让数据和代码同步发版，把只读样例放入镜像可以简化演示。若数据需要授权、盘中不断追加、要独立备份，或不同队伍用同一代码读不同时间切片，将数据分开更合适。还要考虑镜像历史与分发目的地：之后从文件系统视图删除的数据可能仍在已分发层中。无论选哪个方案，均需写明数据来源与版本，用同一组查询验收结果。

**9．编程与故障注入。** 初始化第一次已经成功。再把输入包副本中 `alert.db` 的末尾增加一个字节，重复安装。应检查哪三件事？若只查“命令报错了”，会漏掉什么？

**解。** 第一，校验应指出损坏的是 `alert.db`。第二，原目标卷里的清单及四个文件应仍能通过校验。第三，从原服务查询86422秒仍能得到四行且位置3的首次秒不动。若安装器先清空旧 current，再校验输入，它同样可以报出正确的错误，却破坏了可读服务。本章先校验输入，再接触目标。另一项独立故障是旧 current 自身被破坏；即使输入完好，也不能直接输出 reused，应该报告现有快照需恢复。

**10．开放式设计。** 评委要求把系统搬到另一台 Linux 主机，允许10分钟恢复，最多损失最近30秒输入。提交一份可验收的迁移方案。

**参考解。** 先约定恢复时间目标（Recovery Time Objective，RTO）从何时起算，到何种服务成功为止，恢复点目标（Recovery Point Objective，RPO）针对哪条输入流的哪些已接受记录。将固定平台镜像预置或计入拉取时间；另备不可变快照和快照后日志，按同一业务边界恢复，检查规则及配置后再开放流量。计时包括检测、获取制品、装载数据、回放、就绪、业务核验与切换。用最后成功接入的位置和恢复后连续位置比对真实缺口，按输入可用时间算数据损失。若四库备份间隔十分钟又没有后续日志，仅有同名卷无法证明30秒RPO。验收要模拟原主机不可用，防止试验无意间继续读取原盘。按目标口径、可获取的制品、跨库边界、时间与缺口实测、失败回退各2分。

## 推荐教材与延伸阅读

- Michael Irwin，Docker Learn，在线课程 *How image layers and the build cache work*。先读镜像共享层和容器可写层，再用本章的空间算例解释删掉容器与删掉镜像的差别，适合初学。[Docker 开放课程](https://docs.docker.com/get-started/docker-concepts/building-images/understanding-image-layers/)
- Docker 项目，持续更新，*Building best practices*，重点 Pin base image versions、构建上下文与缓存。适合能构建第一个镜像之后，检查怎样从随时间移动的标签过渡到受控升级。[官方构建指南](https://docs.docker.com/build/building/best-practices/)
- Docker 项目，持续更新，*Volumes*，重点卷生命周期、挂载到已有目录和只读卷。适合重建实验后回看，解释为什么重启一次不能证明卷接对了。[官方存储文档](https://docs.docker.com/engine/storage/volumes/)
- Docker Compose 项目，持续更新，*Networking in Compose* 与 *Control startup and shutdown order in Compose*。定位服务名发现和依赖条件，用三个调用者的视角核对自己的配置。适合准备多服务联调的读者。[网络](https://docs.docker.com/compose/how-tos/networking/) · [启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)
- Python Software Foundation，Python 3 在线标准库文档，`sqlite3.Connection.backup` 和 URI 连接说明。适合已经理解事务提交后研究复制活库、副本校验和只读打开行为的读者。[SQLite 接口](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)

**续写位置。** 第40章完。第41章从41.1「Pod、Deployment、Service和配置对象」开始。
