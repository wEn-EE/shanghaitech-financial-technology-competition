# 第40章　Docker容器化与可复现环境

答辩现场，队友给历史查询服务换了一个新镜像。看板可以打开，右上角的健康指示灯也亮着绿灯。评委想核对昨天的一条预警，便请他查一查，到了第86422秒，甲窗口的复核事项是否已经登记。

假如新程序接上了一份结构完整的空数据库，健康检查仍可能通过。如果程序在新机器上重新生成了这条预警，却把首次登记时间写成了今天，查询昨天的历史时，这条预警也会从列表里消失。

第39章安排过一次进程中断。预警数据库已经提交记录，发送方还没来得及记下确认结果，程序就退出了。在那次实验里，甲窗口的位置3于第86420秒首次登记，乙窗口的位置4要等到第86425秒才登记。因此，评委指定的查询结果中应当有位置3，还没有位置4。

我们把那次实验留下的四个数据库保存成一份快照，再用它重建只读查询服务。换掉进程或容器以后，再次查询同一个截止时刻，就可以检查原来保存的历史有没有发生变化。

读者需要会运行上一章的 Python 示例，知道文件和进程的区别，了解 SQLite 的事务提交、HTTP 状态码及数据的首次可见时间。读者可以从这里开始学习 Docker。股票和黄金的报价以及记录中的模拟时间都来自教材的合成案例。

学完本章，你应当能画出查询程序从哪个目录读取数据、哪些文件随容器一起删除、哪些文件留在宿主机上。拿到另一个团队交付的服务时，你应当能指出它使用的程序、基础镜像、配置与输入数据各是哪一版，还能通过查询分别检验进程是否存活、数据库是否可读和预警历史是否正确。本机的快照实验和 Docker Compose 实验使用相同的业务验收条件。

## 40.1 镜像、容器、层、卷和网络

### 队友收到镜像后，还需要准备哪些材料

假设你把 `snapshot.py` 发给队友。对方要运行这份程序，还要准备 Python 解释器和 SQLite 支持，知道用哪条命令启动服务，以及到哪里找数据库。直接复制整台开发机器，会把许多无关的缓存、个人目录和旧数据库也一起带走。

Docker 镜像（image）保存程序运行所需的文件系统内容，以及默认用户、启动命令等配置。Docker 根据镜像和运行配置创建的实例称为容器（container）。用同一个镜像启动两个容器，就会有两组进程，各自保留自己的运行状态。它们可以共同读取一个只读数据卷，也可以分别使用内容完全不同的数据库。

容器里的程序仍然由操作系统作为进程运行。Linux 的命名空间（namespace）决定进程能够看到哪些其他进程、挂载目录和网络接口。控制组（control group，cgroup）用来计量和限制这些进程使用的资源。运行在同一 Linux 主机上的容器通常共用宿主机内核。

Windows 机器要运行 Linux 容器，还需要一个能提供 Linux 内核的环境，例如虚拟机或适用于 Linux 的 Windows 子系统第二版（WSL 2）。检查环境时，可以分别查找容器客户端、确认它能否连接引擎，再核对引擎支持的操作系统与处理器架构。安装了 WSL 以后，仍然要检查容器引擎是否已经启动。

创建容器时，引擎为它分配实例标识和运行设置。启动容器以后，入口程序才开始执行。停止容器时，进程结束，容器实例和它自己的可写层还留在原处。等到删除这个实例时，它的可写层才会一并释放。

