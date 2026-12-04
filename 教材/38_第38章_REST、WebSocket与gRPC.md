# 第38章　REST、WebSocket与gRPC

甲窗和乙窗的最后一次修订都在第86410秒发布。值班员先收到甲窗的修订，随即断线。他记得屏幕上的时间，重连时就请服务器“把86410秒以后的报告发给我”。服务器逐字照办，结果乙窗的修订永远没有出现在他的屏幕上。双方的时钟完全一致，数据也没有丢，错出在接口对“以后”的定义。

第37章把报告发布和预警判读分开，并给每次发布分配了连续位置。本章把那条边界接到网络上，让研究员可以翻阅历史，让值班看板可以订阅更新，让内部计算程序可以成批取走同一份证据。我们会在翻页中途发布新版本，故意在判读成功后断开连接，再用三种网络接口逐字段对账。

**先修与目标。** 应能读懂第36章的发布表、解释第37章的判读位置，知道协方差至少需要两个配对样本。学完应能独立设计一个有截止时刻的查询，证明它翻完若干页后没有漏项；为实时看板安排订阅、确认、取消和恢复；读懂一次 gRPC 调用的消息边界、截止期限与出错位置；写出能发现单位改变、缺数误作零值、同秒修订漏读的契约测试。

## 38.1 资源建模、状态码、分页与接口版本

### 把值班员的问题变成可以反复访问的资源

表述性状态转移（Representational State Transfer，REST）是一种架构风格。资源是可以命名的业务对象或集合，统一资源标识符（Uniform Resource Identifier，URI）使双方能指向它，表示（representation）是某次访问拿到的内容。例如“甲窗在193秒可见的报告”可以用 URI 标识，返回的 JSON 是它的一种表示。客户端拿到表示后可以展示、归档或沿返回的链接继续访问。这里使用 REST 风格的只读 HTTP 接口，重点是可识别的资源、统一读取语义、自包含请求和翻页链接。Fielding 原著还讨论缓存、分层与超媒体等约束。[Fielding，博士论文第5章](https://ics.uci.edu/~fielding/pubs/dissertation/rest_arch_style.htm)

在设计路径前，先用中文说清要取哪种事实。昨天的“股金报告”可以指一个窗口在当时的最新状态，也可以指那天发布过的所有版本。第一种读者想知道“我当时能看到什么”；第二种读者要查首报和更正之间发生了什么。如果一个接口只返回一行最新值，研究员就无法从中恢复原来的发布顺序。

| 本章实际入口 | 资源或动作 | 读者可以依赖的含义 |
|---|---|---|
| `GET /v1/windows/1?at=193` | 甲窗的截至时点视图 | 只选可见秒不晚于193的最后一个版本，返回覆盖和状态 |
| `GET /v1/reports?at=86410&size=2` | 截至给定秒的发布历史集合 | 按唯一发布位置升序，每页最多两份，返回本次读取上界和下一页链接 |
| `/v1/stream?after=2` 升级为 WebSocket | 订阅同一条股金发布流 | 对方已经处理至位置2，从位置3起补发，之后继续跟踪新发布 |
| Flight `DoGet`，指定快照票据 | 读取已封存的数据集 | 以有类型的列批次返回指定快照，空值和精确分数表示都保留 |

HTTP（Hypertext Transfer Protocol，超文本传输协议）规定 GET 的语义为获取目标资源的表示。GET 是安全方法，调用的意图为只读；幂等性描述多次相同请求的预期服务端效果。重复查询时，表示可以随资源本身发生变化。比如甲、乙两窗修订入库前后，请求“最新报告”，返回行数自然不同。这并不妨碍 GET 幂等。若用户要下载一份能复现的研究数据，服务端还得指明读的是哪个快照。[RFC 9110，第9节](https://www.rfc-editor.org/rfc/rfc9110.html#section-9)

**HTTP 请求完成和金融证据充足是两个判断。** 在甲窗上实际请求三次，可以看得最清楚。

| 请求条件 | HTTP 结果 | 业务结果 | 看板应该写什么 |
|---|---:|---|---|
| `at=189` | 200 | `not_published` | 在这个截止时刻尚无已发布报告 |
| `at=190` | 200 | `insufficient`，1个配对，协方差为空 | 已发布，样本不足 |
| `at=193` | 200 | `available`，3个配对 | 甲 v2，协方差−39687/40040平方基点 |
| 查询未定义的窗口3 | 404 | 该窗口资源不存在 | 检查窗口标识 |
| 页大小为0或游标超出给定时点的上界 | 400 | 请求参数违反本接口约定 | 修正请求，保留诊断信息 |

历史集合在189秒返回200和空列表。把“空集合”和“未知窗口”都做成404，会让客户端为了判断要不要重试而猜测服务器意图。反过来，服务器读库失败若返回200和空列表，盘中就可能出现“今天没有修订”的假象。实际部署可以对暂时不可用返回503，并在有可靠恢复估计时提供重试提示；输入不合法则应让调用者修改参数。另一个常见误用是给普通集合的第二页返回206。HTTP 的206用于符合范围请求语义的部分表示；本例每一页都是完整的应用层分页响应，返回200。[RFC 9110，第15节](https://www.rfc-editor.org/rfc/rfc9110.html#section-15)

### 截止时刻、快照上界、翻页位置分别约束什么

先在纸上抄下第36章真实生成的顺序。股票 EQ_DEMO 与黄金 GOLD_DEMO 均为人工行情，秒为教学逻辑时间。

| 位置 | 窗口版本 | 可见秒 | 配对数 | 协方差（平方基点） |
|---:|---|---:|---:|---:|
| 0 | 甲 v1 | 190 | 1 | 空 |
| 1 | 甲 v2 | 193 | 3 | −39687/40040 |
| 2 | 乙 v1 | 248 | 3 | −11/3 |
| 3 | 甲 v3 | 86410 | 3 | −24114522031/1207326120 |
| 4 | 乙 v2 | 86410 | 3 | −510641/30153 |

**截止时刻**规定允许使用多晚才公开的证据。**快照上界**记录这次遍历开始时，服务器确实已提交的最后一个合格位置。**翻页位置**记录本次遍历已经交付到哪里。即使前两个数字在某套系统中都用整数编码，也不可交换使用。若筛选条件是“可见秒严格大于上一条的可见秒”，位置3和4就无法分开；改成“大于或等于”，每页一条时又可能一直拿回位置3。

把算法写清。令位置为 p，报告可见秒为 v，查询截止为 t。第一页在一个一致的读视图中读取已提交记录，计算

```math
H=\max\bigl(\lbrace p_i\mid v_i\leq t\rbrace\cup\lbrace-1\rbrace\bigr).
```

没有合格报告时用−1。由于本书发布器保证位置从0起连续、可见秒沿位置非递减、已经发布的行不可变，所有合格位置恰为0至 H。若每页上限为 m，已经返回到位置 a（起初为−1），那么下一页的位置区间为

```math
a\lt p\leq\min(a+m,H).
```

读完非空页，把 a 移至本页最后位置。旧页的右端点等于新页排除的左端点，所以不会重复。只要尚有未读记录且页大小为正，每页至少向前一步；由于所有中间位置都存在，也不会跳过某一项。由此得到非空快照的页数

```math
N_{\mathrm{pages}}=\left\lceil\frac{H+1}{m}\right\rceil.
```

空快照的数据页数为零，调用者仍要发出一次请求才知道它为空。这三个式子针对本例的未过滤连续流。若只看甲窗，合格位置是0、1、3，不能把“读两条”写成“前进两个位置”。数据库通常执行 `WHERE pos > :after AND pos <= :high AND win = :win ORDER BY pos LIMIT :size`，把最后**实际返回**的位置用作下一页起点。若要判断是否还有下一页，可取 m+1 条，多出的那条留给下次。过滤条件和授权范围须在每一页继续生效。

现在模拟真正麻烦的情形。甲 v3 刚提交，乙 v2 尚未提交，研究员以86410为截止、按两条一页发起查询。此时 H=3，第一页为0、1。两次请求之间乙 v2 提交，可见秒同为86410。若第二页重新取最大位置，再翻下去就会把4并入原来的下载。沿第一页返回的链接，第二页仍遵守 H=3，得到2、3并结束。重新发起查询会选到 H=4，这一次得到五条。两次下载的研究口径可以分别描述为“同一截止秒、不同提交快照”，这个差别在审计时有用。

**偏移分页（offset pagination）**以“跳过前几行”为起点，适合小型、稳定集合和确实需要跳页的使用者。在本例仅追加且升序的日志里，末尾追加本身不会把旧位置挤走；固定终点仍然必要。若看板按最新在前排序就不同了。原列表4、3、2、1、0，第一页取4、3，头部新增5，下一页跳过两行就会从3开始，3重复。**按键分页（keyset pagination）**从已返回的排序键继续查。按时间排序而允许同秒时，键至少需要“时间、唯一身份”这样的严格全序。索引也应支持相同的排序方向。只盯住返回条数，查不出同秒丢一条又重复另一条的错误。

程序用可读的 `at/hi/after` 方便学习，客户端应直接跟随 `next`。公开产品可以把这些值连同过滤条件、排序方向、模式版本和有效期封入不透明的页令牌。令牌只描述翻页状态，不能替代鉴权。持久身份、可服务的历史保留期以及查询条件变化后如何报错，都要写入契约。Google 的分页指南对这些取舍有具体说明。[Google AIP-158](https://google.aip.dev/158)

### 四种版本与缓存

`/v1` 是接口主版本，`eq_gold.cov.v1` 是消息模式，`甲 v3` 是窗口业务修订，`high=3` 是一次读取的提交边界。增加报告版本是日常业务，无需为每次报价更正发布新接口。把协方差单位从平方基点改成小数收益的协方差则会将数值缩小一亿倍，即使 JSON 类型相同，旧调用者的阈值也会失效。应给这种变更明确的新字段或新契约，保留过渡期和数值对照。

缓存键同样需要表达语义。对于公开且不可变的封存快照，可以为某个表示提供实体标签（entity tag，ETag）。客户端带 `If-None-Match` 再请求，验证器确认表示仍匹配时可返回304，客户端使用已保存的表示。直接把“甲窗”三个字当标签，会让甲 v3 出现后读者还在用 v2。带权限的视图还要区分身份与访问范围，并明确缓存策略。本章实验实现显式快照分页；ETag 是在数据量增大、重复读取明显时可以另行验收的机制。[RFC 9110，第8.8与13节](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8)

## 38.2 实时推送、断线恢复与订阅控制

### 从每五秒查一次到有新报告就发

对于研究员，翻页可以自行掌握节奏；对于盯盘的值班员，每次手动刷新会漏看短时变化。最简单的自动办法是固定周期轮询。假设每隔 Δ 秒查询一次，发布相位均匀分布在两次查询之间，忽略网络、查询和绘图时间。设 U 为从上次查询到发布的时间，等待下次查询的时间 W=Δ−U。把每个可能相位的等待时间平均，得到

```math
\mathrm{E}[W]=\frac{1}{\Delta}\int_0^\Delta(\Delta-u)\,\mathrm{d}u
=\frac{\Delta}{2}.
```

最坏等待能任意接近 Δ。若有 C 个独立客户端，每秒平均请求数为 C/Δ。600个看板每5秒轮询一次是每秒120次，理想平均发现延迟2.5秒；改成每秒一次，变成每秒600次和0.5秒。这里“独立”只说明客户端各自查询。若全部在整秒同时醒来，即使平均数相同，瞬时压力也会更高。若行情集中在固定发布时刻，均匀相位假设也应更换。这些是负载预算，不能拿来当本机协议测速。

WebSocket 是在一条连接上支持双向消息的协议。在经典 HTTP/1.1 握手中，客户端请求升级，服务器同意后返回101，之后双方交换数据帧和控制帧。一条业务消息可以跨帧，库负责组装；一次调用 `receive_json` 取到的才是一条完整应用消息。Ping/Pong 可以探测连接是否有响应，但无法证明甲窗 v3 已经写入判读库。浏览器关闭、链路断开或服务进程重启后，新的连接仍需说明订阅哪条流、从何处恢复。[RFC 6455，第4、5、7节](https://www.rfc-editor.org/rfc/rfc6455.html)

### 首次装载、追历史与接实时之间不能留缺口

有一种很难在平静行情下发现的错误：先通过 HTTP 读到位置2，再建连接，要求“从此刻起只发新消息”。若位置3恰好在这两步之间提交，历史响应里没有它，新订阅也等不到它。另一个看似聪明的修补是先订阅、再取快照，两份结果合并时又可能应用两次同一修订。

用第37章的持续发布日志，可以把交接条件写成一句可执行的约定：**先完整应用快照到 H，再订阅严格大于 H 的所有位置。** 即使位置 H+1 在建连前已经存在，服务端也从历史补出。先收到快照第一页时切勿把 H 写为自己的已处理进度，因为最后几页可能尚未下载。若快照只保存每窗最新状态，用它初始化看板是可行的；要恢复“历史上一共开启过几次复核”，还须保存等价的历史聚合或读取完整事件。

本例只允许一种订阅，流是人工股金对的所有版本。客户端在升级请求中带 `after`，服务端回 `ready_after`，随后有可用数据就发送一个位置。客户端把该位置的状态、是否开启事项和首次判读秒写入同一个本地事务，成功后发 `ack:位置`。服务端收到匹配的应用确认（acknowledgement，ACK）才允许下一条在途。发送游标只属于这次连接；可恢复的进度来自客户端持久记录。`unsubscribe` 主动取消订阅，服务端返回正常关闭码1000；越过在途消息的确认违反这个应用契约，返回1008。1008是协议允许的策略违规关闭码，确认格式则由本平台定义。[RFC 6455，第7.4节](https://www.rfc-editor.org/rfc/rfc6455.html#section-7.4)

| 中断发生的位置 | 本地已提交什么 | 重连时可能见到什么 | 正确处理 |
|---|---|---|---|
| 已接收3，还没提交 | 只到2 | 从2之后得到3 | 按新位置正常处理 |
| 已提交3，还没确认 | 已到3 | 用旧恢复点2重连会再次收到3 | 相同载荷认作重复，保留原判读秒 |
| 已确认3，4已经发布 | 已到3 | 从3之后得到4 | 继续按业务版本判断 |
| 写了进度3，判定尚未提交 | 记录自相矛盾 | 若从3恢复，只会收到4 | 修正本地事务边界并用历史对账修复 |

最后一行说明网络协议无法补救调用者虚报进度。还要区分**读完消息、写入判定、对人送达**三个事件。本章 ACK 只表示客户端按约定处理了报告。交易策略的下单、通知服务的送达都有各自的确认和去重身份。

### 慢客户端怎样影响快客户端

先估算一个应用确认窗口。令 K 为允许在途、尚未确认的最大报告数，R 为一份报告从送出到确认返回的平均秒数。在稳定阶段观察 T 秒，共完成 n 项。把每一项占用窗口的时间相加，约为 nR；另一种算法是把每一刻的在途项数对时间累加。两者计算的是同一段“条数乘秒”，忽略观察区间首尾的未完项，除以 T 后得到

```math
\overline{L}\simeq\frac{nR}{T}=qR,\qquad
\overline{L}\leq K,\qquad q\lesssim\frac{K}{R}.
```

其中 q 是每秒确认的报告数。若 K=1、R=0.04秒，一条始终有积压的连接理想上界约每秒25项。改为 K=8，上界约200项，但只有数据库、网络带宽、序列化和服务端调度都跟得上才可能接近。放大窗口还会增加断线后待判明的消息数。本章采用停等方式以便观察确认间隙。产品要用累积确认时，应确认最高**连续完成**位置；位置4先完成而3仍在事务中，就不能累计确认到4。

程序在持有共享条件锁时只选取下一条不可变消息，随后释放锁再等待网络发送。慢客户端由自己的在途窗口限速，其他订阅不必等待它确认。真实系统还需限制每用户订阅数、单条大小、未确认时长以及每次补历史的规模。在应用层设置窗口后，操作系统套接字缓冲、网络库缓冲和源端保留日志仍然各占空间。本例将账本完整载入内存，便于手算；长期运行可用索引分批读日志，仅在内存保留热点。

若期望恢复的位置已经过了保留期，服务端应明确要求重新建立快照，并告诉读者哪段历史不能从这条订阅补回。若发生网络故障，客户端可用有上限的退避和随机扰动安排重连，避免全体看板同秒冲击服务器。当前只需单向通知的浏览器，也可考虑服务端发送事件（Server-Sent Events，SSE）；若仍要求业务确认，可另用 HTTP 提交。选择取决于双向控制、消息体、基础设施和恢复要求，三种发送方式都需要定义应用层位置。

## 38.3 协议取舍、契约测试和向后兼容

### gRPC 调用的对象与一份报告的字段

远程过程调用（Remote Procedure Call，RPC）把网络交互组织成“对某服务调用一个已定义的方法”。gRPC 常用 Protocol Buffers（Protobuf，协议缓冲区）编写服务与消息定义，工具可据此为两端生成代码。客户端持有存根（stub），传入请求；运行库负责编码和传输，服务端把调用交给方法实现。阅读项目时可从 `service` 找方法，从请求消息找输入身份，再从响应消息找业务证据。看似本地的调用仍要面对网络超时、取消和服务端部分完成。[gRPC 核心概念](https://grpc.io/docs/what-is-grpc/core-concepts/)

gRPC 支持一元调用（一个请求、一个应答）、服务端流（一个请求、多条回应）、客户端流（多条输入、一个最终应答）和双向流。单窗口快照适合一元调用，大表下载适合服务端流。这里选择 Anaconda 已有的 Apache Arrow Flight，通过真实 gRPC 连接传输带类型的记录批次。Flight 已经定义 `DoGet(Ticket)`，客户端交给服务器一张标识数据集的票据，服务器返回一条数据流。实验双方预先约定票据，省去服务发现；通用工作流还可以先取 FlightInfo，再按其中的端点和票据取数。Flight 规定外层 RPC 与 Arrow 批次格式，`cov_bp2` 的金融单位、空值规则和排序仍由本平台负责。[Apache Arrow Flight 协议说明](https://arrow.apache.org/docs/format/Flight.html)

以位置2为例。HTTP 列表里出现字符串 `"-11/3"`，WebSocket 消息仍用这个字符串，Flight 返回类型为字符串的列值。三条路径都把位置作为整数、覆盖数作为整数、未知协方差作为空值。若 Flight 为求紧凑先转成整型，负十一除以三会丢小数部分；若将来用浮点，必须先决定允许的误差与判定等号的含义。**能反序列化**只说明两端读懂了字节，**能逐项对上业务事实**才是研究员需要的验收。

**截止期限（deadline）**给一次 RPC 规定调用者愿意等待的最终时间。若调用链共有150毫秒，排队和第一跳已经花掉60毫秒，留给下一跳及返回的总余量只剩90毫秒。再给下一跳一个全新的150毫秒，会让局部操作成功而整体超时。调用者超时代表它没在期限内取得可用结果；服务器可能早已执行，取消也需要工作代码配合。读不可变快照时，用同一票据重试便于比对；如果方法会登记事项，重试必须携带稳定的业务身份。实验给 Flight 读取设5秒调用超时，给整轮异步验收设30秒保护，两者都与报告的业务可见秒无关。[gRPC 截止期限指南](https://grpc.io/docs/guides/deadlines/)

| 读者任务 | 本章选择 | 选择依据与代价 |
|---|---|---|
| 研究员请求某窗在指定秒的报告、下载小范围历史 | REST 风格 HTTP | 路径可引用，响应可直接检查，逐页易恢复；频繁轮询要预算请求数 |
| 浏览器等待更新并回传确认、取消订阅 | WebSocket | 一条连接双向传消息；需要定义确认、恢复、心跳以及慢读者政策 |
| 内部统计程序按冻结版本成批复核 | gRPC 上的 Flight | 类型明确，记录批次适合列式处理；需要对应客户端和兼容的网络环境 |
| 同进程模块核验五行是否正确 | 直接函数调用 | 最容易逐步调试，可作业务基准；跨进程传输和编码错误要另测 |

表中没有按“哪个协议最快”排名。一次公平性能实验需要相同数据、相同快照、相同字段精度、相同连接复用与端到端完成定义，并区分冷启动、首条延迟、整批结束时间和客户端展开成对象的成本。本章五行数据只用来检验语义。对几十万行真实快照，Flight 客户端应逐批消费；本例一次 `read_all` 是为了逐行核对完整的小快照。

### 完整网络实验

在仓库根目录运行以下命令。输入是第29章由前章产物生成的人工账本；首次克隆后先按第29章的本地实验生成 `log.db`。本次使用现有 Anaconda 的 aiohttp 3.11.10、PyArrow 25.0.1 和 Python 标准库。HTTP 与 WebSocket 通过 aiohttp 的测试服务器在本机回环网络交换消息；Flight 另外监听一个临时端口。数据库放在新临时目录，实验结束自动收尾。无需云凭据或对外开放端口。[第29章](./29_第29章_消息队列、发布订阅与Kafka接入.md) · [第37章判读器](./code/ch37/boundary_lab.py) · [本章主程序](./code/ch38/protocol_lab.py)

```powershell
$log = Get-ChildItem 教材/code/ch29/runs -Recurse -Filter log.db |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
D:/Anaconda/python.exe -X utf8 教材/code/ch38/protocol_lab.py $log.FullName
```

```python
"""Exercise three loopback protocols on the synthetic chapter 36 publication history."""
import asyncio
import sys
import sqlite3
from contextlib import closing, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

import pyarrow as pa
import pyarrow.flight as flight
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch37"))
from boundary_lab import FIELDS, TABLE, apply, export
from report_platform import SCHEMA, as_of, publish, schedule


def integer(text, low, high):
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text="expected decimal integer")
    if str(value) != text or not low <= value <= high:
        raise web.HTTPBadRequest(text="integer outside contract")
    return value


def fields(request, allowed):
    keys = list(request.query)
    if set(keys) - set(allowed) or len(keys) != len(set(keys)):
        raise web.HTTPBadRequest(text="unknown or repeated parameter")


class Reports:
    def __init__(self, db):
        self.db = db
        self.events = export(db)
        self.changed = asyncio.Condition()

    async def append(self, row):
        async with self.changed:
            publish(self.db, row)
            self.events = export(self.db)
            self.changed.notify_all()

    async def window(self, request):
        fields(request, ["at"])
        win = request.match_info["win"]
        if win not in ("1", "2"):
            raise web.HTTPNotFound(text="unknown window")
        at = integer(request.query.get("at"), 0, 2**63 - 1)
        return web.json_response(as_of(self.db, int(win), at))

    async def page(self, request):
        fields(request, ["at", "size", "after", "hi"])
        q = request.query
        at = integer(q.get("at"), 0, 2**63 - 1)
        size = integer(q.get("size", "2"), 1, 10)
        top = max((e["pos"] for e in self.events if e["visible"] <= at), default=-1)
        hi = integer(q.get("hi", str(top)), -1, top)
        after = integer(q.get("after", "-1"), -1, hi)
        items = self.events[after + 1:min(after + size, hi) + 1]
        link = None
        if items and items[-1]["pos"] < hi:
            args = dict(at=at, size=size, after=items[-1]["pos"], hi=hi)
            link = "/v1/reports?" + urlencode(args)
        return web.json_response(dict(items=items, high=hi, next=link))

    async def stream(self, request):
        fields(request, ["after"])
        ack = integer(request.query.get("after", "-1"), -1, len(self.events) - 1)
        sent = ack
        ws = web.WebSocketResponse(max_msg_size=2048)
        await ws.prepare(request)
        await ws.send_json({"ready_after": ack})

        async def pump():
            nonlocal sent
            while True:
                async with self.changed:
                    await self.changed.wait_for(
                        lambda: sent == ack and sent + 1 < len(self.events))
                    sent += 1
                    event = self.events[sent]
                await ws.send_json(event)

        sender = asyncio.create_task(pump())
        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    await ws.close(code=1003)
                    break
                if msg.data == "unsubscribe":
                    await ws.close(code=1000)
                    break
                if sent == ack or msg.data != f"ack:{sent}":
                    await ws.close(code=1008, message=b"unexpected ack")
                    break
                async with self.changed:
                    ack = sent
                    self.changed.notify_all()
        finally:
            sender.cancel()
            with suppress(asyncio.CancelledError, ConnectionError):
                await sender
        return ws


ARROW = pa.schema([(k, pa.string() if k in ("schema", "cov_bp2") else pa.int64())
                   for k in FIELDS])
TICKET = b"eq-gold/v1/snapshot/4"


class Snapshot(flight.FlightServerBase):
    def __init__(self, events):
        self.table = pa.Table.from_pylist(events, schema=ARROW)
        super().__init__(("127.0.0.1", 0))

    def do_get(self, context, ticket):
        if ticket.ticket != TICKET:
            raise pa.ArrowInvalid("unknown snapshot")
        return flight.RecordBatchStream(self.table)


def fetch_flight(events):
    with Snapshot(events) as server:
        with flight.connect(("127.0.0.1", server.port)) as client:
            reader = client.do_get(flight.Ticket(TICKET),
                                   options=flight.FlightCallOptions(timeout=5))
            return reader.read_all().to_pylist()


async def demo(log, db, inbox):
    rows = schedule(log)
    db.executescript(SCHEMA)
    inbox.execute(TABLE)
    feed = Reports(db)
    for row in rows[:3]:
        await feed.append(row)
    app = web.Application()
    app.add_routes([web.get("/v1/reports", feed.page),
                    web.get("/v1/windows/{win}", feed.window),
                    web.get("/v1/stream", feed.stream)])
    async with TestClient(TestServer(app, host="127.0.0.1")) as client:
        async def get(path):
            async with client.get(path) as response:
                assert response.status == 200, await response.text()
                return await response.json()

        history = await get("/v1/reports?at=248&size=10")
        for event in history["items"]:
            apply(inbox, event, event["visible"])
        async with client.ws_connect("/v1/stream?after=2") as ws:
            assert await ws.receive_json() == {"ready_after": 2}
            await feed.append(rows[3])
            item = await ws.receive_json()
            assert item["pos"] == 3
            apply(inbox, item, 86420)
            # Disconnect after the local commit, before acknowledging position 3.

        page = await get("/v1/reports?at=86410&size=2")
        frozen = list(page["items"])
        await feed.append(rows[4])  # Same visible second, between page requests.
        while page["next"]:
            page = await get(page["next"])
            frozen.extend(page["items"])
        assert [e["pos"] for e in frozen] == [0, 1, 2, 3]

        async with client.ws_connect("/v1/stream?after=2") as ws:
            assert await ws.receive_json() == {"ready_after": 2}
            replay = []
            for pos in (3, 4):
                item = await ws.receive_json()
                assert item["pos"] == pos
                apply(inbox, item, 86425)
                replay.append(pos)
                await ws.send_str(f"ack:{pos}")
            await ws.send_str("unsubscribe")
            assert (await ws.receive()).data == 1000
        async with client.ws_connect("/v1/stream?after=2") as ws:
            await ws.receive_json()
            assert (await ws.receive_json())["pos"] == 3
            await ws.send_str("ack:4")
            assert (await ws.receive()).data == 1008

        latest = (await get("/v1/reports?at=86410&size=10"))["items"]
        ledger = export(db)
        flight_rows = await asyncio.to_thread(fetch_flight, ledger)
        assert latest == ledger == flight_rows
        single = await get("/v1/reports?at=86410&after=2&size=1")
        assert [e["pos"] for e in single["items"]] == [3]
        last = await get(single["next"])
        assert [e["pos"] for e in last["items"]] == [4] and last["next"] is None
        assert (await get("/v1/reports?at=189"))["items"] == []
        statuses = [(await get(f"/v1/windows/1?at={t}"))["status"]
                    for t in (189, 190, 193)]
        assert statuses == ["not_published", "insufficient", "available"]
        for path, expected in [("/v1/windows/3?at=193", 404),
                               ("/v1/reports?at=193&size=0", 400),
                               ("/v1/reports?at=193&hi=4", 400)]:
            async with client.get(path) as response:
                assert response.status == expected

    decisions = inbox.execute("SELECT pos,seen,opened FROM decision ORDER BY pos").fetchall()
    assert decisions == [(0,190,0), (1,193,0), (2,248,1), (3,86420,1), (4,86425,0)]
    print("frozen / fresh / Flight rows:", len(frozen), len(latest), len(flight_rows))
    print("redelivered suffix:", replay, "window states:", statuses)
    print("durable decisions:", decisions)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        with closing(sqlite3.connect(Path(folder) / "pub.db")) as pub:
            with closing(sqlite3.connect(Path(folder) / "decision.db")) as dest:
                asyncio.run(asyncio.wait_for(demo(Path(sys.argv[1]), pub, dest), 30))
```

阅读时可以跟着一个实际事件走。`append` 先调用第36章的事务发布器，再刷新只读序列，最后唤醒等新位置的订阅。`page` 在同一段没有异步让出的代码里选择上界和页面，教学进程只有这一个发布入口。`stream` 的发送协程等待两个条件同时满足：上一项已确认，下一位置已经提交。接收协程处理确认和取消。请求退出时取消发送协程，空闲客户端也能直接取消，无需等待下一笔行情唤醒。服务进程若扩展为多实例，内存条件变量只会通知本进程；要让每个实例都感知追加，可以订阅持久日志或使用通知加周期补查，并继续以已提交位置作为权威来源。

`demo` 中的 HTTP 客户端和服务端运行在同一事件循环，但请求经过实际套接字；同步 Flight 客户端放到工作线程，避免阻塞这个循环。Flight 快照使用发布者的导出构建，验收把 HTTP 五份、发布表导出、Flight 解码后的五份作整行相等比较。第37章判读逻辑直接消费 WebSocket 消息，重投不会重写原来的判断。该组合还检查了一个经常被忽略的错误：两个协议各自看起来正确，字段名或空值语义却对不上原来的消费者。

**实跑结果。**

```text
frozen / fresh / Flight rows: 4 5 5
redelivered suffix: [3, 4] window states: ['not_published', 'insufficient', 'available']
durable decisions: [(0, 190, 0), (1, 193, 0), (2, 248, 1), (3, 86420, 1), (4, 86425, 0)]
```

第一行的4和5来自同秒追加。冻结分页只应收到位置0至3，重新查询才能取到4；另一次每页一份的检验从位置2以后依次得到3和4。第二行的3是重复投递，4是这个消费者首次看到的乙 v2。第三行是“位置、首次判读秒、是否新开事项”。位置3在86420已登记，86425重送仍只有一行且保持86420；位置4到86425才登记，乙此前已开启，所以它的开启位是0。实跑还核对了错误确认的关闭码1008、主动取消的1000、三类查询错误以及空集合。网络连接是真的，判读秒按脚本给定，生产公网延迟和多节点故障仍需独立测量。

### 第二个实验：旧程序能读新消息吗

设旧客户端只认 `pos` 和 `cov_bp2`，新生产者增加 `quality`。对 Protobuf 二进制编码，字段编号承担身份，字段名称主要服务于开发者和其他表示形式。仍在使用的编号不得挪给含义不同的新字段；删除的编号和名称宜保留为 `reserved`。对数值有意义的缺省值尤其当心。某些标量字段采用隐式存在性时，读取默认数值0无法区分“发送方写了0”和“没有提供”。可以用显式存在性或 `oneof` 描述证据是否存在。本例用 `oneof evidence` 中的字符串字段保留有理数原文。空缺与文本 `"0"` 的含义分别是“未能计算”和“确实算得零”。[Protobuf 语言指南，Updating A Message Type 与 Oneof](https://protobuf.dev/programming-guides/proto3/)

下列程序用已有的 protobuf 5.29.3 在内存建立两代描述符，等价于用两套小型消息定义生成两个独立的读写类型。每次先由新类型编码，再由旧类型解码、完整重序列化，最后由新类型读回。这个小实验检验的是 Protobuf 二进制消息演进，和上面 Flight 所用的 Arrow 业务列模式分开。运行 `D:/Anaconda/python.exe -X utf8 教材/code/ch38/wire_compat.py` 即可核对。[兼容性实验源文件](./code/ch38/wire_compat.py)

```python
"""Read a new Protobuf message with both generations of the binary contract."""
from google.protobuf import descriptor_pb2 as desc, descriptor_pool, message_factory


def report_type(extra):
    file = desc.FileDescriptorProto(name="report.proto", package="lab", syntax="proto3")
    msg = file.message_type.add(name="Report")
    msg.field.add(name="pos", number=1, type=desc.FieldDescriptorProto.TYPE_INT64)
    msg.oneof_decl.add(name="evidence")
    msg.field.add(name="cov_bp2", number=2, type=desc.FieldDescriptorProto.TYPE_STRING,
                  oneof_index=0)
    if extra:
        msg.field.add(name="quality", number=3, type=desc.FieldDescriptorProto.TYPE_STRING)
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName("lab.Report"))


if __name__ == "__main__":
    old, new = report_type(False), report_type(True)
    for value in (None, "0", "-11/3"):
        produced = new(pos=2, quality="checked")
        if value is not None:
            produced.cov_bp2 = value
        read = old.FromString(produced.SerializeToString())
        actual = read.cov_bp2 if read.HasField("cov_bp2") else None
        relayed = new.FromString(read.SerializeToString())
        assert (read.pos, actual, relayed.quality) == (2, value, "checked")
        print(repr(actual), relayed.quality)
```

输出依次为 `None checked`、`'0' checked`、`'-11/3' checked`。旧读取器能读出原字段，还能在这个完整二进制往返中保留不认识的字段。若旧中间件只把它知道的两列放入一个新消息，或先转成另一个缺少未知字段的表示再重建，`quality` 就可能消失。新增字段还必须允许旧生产者省略：新消费者若把缺少 `quality` 一律判为“已审核”，就算消息格式兼容，金融解释也会出错。上线前应双向检查新写旧读与旧写新读，再检验中间转发是否保留必要信息。

### 怎样把协议验收写得能发现错误

对本例，可以把验收分为四次独立提问。第一，给定同一截止与快照，各协议返回哪几个位置？检查顺序和集合。第二，每个位置的有效样本、资产窗口、单位、业务版本、空值是否相同？检查字段及交叉约束。第三，何时能看见该报告，又何时才完成判读？对边界秒前后分别查询。第四，断线重送以后，业务动作有几次，首次时刻是否改变？检查持久状态。只对比消息数量会漏掉“3出现两次，4消失”这种故障；只看最终两个窗口会漏掉首次覆盖不足和事项开启的历史。

平台上线还涉及权限、传输加密、浏览器来源检查、日志脱敏、请求与订阅配额。若甲租户有权读全部窗口，乙租户只可看甲窗，必须分别限制 HTTP 查询条件、WebSocket 订阅和 Flight 票据可读范围。哪怕全都通过同一个登录入口，只在一个处理器做授权仍会造成三个出口语义不一致。实验绑定回环地址供本机复现，固定票据是数据标识；生产授权应在读取时检查，并明确权限撤销后如何终止长连接。测量也要区分请求码、报告状态、发送积压、最后连续确认、断线后补齐时间，才能解释一次“看板不动”的原因。

## 本章总结

开头的断线只需换一个问题就能恢复。用户已经可靠地处理到位置3，就订阅“位置3之后”的股金流，乙窗修订在位置4；如果只敢确认到2，就让3重投一次，由本地事务识别重复。历史研究另有一个条件：下载开始时固定可见截止和提交上界，后续页面始终遵守同一快照。

HTTP 给研究员可引用的历史资源，WebSocket 给值班员双向订阅，gRPC 上的 Flight 给内部程序有类型的批量数据。协议各有所长，只有三者对版本、单位、缺失和可见时刻给出相同解释，后续的状态识别模型和预警服务才有共同输入。接口验证能证明五份人工报告被准确传递；模型是否有识别能力要靠时间切分的独立评估，预测收益和交易结果还有各自的目标与验证条件。

## 分层练习与详细参考答案

**1．资源与证据。** 甲窗在189秒没有发布，190秒有一份只能提供一个收益配对的报告。分别设计两次 HTTP 应答。若190秒的数据库连接失败又怎么办？

**解。** 对已定义的甲窗，两次合法的截至查询都可返回200。第一份写 `not_published` 和截止189，第二份写 `insufficient`、截止190、位置0、版本1、有效配对1以及空协方差。第二份有报告身份，可以参与发布及时性考核。数据库连接失败时无法判断有无报告，返回适当服务错误并记录故障；若确认暂时不可用可返回503。把内部故障翻译成 `not_published`，会让使用者得出一条系统根本没有证实的结论。

**2．手算分页。** 五份报告已全部提交，以86410为截止，每页一项，从 `after=2` 开始。分别用唯一位置和“可见秒严格增加”翻完剩余报告。为什么把排序改为“时间升序，然后位置升序”仍可能错？

**解。** 用唯一位置时，第一项为3，下一次从3以后取4，然后结束。若先按时间选到了位置3，把86410存为唯一游标，后续条件就会把同秒的位置4排除。即使排序使用两个键，筛选仍只比较时间也会漏。用复合游标时，下一页应接受时间更大，或时间相等且位置更大的行；排序、过滤和游标编码需采用同一套键。

**3．证明与反例。** 某服务允许把已发布的业务行原地改写，分页已保存高位 H。能否证明同一次下载得到同一个历史状态？如果 HTTP 请求保持时间较长，应直接让数据库事务跨多个用户请求吗？

**解。** 不能仅由 H 证明。第一页读完位置1时它是旧值，随后位置1与尚未读的2在一个事务里同时修改；第二页读到位置2新值，下载会混合两个数据库状态，尽管所有位置都小于等于 H。本书用不可变发布行消除这种变化。可选办法还有数据库提供的版本化快照或预先封存的导出文件，均须给快照标识和保留期。保持事务跨长时间的用户操作会占用连接和数据库版本资源，还要处理用户关页和超时；应按引擎特性和实际持续时间测量，再决定是否采用。

**4．轮询预算。** 240个看板共享“平均发现等待不超过1秒、每秒平均请求数不超过100次”的要求。沿用均匀相位模型，固定轮询周期能否同时满足？如果读者都在行情公布前一瞬查询一次会怎样？

**解。** 平均等待为 Δ/2，第一项要求 Δ 不大于2秒。请求率为240/Δ，第二项要求 Δ 至少2.4秒。两个区间没有交集。若选择2秒，请求率为120次每秒；若选择2.4秒，平均等待为1.2秒。若发布相位总是紧随一次查询之后，等待几乎是整个周期，原均匀模型低估了延迟。可比较按发布事件推送、代理合并上游查询或按用户时效分级；分别测上游和边缘的负载。

**5．确认窗口。** 看板每秒必须应用120项，平均从送出到应用确认需要50毫秒。理想稳定条件下至少允许多少项在途？改成六项后位置105先于104处理完成，可以累计确认到105吗？

**解。** 在途平均需求为120乘0.05等于6项，因此上限至少为6；达到该整数下界并没有留出抖动余量。若103及以前都完成，105先完成而104未完成，最高连续完成仍为103。客户端可以记105已完成但暂缓累计确认，等104提交后再推进到105。否则刚确认完105就发生故障时，服务端从106开始重放，会跳过104。允许乱序完成时还应检验同一窗口的有状态运算能否并行，不能只保证游标连续。

**6．编程复核。** 保留主程序的五行输入，逐次把冻结实验的页大小改为1、2、3。写出完整冻结结果，并计算各需几页。然后去掉下一页链接中的 `hi`，解释哪项断言会找到错误。

**解。** 上界为3，四个位置相同。大小1时页面为 [0]、[1]、[2]、[3]；大小2时为 [0,1]、[2,3]；大小3时为 [0,1,2]、[3]。本机用三个页大小分别复核过，最终都是四份。若返回链接丢了 `hi`，第二次请求会用新上界4，三种大小都会把4带进原遍历，冻结位置序列断言失败。如果把测试改成“页内各位置都不重复”，这个错误就检测不到，因为额外来的4本身没有重复。

**7．金融分析。** 研究员在第86422秒截图，声称“甲乙两个窗口的次日修订都已触发并登记了新预警”。根据实跑结果指出每个动词该查哪项证据。

**解。** 两份次日修订在86410都已发布，且两个数值都达到第37章的教学复核阈值。甲的判读在86420登记，前一次有效状态是 clear，此次新开事项。乙的此次判读要到86425才登记，即使登记后其开启位也为0，因为乙在248秒已经 active。到86422可以说甲的新事项已在本地登记、乙修订已经可读，乙本次判读尚未登记。若进一步声称通知已经送到人手中，需渠道回执。两个重叠窗口的负协方差来自人工小样本，可以用来说明数据修订如何传导，无法据此估计真实资产的下一期收益。

**8．二进制契约。** 用兼容性程序在旧读端解码后，构造 `old(pos=read.pos)`，仅在有证据时复制 `cov_bp2`，将这个新建对象序列化给新消费者。它还会看到 `quality="checked"` 吗？如何验收这个改动？

**解。** 新建对象没有收到未知字段的原始编码。将它序列化后，新类型只能读到 `quality` 的默认空串。旧对象整体重序列化能保留未知字段，新建对象只复制已知字段会把它丢掉。可对三组输入断言业务值及 `HasField` 结果照旧，同时断言重建路径的新类型读回空串；再查新消费者会把空串解释为“质量未知”还是错误地当成“已审核”。这能区分传输事实与业务后果。本机另行验证了该重建路径。

**9．选型与故障诊断。** 一个研究员每晚下载大批量冻结数据，另有十个浏览器只看异常窗口。项目给所有用户统一开 WebSocket，理由是“一条连接省事”。提出两种方案，说明用何种指标决定。

**解。** 可以让研究员通过可恢复的 HTTP 分页或导出文件下载，也可在内部用 Flight 流式接收列批次，比较总读取时间、峰值内存、部分失败后的重读量和客户端安装成本。浏览器可按窗口订阅，若只需单向稀疏提醒，可比较 SSE 与低频轮询；需要随时改订阅和发送应用确认时，再评估 WebSocket。需事先定义是展示最新状态还是必须留存每次异常开启。若后者成立，订阅要能按身份重放。验收同时测首条提醒时间、漏读、重复事项和重连后的追平时间。看吞吐量最高的方案无法独自回答这四个问题。

**10．开放式工程设计。** 现在平台要提供“所有资产”和“我有权限的资产”两种视图，日志只保留两天，部分看板会离线三天。设计一套从登录、首次取数到过期恢复的契约，并给出判断方案是否合格的试验。

**参考解。** 先写清用户要恢复的是“当前最新屏幕”还是“三天的每一次事项”。前者可从新授权范围内的快照重建，后者需要更长历史、归档补读或明确声明缺失区间。给快照和订阅绑定流身份、过滤条件、权限范围及协议版本；页令牌不能把原用户的读取权传给持令牌的其他人。客户端完整提交快照后按对应的连续位置订阅。过滤流若跳号，服务端应定义能表示“已检查到这个源位置”的恢复令牌，不能把每个缺号都判为故障。重连点过期返回显式重置说明，同时告知可补读的最早位置；权限撤销后停止推送无权记录，按约定更新本地视图。试验应覆盖同秒双修订、翻页中权限变化、三日离线、提交后确认丢失、越权票据及慢客户端与快客户端并存。评分按业务恢复目标、时间与身份、授权一致性、过期恢复、可证伪的测试各2分。

## 推荐教材与延伸阅读

- Roy T. Fielding，2000，博士论文 *Architectural Styles and the Design of Network-based Software Architectures* 第5章，重点5.1和5.2。适合已有一个可用 HTTP 接口后，回看“资源”和“表示”各指什么，把 REST 的约束和框架用法分开理解。[作者所在高校的公开论文](https://ics.uci.edu/~fielding/pubs/dissertation/rest_arch_style.htm)
- R. Fielding、M. Nottingham、J. Reschke，2022，RFC 9110，重点第9节方法、第13节条件请求和第15节状态码。适合写第一版查询契约时核对200、206、304、400和404的使用条件。[RFC Editor](https://www.rfc-editor.org/rfc/rfc9110.html)
- Google API Improvement Proposals，2019，AIP-158 *Pagination*。定位 Guidance、Opacity 和 Backwards compatibility，用来检查分页从首版引入、下一页参数和令牌的使用方式。适合能写列表接口的读者。[官方设计指南](https://google.aip.dev/158)
- I. Fette、A. Melnikov，2011，RFC 6455，重点第4节握手、第5节数据帧及控制帧、第7节关闭。先跑通本例，再区分协议控制帧与应用确认。aiohttp 项目持续维护的 WebSocket 小节可对照本章的异步收发代码。[RFC Editor](https://www.rfc-editor.org/rfc/rfc6455.html) · [aiohttp 官方示例](https://docs.aiohttp.org/en/stable/web_quickstart.html#websockets)
- gRPC 项目，持续更新，*Core concepts, architecture and lifecycle* 中的服务方法与调用生命周期，以及 *Deadlines*。适合从单机函数走向内部 RPC 时阅读，特别留意服务端和客户端观察到的完成状态。[核心概念](https://grpc.io/docs/what-is-grpc/core-concepts/) · [截止期限](https://grpc.io/docs/guides/deadlines/)
- Apache Arrow 项目，持续更新，*Arrow Flight RPC* 的 RPC Methods and Request Patterns，重点 `DoGet`、Ticket 和 RecordBatch。适合准备批量传输金融面板的读者，对照实验区分数据集身份、流式方法及列模式。[协议定义](https://arrow.apache.org/docs/format/Flight.html) · [Python Flight](https://arrow.apache.org/docs/python/flight.html)
- Protocol Buffers 项目，持续更新，*Language Guide (proto 3)* 中的 Updating A Message Type、Unknown Fields、Oneof。适合完成兼容性实验后，追踪字段编号、存在性与中间层重序列化的影响。[官方语言指南](https://protobuf.dev/programming-guides/proto3/)

**续写位置。** 第38章完。下一章从39.1「服务输入输出、幂等性与错误分类」开始。