于是，即使从未挂载过数据卷，停止并再次启动同一个容器，也可能读到上一次写入的文件。检验数据能否跨实例保存时，可以在独立的实验环境中记录原容器的标识和挂载信息，再创建另一个容器，核对它读取的存储位置和返回的业务记录。[Docker 的镜像层说明](https://docs.docker.com/get-started/docker-concepts/building-images/understanding-image-layers/) · [Docker 卷文档](https://docs.docker.com/engine/storage/volumes/)

### 为什么在下一层删除文件，原来的镜像仍然占用空间

构建镜像时，一系列文件修改会被保存在不同的只读层里。容器运行时，从下到上叠加各层记录的变化，进程看到的是叠加后的目录。假设构建时先把一个很大的行情文件复制进去，下一层又把它删除。应用打开目录时看不到这个文件，但前一层仍然保留着文件内容。若复制进去的是带口令的配置文件，拿到镜像的人仍有可能从旧层中读到口令。

运行时新建或修改的普通文件通常保存在实例的可写层中。如果把存储卷挂载到某个目录，程序访问这个目录时，读写的就是卷中的内容。

假设本机保存了 n 个版本的镜像，每一版都包含大小为 B 的相同基础层，另有大小为 A 的独有层。按未压缩的大小计算，暂不考虑文件系统和元数据的额外开销。如果每个版本都独立保存，合计需要 n(B+A) 的空间。让 n 个镜像共用一份基础层以后，独有的部分仍需保存 n 份，基础层却少存了 n−1 份。因此共享后的占用量和节省量分别为

```math
S_{\mathrm{shared}}=B+nA,\qquad
S_{\mathrm{saved}}=(n-1)B.
```

若基础层为120 MiB，每版独有的程序占4 MiB，保存三个版本时，独立存放需要 3×(120+4)=372 MiB。共享基础层以后只需 120+3×4=132 MiB，节省的240 MiB 恰好是两份基础层。

若三个容器各自挂载一份不同日期的数据库，这些数据卷还要另外计算。如果每次构建都把整份数据库复制进新的一层，哪怕表里只增加了一条记录，新层也可能要保存整个文件。估算磁盘和网络开销时，还应分别计算镜像压缩后的传输量、解压后的本地占用、构建缓存与运行中数据卷的用量。

构建缓存（build cache）让后一次构建可以复用前面已经完成的步骤。把很少变化的基础环境放在前面，把频繁改动的应用代码放在后面，修改一行查询代码时，通常只需重做靠后的步骤。若在安装依赖以前就执行 `COPY . .` ，连一份无关笔记的修改都可能使后续的安装步骤重新执行。

Docker 构建时可以访问的那批文件称为构建上下文（build context）。本章程序只使用标准库，所以我们把构建上下文限制在一个小目录里，再用 `.dockerignore` 指明允许进入构建过程的文件。比赛数据、用户目录和上游数据库留在这个目录之外。[Docker 构建实践](https://docs.docker.com/build/building/best-practices/)

### 更换容器以后，哪些文件还应保留

| 内容 | 由谁产生 | 本章放在哪里 | 换实例后的预期 |
|---|---|---|---|
| 解释器、标准库、查询程序 | 基础镜像维护者和项目作者 | 镜像只读层 | 相同摘要及项目源码应得到约定的运行内容 |
| 已经封存的四个数据库及校验清单 | 宿主机上的快照准备程序 | 通过只读绑定挂载交给初始化服务 | 可以从原始快照重新安装 |
| 供服务读取的完整快照 | 初始化服务验证后发布 | 命名卷内 `/state/current` | 同一项目重建 API 容器时继续可用 |
| 请求连接、线程、临时变量 | 正在运行的服务 | 进程内存 | 随进程退出而消失，客户端需要重连 |
| 应用日志 | 运行进程 | 标准输出和错误输出 | 保留多久由日志驱动和采集策略决定 |

绑定挂载（bind mount）把宿主机上的指定路径映射到容器内部。实验开始前，宿主机上已经有一份核对过的快照。初始化程序通过只读绑定挂载取得它，可以复制里面的数据库，原始输入仍留在宿主机上。

命名卷（named volume）由容器引擎管理。初始化程序可以写入这块卷，查询服务却只能读取它。两个程序都通过 `/state` 访问数据。若想知道更换实例后数据会不会保留，就要看容器创建时把 `/state` 指向了哪里。挂载还可能遮住镜像中原本位于这个目录下的文件。若程序找不到数据库，应该先检查挂载来源，避免因为路径错误而在空目录里创建一份新库。[Docker 卷生命周期](https://docs.docker.com/engine/storage/volumes/)

把服务搬到另一台机器时，即使创建了同名的数据卷，新卷里也可能是空的。若原主机的磁盘损坏，同盘上的镜像和数据卷还可能一起丢失。为了弄清楚故障后能恢复到哪一笔记录，团队需要在独立位置保留备份，并记录备份已经包含了哪些输入。只读演示可以重新安装封存的快照。持续接收行情的线上服务还要从对应位置重放快照之后到达的事件。

### 浏览器、健康检查程序和审计程序各自访问哪个地址

`127.0.0.1` 是发起连接的程序所在网络环境的回环地址。宿主机上的浏览器访问 `127.0.0.1:18040` ，容器引擎把这个端口收到的连接转发到 API 容器的8080端口。健康检查程序本来就在 API 容器内部，直接访问 `127.0.0.1:8080` 即可。

审计程序运行在另一个容器里。如果它也访问 `127.0.0.1` ，就会把请求发给自己。两个容器接入同一个 Compose 网络以后，审计程序可以通过服务名称访问 `api:8080` 。API 服务监听 `0.0.0.0:8080` ，以便从容器的网络接口接收请求。宿主机发布端口时却绑定 `127.0.0.1` ，把宿主机这一侧的访问入口限制在本机。

容器更换以后，地址可能变化。客户端可以再次解析服务名，找到新的地址并重新建立连接。原有的 TCP 连接仍然属于旧实例。对第38章的连续订阅，看板需要记住最后一条已经可靠处理的记录，从那里接着接收消息。对于这里的只读历史查询，只要仍然访问同一份快照，就可以带上原来的截止时间重新发送 GET 请求。[Compose 网络说明](https://docs.docker.com/compose/how-tos/networking/)

## 40.2 依赖锁定、健康检查与最小权限镜像

### 同一条构建命令为什么可能使用不同的基础镜像

要复现一次查询，接手的同学需要知道程序来自哪个提交、在哪种平台上运行、使用哪个基础镜像、读取哪份数据，以及运行时采用哪些配置。以 `python:3.13-slim-bookworm` 为例，这串文字是镜像的标签。维护者发布安全修复后，标签可以指向更新的内容。同一标签还可能指向一个多平台索引，让不同处理器架构的机器分别选取适合自己的镜像。

内容摘要（digest）用来标识具体的内容。准备这份 Dockerfile 时，我们从 Python 官方镜像仓库查到这个标签对应的 linux/amd64 平台清单摘要，将它直接写入 Dockerfile，同时在 Compose 中指定平台。需要在 ARM 机器上原生运行时，应当选择相应平台的清单并重新验收。如果通过模拟器执行 amd64 指令，比较性能时还要计入模拟带来的开销。[Docker 对固定基础镜像的说明](https://docs.docker.com/build/building/best-practices/#pin-base-image-versions)

确定基础镜像以后，还有构建器版本、项目源码、外部下载内容和构建时刻等因素会影响最终产物。对这个只读查询服务，我们采用一项可以直接核验的复现要求。两边都能查明源文件、基础镜像、运行平台和输入快照的来历，并且在七个指定的截止时间返回逐项相同的历史记录。

如果项目以后加入 NumPy 或模型训练框架，还应保存这些库间接依赖的其他包、对应平台的安装包摘要、模型权重、随机种子和允许的数值误差。这样，当两台机器得到的得分不同时，研究人员可以逐项排查差异。

准备数据的 Windows 主机使用已有的 Anaconda Python 3.13.5 和 SQLite 3.45.3。Linux 镜像中的解释器和 SQLite 由基础镜像提供。两个环境之间交换的是 SQLite 数据文件，使用者通过相同的 HTTP 接口核对查询结果。查询程序只使用 Python 标准库，构建过程中无需另行安装第三方包。

以后升级基础镜像时，应当保留旧清单，换用新摘要，重新执行同一组历史查询和恢复实验，确认结果符合预期以后再扩大使用范围。

### 怎样检查进程、数据库和历史结果

| 检查层次 | 检查办法 | 能发现的问题 | 下一步还要核对什么 |
|---|---|---|---|
| 存活（liveness） | `GET /live`，进程能处理请求 | 端口无响应、进程已退出等 | 数据库能否服务要看下一项 |
| 就绪（readiness） | `GET /ready`，实际打开只读库并执行历史查询 | 库路径错误、表不可读、查询无法执行 | 快照是否是比赛那一份要做业务验收 |
| 业务验收 | 在指定的时间边界逐行比较预警位置、首次登记时间和开启标志 | 漏掉记录、重复开启、改写首次登记时间或提前展示未来的判读 | 通过负载实验另外检查响应时间和并发能力 |

如果 `/ready` 每次都直接返回200，数据库被移走以后，看板还会显示服务正常。若每隔五秒就重新计算所有数据库的摘要，检查过程本身又会占用大量磁盘读写资源。因此程序在初始化和 API 启动时完整核验快照，运行期间只定期执行一次小查询。

程序通过 SQLite 的统一资源标识符（URI）指定 `mode=ro` ，要求以只读方式打开已有文件。运行时若预警数据库被移走，下一次打开数据库就会失败，`/ready` 会返回503，原来的路径上也不会多出一个空数据库。

假设有 M 个副本，每个副本每隔 I 秒检查一次，每次检查占用数据库连接 c 秒。一个周期内有 M 次检查，平均每秒发起 M/I 次。每次需要占用连接 c 秒，因而每秒累计占用的连接时间为 Mc/I 秒。若各次检查均匀错开、耗时稳定，忽略调度误差，可以写出平均探测频率和平均占用的连接数。

```math
q_{\mathrm{probe}}\simeq\frac{M}{I},\qquad
L_{\mathrm{probe}}\simeq\frac{Mc}{I}.
```

例如，60个副本每5秒检查一次，每次占用连接20毫秒。平均每秒发起 60÷5=12 次检查，平均占用 12×0.020=0.24 条连接。这里的0.24表示一段时间内的平均占用量。若60个副本恰好同时开始检查，在最初的20毫秒里，它们就可能同时占用60条连接。

数据库变慢以后，每次检查占用连接的时间也会增加。服务何时被标为异常，还取决于检查的调度间隔、超时时间、启动宽限期和连续失败次数。Compose 可以根据健康状态安排依赖服务的启动顺序。运行期间若数据库失效，应用仍要处理错误和重连，维护人员也要查明健康状态变为 `unhealthy` 的原因。[Compose 启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)

### 把权限写成可检查的设置

镜像中的程序以用户编号（UID）10001和用户组编号（GID）10001运行。构建镜像时，先创建归这个用户所有的 `/state` 目录，供初始化程序向新卷中写入数据。API 服务虽然使用同一个镜像，挂载这个卷时却只有读取权限。

如果挂载的是过去用过的卷，实际文件所有者可能仍是以前的运行账号。遇到 `permission denied` 时，应当先查看当前进程的用户编号、卷的挂载方式以及上级目录是否允许这个用户进入，再判断应该修改哪一处权限。若把所有数据库都改成任何人可写，本应只读的查询程序即使误写了文件，也容易被忽略。

Compose 为三个服务都设置了只读的根文件系统，移除额外的 Linux 权限，并限制程序在执行过程中取得更高的权限。解释器不写 `.pyc` 缓存文件，查询服务监听8080端口。API 服务只读取已经安装的快照，原始输入目录只交给初始化程序。审计程序通过 HTTP 查看结果，就像浏览器一样，连数据卷也无需挂载。若以后需要使用访问凭据，可以按各个服务的职责分别提供，避免把它们打进镜像或写在公开的交付清单里。

Dockerfile 和 `.dockerignore` 共同限定构建时使用的文件。复制到镜像里的业务程序只有 `snapshot.py` 。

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

把这两份文件放在同一个构建目录中。`ENTRYPOINT` 采用数组形式，已经指定了 Python 解释器和脚本。Compose 的 `command` 只需补上这个服务要执行的操作和参数。若在 `command` 里再写一遍 Python，脚本收到的第一个操作名就会变成解释器的名字，程序可能一启动就退出。这时可以把两处配置拼成完整的参数列表，核对脚本实际收到的第一项内容。

## 40.3 本地多服务编排与数据持久化

### 怎样让四个数据库保存同一时刻的业务进度

四个数据库分别保存行情接收记录、特征发布记录、市场状态判读和预警历史。假设我们先备份预警库，随后一条消息成功送达，发送方把它标成已发送，最后才备份发送方的数据库。恢复时，发送方以为消息已经送达，接收方却找不到它。即使两个文件各自都没有损坏，合起来仍会缺少一条记录。

如果 SQLite 正在使用预写日志，只复制主文件还有可能漏掉尚未写回主文件的提交。实验先运行第39章的提交后退出案例，等恢复完成、所有待发送记录都得到确认、各个服务停止写入，再逐个调用 SQLite 在线备份接口。备份接口为每个数据库提供一致的读取。四份备份能反映相同的业务进度，是因为整个备份期间没有新的写入。[Python sqlite3 备份接口](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)

持续接收行情时，平台可以让各条输入流在指定位置建立检查点，记录每份快照已经处理到哪里，以及它依赖上游的哪些版本。恢复时先装载快照，再从这些位置继续重放。只有当某条预警引用的特征版本已经恢复、对应的预警登记也已经完成，才能把这部分历史作为完整结果开放查询。在此之前，页面应当注明当前可以核实到哪个版本。

准备程序选择第39章的 `after` 情形，在临时目录里重新运行实验，把快照导出到一个新目录。如果目标目录已经存在，程序会停止，以免覆盖原有快照。随后，它给每个文件计算 SHA-256 摘要，将文件名和摘要写入清单。

以后重新计算文件摘要，就能发现文件是否与清单相符。如果文件和清单一起被替换，两者仍可能互相匹配。因此跨团队交付时，还要通过可信渠道取得清单摘要或验证签名，并保存上游数据来源与代码提交记录。实验由本机程序生成清单，另外用七个已知的查询结果核对业务内容。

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

### 安装过程如何应对中途退出

初始化程序先校验输入，再把文件复制到命名卷中的一个新目录。核对副本无误后，程序才把整个目录改名为 `current` 。临时目录与目标目录位于同一个卷上，只有一个程序负责安装。查询程序始终从 `current` 读取数据。

如果进程在改名以前退出，复制到一半的目录还没有取得 `current` 这个名字。突然退出留下的临时文件，可以在确认没有安装程序仍在使用它们以后再清理。如果改名已经完成，进程却在报告成功以前退出，下一次安装会重新核验 `current` 。内容一致时，程序返回 `reused` ，沿用已经安装的快照。

这与第39章中数据库已经提交、发送方却没有收到回执的情形很相似。现在可以依据目标目录及其内容判断上一次安装进展到了哪一步。若有多个安装程序同时发布、需要跨文件系统移动数据，或者要求在突然断电以后也保证写入持久，就要单独设计并验证相应的恢复过程。

API 启动时核对清单，随后以只读方式查询 `alert.db` 。SQL 里的 `seen<=at` 表示只返回截至指定时刻已经在预警库登记的判读。位置4的特征在第86410秒已经发布，预警库却到第86425秒才登记。如果改用特征的发布时间筛选，查询第86422秒的历史时就会提前看到位置4。

审计程序从数据库外部发出七次 HTTP 查询，逐项比较返回的位置、首次登记时间和开启标志。它既能发现某一条记录提前出现，也能发现恢复过程中把首次登记时间改成了重放时间。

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

初始化服务 `seed` 负责安装快照，完成以后应当正常退出。查询服务 `api` 等到 `seed` 的退出码表明安装成功，才会启动并检查数据库。审计服务 `audit` 等到 `api` 通过健康检查，再像外部用户一样发出七次查询，核对结果以后退出。

这三个容器只有查询服务需要持续运行。如果规定每个进程一退出就重启，审计程序每次正确完成任务以后反而会被重新启动。反过来，如果只要求 `seed` 已经启动就立即运行 `api` ，查询程序可能在快照还没有安装好时就去读取 `current` 。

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

准备程序、查询脚本和容器配置都放在[本章代码目录](./code/ch40)中。从仓库根目录开始操作，后面的命令需要在同一个 PowerShell 窗口中运行。这样，快照目录和 Compose 项目名在两次检查期间就能保持一致。

如果是刚克隆的仓库，请先按[第29章](./29_第29章_消息队列、发布订阅与Kafka接入.md)生成 `log.db` ，再运行准备程序。程序会找到最近生成的教学日志，重做第39章的工作流检查，并把这次的快照保存到单独的目录中。

```powershell
$lab = (Resolve-Path '教材/code/ch40').Path
$log = Get-ChildItem 教材/code/ch29/runs -Filter log.db -Recurse |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
$runId = [guid]::NewGuid().ToString('N')
$env:CH40_SEED = Join-Path $env:TEMP "ch40-seed-$runId"
$env:COMPOSE_PROJECT_NAME = "ch40-$runId"
D:/Anaconda/python.exe -X utf8 "$lab/prepare.py" $log.FullName $env:CH40_SEED
```

历史数据库保存在构建上下文之外。只更新输入快照时，查询程序可以继续使用已有的镜像。在 Docker 主机上运行下一组命令，需要可用的 Linux 容器引擎和 Compose v2，还要能从本地缓存或镜像仓库取得指定摘要的基础镜像。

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

执行 `config` 以后，核对展开的宿主机目录、项目名称和 API 的只读数据卷。初次安装时，预期 `seed` 正常退出，`api` 进入健康状态，`audit` 打印 `7 historical probes passed` 。若宿主机的18040端口已被占用，修改端口映射中左侧的宿主机端口，并同步修改浏览器使用的地址。审计服务和健康探针仍然使用容器内的8080端口。

第二次验收要换掉整个容器。先保存旧容器的标识和挂载的卷名，再强制创建新容器。等新容器启动以后，核对容器标识已经改变、实际挂载的卷名仍然相同，最后重新运行审计。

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

这里的 `docker compose down` 会清理本次项目的容器和网络，命名卷仍然留给同一项目下次使用。如果换了项目名，配置中同样写着 `ledger` ，实际创建的卷名却可能已经改变。

从同一份快照重新安装到一个新卷，也能得到和原来相同的七个查询结果。若要知道程序是否沿用了原来的卷，就要在旧容器仍然存在时，用 `docker inspect` 取得它的挂载信息，找到 `Mounts` 中目标路径为 `/state` 的那一项。将这项的 `Name` 和新容器挂载的卷名作比较，就能把重新安装和沿用旧卷两种情况区分开。

### 本机运行结果及其边界

编写本章时，本机 Windows 环境和运行 Ubuntu 24.04 的 WSL 环境都没有可用的 Docker、Podman 或 nerdctl 命令，检查过的常用引擎套接字也没有提供服务。我们通过官方镜像仓库的元数据核对了基础镜像清单摘要，用已有的 PyYAML 读取 Compose 配置并核对三个服务。镜像构建、Linux 用户权限、卷的挂载、服务名称解析和容器替换仍需要在具备容器引擎的机器上验证。

独立运行的 Python 程序可以先检验快照安装和历史查询。执行以下命令时，仍使用前面准备好的输入目录。

```powershell
$state = Join-Path $env:TEMP "ch40-state-$runId"
D:/Anaconda/python.exe -X utf8 "$lab/snapshot.py" install $env:CH40_SEED $state
D:/Anaconda/python.exe -X utf8 "$lab/snapshot.py" serve $state 127.0.0.1 18040
```

最后一条命令会启动服务并持续占用当前终端。另开一个 PowerShell 窗口，从仓库根目录运行 `D:/Anaconda/python.exe -X utf8 教材/code/ch40/snapshot.py audit http://127.0.0.1:18040`。第一次审计通过以后，停止第一个服务进程，保留原来的数据目录 `$state`，再依次执行安装、启动和审计命令。自动验收时由操作系统分配临时端口，先后启动两个独立进程，分别向它们发出真实的 HTTP 请求。

| 操作 | 本机实测结果 | 核对的内容 |
|---|---|---|
| 在空目录中安装，再向同一个目录安装一次 | 第一次返回 `installed` ，第二次返回 `reused` | 输入内容相同时，可以继续使用已安装的快照 |
| 更换 API 进程，分别完成一次审计 | 两轮各有七次查询通过检查 | 新进程从原有快照中读到了相同的历史 |
| 查询截至第86422秒的历史 | 返回位置0、1、2、3。位置3在第86420秒首次登记，并新开了复核事项 | 此时还看不到位置4 |
| 查询截至第86425秒的历史 | 新增位置4。它在第86425秒首次登记，开启标志为0 | 乙窗口此前已经触发预警，这次修订没有再开一项复核任务 |
| 在实验副本临时移走预警库 | `/live` 返回200，`/ready` 返回503 | 探针能区分进程存活与数据可读 |
| 给出无效的查询截止时间，随后访问未知路径 | 分别返回400和404 | 两种请求错误与数据库访问失败时的503可以分开处理 |
| 在输入包副本中改动一个字节，再次尝试安装 | 程序指出 `alert.db` 的摘要与清单不符。原来的 `current` 目录仍然通过校验 | 安装程序拒绝损坏的输入，并保留原来的可读快照 |

这次导出的行情库和特征库各占16,384字节，状态库和预警库各占12,288字节，合计57,344字节，换算为56 KiB。若原始快照和安装到卷里的副本各保留一份，光是这些数据库文件就需要112 KiB。清单、临时副本和文件系统元数据还会另外占用空间。

看板只展示了五条判读，数据库却还要保存输入行情、接收记录、特征和索引。估算正式部署的容量时，还要考虑数据库的页内空闲空间、日志增长、备份保留期限和压缩方式。

### 按故障发生的位置排查

浏览器从宿主机访问正常，审计容器却报告连接被拒绝时，先看审计程序把请求发往哪里。若目标写成了 `localhost` ，程序实际上在连接自己。若目标已经是 `api` ，再检查两个服务是否接入同一个网络、请求是否使用容器内的8080端口，以及查询服务是否在容器的网络接口上监听。

挂载数据卷以后出现权限错误时，先查看是 `seed` 写入临时目录失败，还是 `api` 读取快照失败。前者需要核对卷目录的所有者和初始化程序的运行账号，后者还要检查挂载点、沿途各级目录的访问权限和数据库文件的读取权限。确认卷名和目录无误以后，再为相应的账号修正权限，继续用原来的普通用户运行查询服务。

就绪检查已经通过，业务审计却失败，往往意味着程序能打开数据库，却读到了另一段历史。可以先查请求中的截止时间，再核对快照清单和实际使用的筛选字段，看看程序读的是 `seen` 还是 `visible` 。若机器上还有旧版服务，也要检查客户端连接的是哪个端口。七个截止时间用来验证历史查询。并发读取、磁盘用尽和跨机器恢复等情况需要另外设计测试。

准备回退时，先核对这次升级改了哪些内容。只改了查询程序，可以尝试重新启动旧镜像。如果新版程序已经修改了卷中的表结构，旧版程序可能一启动就读不懂新表。这里的 API 只读，原始快照也保留了下来，所以可以按旧清单重建。对需要迁移数据的写入服务，可以先增加兼容字段，让新旧两个版本都能读取，经过小范围验证后再切换写入方式。迁移前保留可恢复的副本，随后用这份副本实际演练一次回退。

## 本章总结

用同一个镜像启动新容器以后，原进程里的连接和临时变量会消失。命名卷里保存的快照却可以交给新的查询进程继续使用。健康检查会告诉我们进程是否仍在响应、数据库能否读取。要回答答辩开头的问题，还要查出位置3和位置4分别在什么时候登记。

位置3在第86420秒登记，位置4在第86425秒登记。评委要求查到第86422秒，因此甲窗口的复核事项已经出现，乙窗口刚刚发布的那次修订还不在这次查询结果里。这也给下一章核对不同服务器返回的历史提供了依据。

## 分层练习与详细参考答案

**1．基础理解。** 一位同学在容器的普通目录中保存了一份数据库，停止并重新启动同一个容器后，记录还在。怎样进一步检查这份数据库是否保存在数据卷中？

在允许写入根文件系统的独立实验容器中，即使完全没有挂载数据卷，文件也可能随着容器的可写层一起保留下来。因此要先记下旧容器的标识和数据库所在路径的挂载来源，再用同一个镜像创建另一个实例，比较两次挂载的卷名，最后查询同一条历史记录。若数据库一直写在旧实例自己的可写层里，新实例就读不到它。按本章的只读 API 配置，程序一开始就无法向普通镜像目录写入数据库。

**2．空间推导。** 四个版本共享一个150 MiB基础层，每版新增5 MiB独有层。另有两个各80 MiB的命名卷。如果报告“总共170 MiB”，遗漏了什么？若每个版本各多了一份独有的40 MiB输入层，估计又是多少？

共享基础层占150 MiB，四份独有层合计 4×5=20 MiB，两者相加正好是170 MiB。原报告漏掉了两个数据卷，它们另外占用 2×80=160 MiB，所以总共需要330 MiB。如果四份输入层的内容各不相同，还要再加 4×40=160 MiB，得到490 MiB。计算时统一采用未压缩的大小，暂时忽略缓存与元数据。若镜像仓库只显示压缩后的下载量，需要先取得解压后的占用量再相加。

**3．网络诊断。** 宿主映射改为 `127.0.0.1:19040:8080`。请分别写出宿主、API 健康探针、审计容器应访问的历史或就绪地址。更换宿主端口能否修复容器内错误的服务名？

宿主机上的浏览器访问 `http://127.0.0.1:19040/history?at=86422`。API 内探针仍访问 `http://127.0.0.1:8080/ready`。审计容器仍访问 `http://api:8080/history?at=86422`。浏览器经过宿主机的端口映射，健康检查走本容器的回环地址，审计程序则通过 Compose 网络查找服务。更换宿主机端口只影响第一条路径。若审计程序把服务名写错了，就要修正目标名称或服务别名，并检查两个容器是否接入同一个网络。

**4．依赖与重现。** 两队使用同一个 Git 提交、同一个镜像标签和相同的随机种子，查询结果中的首次登记时间却不一样。你会按什么顺序查找原因？

先比较两队的输入清单、文件摘要和查询截止时间，检查双方比较的是同一条判读、同一个时间字段。再核对实际运行的镜像标识、基础镜像摘要、目标平台，以及配置展开以后使用的挂载目录、规则和时钟。最后检查运行库、数值计算、并发调度和模拟故障发生的时刻。

例如，一队在第39章的接收方提交以前中断了进程，另一队在提交以后才中断。两边最终都能看到五行，开启标志也相同，但位置3分别在第86425秒和第86420秒首次登记。此时需要统一故障发生在事务中的位置。

**5．编程与时钟。** 将 `report` 中的筛选字段从 `seen` 改为 `visible` ，保持 SELECT 返回的字段不变。七个查询时刻中，哪些会出现差异？为什么只查最后一个时刻容易漏掉错误？

位置3和4对应的两个特征版本都在第86410秒发布。按 `visible` 筛选，第86419秒就会把它们一起返回。按首次登记时间查询，这时两条都还没有出现。到了第86420、86422和86424秒，位置3已经登记，位置4仍未登记，因此错误程序都会多返回位置4。

到了第86425秒，两条记录都已经登记，两种筛选办法又会返回相同的内容。最早的第189秒和第190秒也不受这次改动影响。合计有四个时刻的查询会失败。可以在 SQLite 的只读连接上分别执行 `SELECT pos FROM history WHERE visible<=?` 和 `SELECT pos FROM history WHERE seen<=?` ，传入相同的截止时间，比较两份位置清单。

**6．健康检查预算。** 120个副本每3秒检查一次，每次占连接0.05秒。求平均探测率和连接占用。若依赖故障后每次查询都等到2秒超时，继续沿用平均占用的正常值会出现什么误判？

每秒平均发起 120÷3=40 次探测，每次占用连接0.05秒，平均需要 40×0.05=2 条连接。若故障期间仍按相同频率发起检查，每次要等2秒，平均就会有 40×2=80 次探测还没有结束，相当于平时的40倍。若监控程序改成等上一次检查结束后再等待3秒，实际发起频率就会降低。设计连接池时，需要按真实调度方式估算故障期间的并发峰值，防止检查程序与用户请求争用本来就紧张的连接。

**7．快照与恢复。** 假设状态库已经标明位置3投递完成，但备份的预警库只到位置2。四份文件分别校验都成功。能否据此发布该快照？如何修复？

先暂停发布，核对发送方已经确认到哪个位置，再检查接收方连续保存到了哪一条。若直接使用这组备份，发送方恢复后只会重试尚未完成的任务，位置3就可能永远缺失。

可以重新选用一组进度相符的检查点，或根据保留的原始事件重新投递位置3，由接收方在事务中核对是否已经登记。补登时应当保留实际恢复时间。若另有原始收据能证明它最初在什么时候登记，就同时保留这份证据。若只能推算当时可能的结果，研究页面应将它标为事后重建。文件摘要检查和跨库进度核对各自发现的是不同的问题。

**8．工程取舍。** 有人提议把四库直接 COPY 到镜像中，让答辩电脑只需获得一个交付物。什么时候可以接受，什么时候应保留独立卷？

如果数据量很小、允许公开、只供课程演示，后续也不再写入，并且团队愿意让数据和程序一起发布，把示例放入镜像可以简化交付。若行情受访问权限约束，盘中还会追加数据，或者各队要用相同程序分析不同时间段的行情，单独存放数据更便于授权、更新和备份。选择前还需查明镜像会被分发给谁，因为早期镜像层中的数据可能一直随镜像流转。验收时都要登记来源和版本，用同一组历史查询核对结果。

**9．编程与故障注入。** 初始化第一次已经成功。再把输入包副本中 `alert.db` 的末尾增加一个字节，重复安装。应检查哪三件事？若只查“命令报错了”，会漏掉什么？

安装程序应指出摘要不符的文件是 `alert.db` 。随后再次校验原目标卷里的清单和四个文件，并向原服务查询截至第86422秒的历史。返回结果仍应有四行，位置3的首次登记时间仍为第86420秒。

假如安装程序先清空旧目录，再校验输入，它也会报出摘要错误，原服务却已经没有数据可读。还可以另做一次对照，只破坏实验副本中的 `current` 目录，保留完好的输入。此时程序应报告现有快照需要恢复，避免把损坏的目录标为可直接复用。

**10．开放式设计。** 评委要求把系统搬到另一台 Linux 主机，允许10分钟恢复，最多损失最近30秒输入。提交一份可验收的迁移方案。

先约定恢复时间目标（Recovery Time Objective，RTO）的起点和终点。例如，从原主机失去服务能力开始，到新主机可以接受查询并通过业务核对为止，整个过程要在10分钟内完成。恢复点目标（Recovery Point Objective，RPO）则针对已接收的输入，要求恢复以后缺少的数据至多覆盖最后30秒。

在另一台主机上预先保存目标平台的镜像，或者把取得镜像的时间也纳入10分钟。另行保存快照和快照之后的输入日志。演练时让原主机不可用，避免新程序无意间继续读取原来的磁盘。记录发现故障、取得程序、装载数据、重放、就绪检查、业务核对和切换各自的用时。

比较原主机最后确认的位置与新主机恢复出的最后一个连续位置，按输入可用时间计算实际缺口。若四个数据库每十分钟才备份一次，期间没有保留日志，就很可能丢失远超30秒的输入。评分时，目标定义、恢复材料是否可取得、跨库进度是否一致、恢复耗时与数据缺口的实测、失败后的回退办法各占2分。

## 推荐教材与延伸阅读

- Michael Irwin，Docker Learn，在线课程 *How image layers and the build cache work*。先读镜像共享层和容器可写层，再用本章的空间算例解释删掉容器与删掉镜像的差别，适合初学。[Docker 开放课程](https://docs.docker.com/get-started/docker-concepts/building-images/understanding-image-layers/)
- Docker 项目，持续更新，*Building best practices*，重点 Pin base image versions、构建上下文与缓存。适合能构建第一个镜像之后，检查怎样从随时间移动的标签过渡到受控升级。[官方构建指南](https://docs.docker.com/build/building/best-practices/)
- Docker 项目，持续更新，*Volumes*，重点卷生命周期、挂载到已有目录和只读卷。适合重建实验后回看，比较重新启动原容器和换用新容器时文件的保留情况。[官方存储文档](https://docs.docker.com/engine/storage/volumes/)
- Docker Compose 项目，持续更新，*Networking in Compose* 与 *Control startup and shutdown order in Compose*。定位服务名发现和依赖条件，用三个调用者的视角核对自己的配置。适合准备多服务联调的读者。[网络](https://docs.docker.com/compose/how-tos/networking/) · [启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)
- Python Software Foundation，Python 3 在线标准库文档，`sqlite3.Connection.backup` 和 URI 连接说明。适合已经理解事务提交后研究复制活库、副本校验和只读打开行为的读者。[SQLite 接口](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)

第41章把这份历史快照交给两个查询副本。即使它们都能通过就绪检查，还要核对两个副本在相同的截止时间是否给出相同的判读。
