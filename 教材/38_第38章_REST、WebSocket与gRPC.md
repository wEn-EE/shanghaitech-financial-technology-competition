# 第38章　REST、WebSocket与gRPC

甲、乙两个窗口的最后一次修订都在第86410秒发布。看板刚收到甲窗口的报告，连接就断了。重新连上以后，值班人员看到屏幕上最后的发布时间是86410，便请服务器把“第86410秒以后发布的报告”发过来。

服务器筛选出发布时间严格晚于第86410秒的报告。乙窗口的修订明明还在数据库里，却恰好和甲窗口的修订记在同一秒，因此没有被选中。值班人员记住了最后一个时间，却没有记下这一秒内的两份报告究竟处理到了哪一份。

第37章给每份报告分配了连续的发布位置。甲窗口的这次修订在位置3，乙窗口的在位置4。如果看板告诉服务器“我已经处理完位置3”，服务器就知道应该从位置4继续发送。

研究员希望一页一页地翻阅历史，值班人员希望看板在有新报告时自动更新，内部计算程序则需要成批读取数据。三种读者用不同的网络接口取得同一批报告。为了检验它们读到的内容是否一致，实验会在翻页中途发布一个新版本，还会在看板已经保存判读、尚未回复确认时中断连接。

学习本章前，请先熟悉第36章的发布表和第37章的判读记录，理解为什么样本协方差至少需要两组配对收益。学完以后，你应当能设计带截止时间的历史查询，说明分页期间还有新报告发布时怎样避免漏读和重复。你还应当能给实时看板安排订阅、确认、取消和恢复，读懂一次 gRPC 调用中的请求、响应和截止期限，并设计测试来发现计量单位变化、把缺失当成零和遗漏同一秒内其他修订等错误。

## 38.1 资源建模、状态码、分页与接口版本

### 把值班员的问题变成可以反复访问的资源

研究员想查看甲窗口在第193秒已经公开的报告。浏览器需要一个可以反复访问的地址，服务器需要知道地址所指的内容，还要决定把这些内容组织成什么格式传给浏览器。

在表述性状态转移（Representational State Transfer，REST）这种架构风格里，可以命名的业务对象或集合称为资源（resource）。客户端和服务器通过统一资源标识符（Uniform Resource Identifier，URI）指向同一个资源。某次访问返回的具体内容称为资源的表示（representation）。例如，服务端用 JSON 返回的那份报告就是一种表示。客户端可以把它画在看板上，也可以保存下来，或沿着其中的链接继续读取下一页。

实验采用 REST 风格的只读 HTTP 接口。每次请求都带上完成查询所需的信息，响应中的链接告诉读者怎样继续翻页。Fielding 还讨论了缓存、分层和超媒体等方面的约束。[Fielding，博士论文第5章](https://ics.uci.edu/~fielding/pubs/dissertation/rest_arch_style.htm)

即使限定了甲窗口和查询截止时间，“查询报告”仍有两种常见的含义。值班人员要还原当时的屏幕，只需读出截至那个时刻可见的最新版本。研究人员想弄清第一版后来经过了哪些更正，就需要按发布顺序取得历次版本。因此，接口分别提供窗口查询和发布历史查询。

| 本章实际入口 | 资源或动作 | 读者可以依赖的含义 |
|---|---|---|
| `GET /v1/windows/1?at=193` | 截至第193秒的甲窗口报告 | 取不晚于第193秒发布的最后一个版本，返回有效配对数和报告状态 |
| `GET /v1/reports?at=86410&size=2` | 截至第86410秒的发布历史 | 按发布位置升序排列，每页最多两份，返回本次读取的位置上界和下一页链接 |
| 将 `/v1/stream?after=2` 升级为 WebSocket 连接 | 订阅股票与黄金的联动报告 | 客户端已处理到位置2，服务器从位置3起补发，随后继续发送新发布的报告 |
| 用快照票据调用 Flight 的 `DoGet` | 读取已经封存的数据集 | 按批次返回带有数据类型的列，保留空值和协方差的精确分数 |

超文本传输协议（Hypertext Transfer Protocol，HTTP）规定，GET 用来取得目标资源的表示。GET 是安全方法，意思是调用者请求的是读取操作。幂等性则关心重复发送相同请求，对服务器上的业务状态会产生什么影响。

假设值班人员先后两次查询甲窗口的最新报告，恰好在两次查询之间，特征服务发布了修订。第二次会读到新值，但两次查询本身都没有修改报告。若研究员明天还希望下载今天看到的那份数据，就要另外记下这次读取的是哪个快照。[RFC 9110，第9节](https://www.rfc-editor.org/rfc/rfc9110.html#section-9)

把甲窗口的查询截止时间从第189秒移到第190秒，再移到第193秒。三次查询都能正常完成，但只有最后一次取得了足够多的配对收益，可以用来计算样本协方差。

| 请求条件 | HTTP 结果 | 业务结果 | 看板应该写什么 |
|---|---:|---|---|
| `at=189` | 200 | `not_published` | 在这个截止时刻尚无已发布报告 |
| `at=190` | 200 | `insufficient`，1个配对，协方差为空 | 已发布，样本不足 |
| `at=193` | 200 | `available`，3个配对 | 甲 v2，协方差−39687/40040平方基点 |
| 查询未定义的窗口3 | 404 | 该窗口资源不存在 | 检查窗口标识 |
| 页大小为0或游标超出给定时点的上界 | 400 | 请求参数违反本接口约定 | 修正请求，保留诊断信息 |

截至第189秒，历史集合可以正常返回200和一个空列表。窗口3却根本没有定义，所以查询它会得到404。拿到空列表的客户端可以等下一份报告发布，拿到404的客户端则应检查窗口编号。

若数据库连接失败，服务器连是否已有报告都无法查清。如果此时仍返回空列表，值班人员就会误以为今天没有修订。对于暂时不可用的服务，可以返回503，并在能够估计恢复时间时给出重试提示。

第二页仍然是一次完整的分页查询，服务器返回200。HTTP 的206用于客户端按范围请求资源表示的一部分，例如一个文件中的一段字节。[RFC 9110，第15节](https://www.rfc-editor.org/rfc/rfc9110.html#section-15)

### 截止时刻、快照上界、翻页位置分别约束什么

第36章的发布程序按以下顺序保存了五份报告。股票 EQ_DEMO 和黄金 GOLD_DEMO 都使用合成行情，时间以模拟秒计。

| 位置 | 窗口与版本 | 发布时间（秒） | 有效配对数 | 协方差（平方基点） |
|---:|---|---:|---:|---:|
| 0 | 甲 v1 | 190 | 1 | 空 |
| 1 | 甲 v2 | 193 | 3 | −39687/40040 |
| 2 | 乙 v1 | 248 | 3 | −11/3 |
| 3 | 甲 v3 | 86410 | 3 | −24114522031/1207326120 |
| 4 | 乙 v2 | 86410 | 3 | −510641/30153 |

研究员填入的截止时间，限定了最晚可以使用什么时候发布的报告。下载第一页时，服务器还要记下当时已经提交并符合条件的最后一个位置，这就是这次下载的快照上界。以后每翻一页，客户端再记下这一次已经取到哪个位置，作为下一次翻页的起点。

试着只用发布时间翻页，每页取一份。读到位置3以后，若要求下一份报告的时间严格大于86410，位置4就被漏掉了。如果改成大于或等于86410，服务器又可能一次次选回位置3。时间限制了报告可以有多晚，位置才把同一秒里的两条记录排出先后。

把第 i 份报告的发布位置记为 pᵢ，发布时间记为 vᵢ，用户指定的截止时间记为 t。服务器在同一次一致读取中，选出已经提交并且发布时间不晚于 t 的记录，再从这些记录里找出最大的位置 H。

```math
H=\max\bigl(\lbrace p_i\mid v_i\leq t\rbrace\cup\lbrace-1\rbrace\bigr).
```

把−1也放进取最大值的集合。这样，即使一份合格报告也没有，H 仍有定义。发布位置从0开始连续编号，发布时间沿位置顺序保持不变或向后移动，已经发布的记录也保留原样。因此，有报告时，符合条件的位置恰好从0排到 H。

设每页最多返回 m 份报告，前一页最后一份的位置是 a。第一次读取以前把 a 设为−1。下一页从 a+1 开始，最多读到 a+m，同时还要在 H 处停下。用区间表示就是

```math
a\lt p\leq\min(a+m,H).
```

每读完一页，就把 a 更新为这一页实际返回的最后一个位置。下一页从它后面的第一个位置开始，所以不会重复上一页的末项，也不会跳过两页之间的记录。只要还有未读项并且 m 大于零，每次请求都至少能读到一项。位置从0数到 H，共有 H+1 份报告，除以每页的容量，不足一页的部分也要占一页，所以非空快照需要的页数为

```math
N_{\mathrm{pages}}=\left\lceil\frac{H+1}{m}\right\rceil.
```

空快照的数据页数是零，客户端仍要发出一次请求才能得知结果为空。

如果研究员只查甲窗口，筛选后剩下的位置是0、1、3。前两个位置取完以后，还要继续查位置3。数据库可以执行 `WHERE pos > :after AND pos <= :high AND win = :win ORDER BY pos LIMIT :size` ，把实际返回的最后一个位置作为下一页的起点。为了判断后面还有没有数据，可以多查一条，只向用户交付前 m 条。下一次查询仍然从第 m 条以后开始，刚才多查的那条自然会成为下一页的第一条。每一页都要应用相同的筛选规则，并核对当前用户的访问权限。

现在把发布时间相同的两条修订分开提交。甲窗口的第3版刚提交，乙窗口的第2版还没有提交。研究员要求查到第86410秒，每页两条。此时 H=3，第一页是位置0、1。

在研究员打开第二页之前，乙窗口的第2版也提交了。它的发布时间同样是第86410秒，位置却是4。若每次翻页都重新寻找最大位置，原定只读到位置3的下载就会多出一条。沿第一页给出的链接访问时，上界仍是3，第二页只返回位置2、3，下载到此结束。

研究员重新发起一次查询，截止时间仍填86410，此时服务器可以选到 H=4。新下载会包含五份报告。保存实验数据时，把截止时间和快照上界一起记下来，就能解释为什么两次下载相差一份。

偏移分页（offset pagination）告诉服务器先跳过多少行，适合规模较小、顺序稳定且需要跳页的集合。按发布位置升序显示时，新报告追加在末尾，旧报告的位置不受影响。如果把最新的报告放在最前面，原来的顺序是4、3、2、1、0，第一页取到4、3。头部新增位置5以后，第二页跳过两行，取到的就是3、2，位置3又出现了一次。

按键分页（keyset pagination）让服务器根据已经返回的排序键继续查找。若先按发布时间排序，同一秒内又允许出现多条记录，就要用唯一的发布位置进一步区分。排序、翻页条件和索引应采用一致的键顺序。验收时逐项比较发布位置，才能发现重复了一条又恰好少了一条的情况。

实验把 `at` 、 `hi` 和 `after` 直接写在链接中，便于观察每次翻页时哪些值发生变化。客户端沿 `next` 返回的链接继续访问即可。正式产品也可以把这三个值连同筛选条件、排序方向、格式版本和有效期放进一个不透明的分页令牌。服务器每次仍要核验用户身份和访问范围，并事先规定令牌过期或查询条件改变以后如何处理。[Google AIP-158](https://google.aip.dev/158)

### 接口、消息和报告怎样分别记录版本

路径中的 `/v1` 表示接口的主版本，`eq_gold.cov.v1` 表示消息采用的字段格式，`甲 v3` 表示甲窗口的第3份报告。响应里的 `high=3` 仅表示这一次读取最多到位置3。行情更正会带来新的报告版本，原有接口通常可以继续使用。

若把协方差的单位从平方基点改成小数收益的协方差，情况就不同了。每列收益从基点换算成小数都要除以一万，两列离均差相乘时就要除以一亿。即使 JSON 中保存数值的方式完全相同，旧程序仍会拿原来的阈值作比较。可以为新单位增加明确命名的字段，或发布新的接口版本，在过渡期让使用者核对两种数值。

假设看板每次刷新时都要读取甲窗口的最新报告。上一回服务器返回的是第2版，浏览器已经把它保存在本地。这次能否省去重新下载正文的开销？服务器可以在上一次响应中为这份内容附上实体标签（entity tag，ETag）。浏览器再次请求时，在 `If-None-Match` 中带上这个标签。若服务器核对后发现内容仍然匹配，就可以返回304，让浏览器继续使用本地副本。

如果服务器只用“甲窗口”作为标签，发布第3版后标签仍旧相同，浏览器就有可能继续显示第2版。因此，设计标签时要考虑哪些变化会改变用户实际读到的内容。对于有权限限制的视图，还要规定谁可以缓存、缓存多长时间、不同用户能否共用同一份副本。本章实验先实现固定快照的分页。等到重复读取同一份报告的开销值得关注时，再加入条件请求并检验上述两种情形。[RFC 9110，第8.8与13节](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8)

## 38.2 实时推送、断线恢复与订阅控制

### 从每五秒查一次到有新报告就发

研究员下载历史报告时，可以读完一页再取下一页。值班员盯着看板时，却很难知道下一份报告何时发布。让浏览器每隔一段时间自动查询一次，就可以省去反复手动刷新的麻烦。这种办法叫作**轮询（polling）**。

假设浏览器每隔 Δ 秒查询一次，从上次查询到报告发布经过了 U 秒。报告刚发布时，距离下次查询还有 W=Δ−U 秒。我们先忽略网络传输、数据库查询和绘图所需的时间，并假设报告在两次查询之间的任何等长时段内发布的概率都相同。这样，U 在区间 [0, Δ] 上的概率密度为 1/Δ。把每种等待时间乘以相应的概率密度，再对整个区间积分，就得到平均等待时间。

```math
\mathrm{E}[W]=\frac{1}{\Delta}\int_0^\Delta(\Delta-u)\,\mathrm{d}u
=\frac{\Delta}{2}.
```

刚查完就发布的报告几乎要等满 Δ 秒，赶在下一次查询之前发布的报告则几乎无需等待。两种情形之间的等待时间均匀分布，平均值恰好是半个周期。

缩短周期需要额外付出多少代价？每个看板每隔 Δ 秒发出一次请求，C 个看板合起来平均每秒发出 C/Δ 次请求。假设有600个看板，每5秒查询一次，服务器平均每秒收到120次请求，值班员平均等2.5秒才发现新报告。若把查询周期改为1秒，平均等待时间会降到0.5秒，服务器平均每秒要处理的请求却会增加到600次。

给服务器估算容量时，还要看请求集中在什么时候。假如600个看板都在同一整秒发起查询，平均请求数会掩盖短时间内的高峰。反过来，假如行情总在查询刚结束时发布，平均等待时间就会接近整个周期。这两项估算分别依赖看板的查询安排和行情的发布规律，实际部署时可以从请求日志和发布时间记录中核对。

**WebSocket** 允许客户端和服务器在同一条连接上向对方发送消息。浏览器可以随时改变订阅条件，服务器也可以在新报告发布后立即推送。在经典的 HTTP/1.1 握手过程中，客户端先请求升级协议，服务器同意后返回101。此后，双方就可以交换数据帧和控制帧。一条业务消息有时会拆成若干个帧，网络库负责重新组装，因此调用一次 `receive_json` 得到的是一条完整的应用消息。

如果服务器发出 Ping 并收到了 Pong，就知道对方还能响应连接上的控制消息。此时甲窗口的第3版报告可能还在客户端的接收队列里。要知道客户端已经把哪一版报告写进了判读数据库，还得由客户端在写入成功后专门发来确认。下次浏览器重新连接时，双方也要约定恢复哪一条订阅、从哪一份报告接着读。[RFC 6455，第4、5、7节](https://www.rfc-editor.org/rfc/rfc6455.html)

### 下载历史报告以后，怎样接着收实时消息

看板通过 HTTP 读到了位置2，接下来建立 WebSocket 连接，要求服务器“从现在起只发新报告”。假如位置3恰好在这两步之间提交，第一次请求结束时它还没有发布，第二次请求开始时它又已经属于历史记录。两次请求都顺利完成，看板却漏了一份报告。

把顺序颠倒过来会怎样？先订阅，再下载快照。如果位置3在订阅生效后、快照生成前发布，它就会出现两次。合并结果时若直接把每条消息都记作一次修订，统计结果就会多算一次。

第37章的发布日志为每一份报告保留了唯一的位置。我们可以用这个位置给两次读取划定一条共同的界线。**先把上界为 H 的快照完整写入本地，再订阅所有位置严格大于 H 的报告。** 即使位置 H+1 在连接建立前就已发布，服务器也会从日志中把它补发过来。

这里的“完整”指的是所有页面都已处理完。第一页告诉看板这次最多能读到 H。若看板立刻把 H 记为已处理的位置，随后的下载一旦中断，重连后就会跳过剩下的页面。快照需要保存多少内容，还取决于看板要回答什么问题。每个窗口只留最新版本，足以重建当前画面。若值班员还想知道历史上一共启动过几次复核，就要另外保存累计次数，或从完整的事件记录重新计算。

本例只有一条可订阅的数据流，其中包含人工股票与黄金收益样本生成的各版报告。客户端在连接请求中带上 `after`，服务器用 `ready_after` 回告它将从哪个位置之后开始发送。等到下一份报告可用时，服务器先发这一份，然后等候客户端确认。

客户端用同一个本地事务保存该位置的判读结果、是否新开复核事项以及首次完成判读的时刻。事务提交成功后，客户端发出 `ack:位置`。服务器收到与刚才那份报告相符的应用层确认（acknowledgement，ACK）后，才发送下一份。服务器在本次连接中只需记住自己发到了哪里。断线后客户端应从本地已经提交的记录中查出恢复位置。

客户端也可以发送 `unsubscribe` 取消订阅，服务器用关闭码1000表示连接正常结束。如果服务器还在等位置3的确认，客户端却确认了位置4，服务器就用1008关闭连接。WebSocket 标准把1008留给违反策略的情形，具体的确认格式和先后顺序由本平台约定。[RFC 6455，第7.4节](https://www.rfc-editor.org/rfc/rfc6455.html#section-7.4)

| 连接在什么时候中断 | 本地事务已经保存了什么 | 重连后会收到什么 | 客户端如何处理 |
|---|---|---|---|
| 收到位置3，事务尚未提交 | 只处理到位置2 | 从位置2以后重新收到位置3 | 按首次收到这份报告的步骤处理 |
| 位置3已提交，确认尚未送达 | 已处理到位置3 | 若仍用旧位置2重连，会再次收到位置3 | 核对内容相同后保留首次判读的时刻 |
| 已确认位置3，位置4也已经发布 | 已处理到位置3 | 从位置3以后收到位置4 | 按报告版本判断是否需要开启新的复核事项 |
| 已经记下进度3，判读结果却尚未提交 | 记录的进度超前于实际处理进度 | 从位置3以后只会收到位置4 | 从历史记录补回漏掉的判读，并将进度与结果改为一同提交 |

最后一种故障发生在客户端。服务器照着它给出的位置补发，恰好会跳过尚未处理完的报告。排查时可以分别问三个问题。客户端读完了消息吗？判读结果已经提交了吗？值班人员收到通知了吗？在本章的约定下，客户端发出的 ACK 对应第二件事。要追查第三件事，还得去通知服务中按事项编号查找送达回执。

### 慢客户端怎样影响快客户端

服务器在等确认时还能发多少份报告？我们把已经发出、尚未得到确认的报告称为**在途报告**，用 K 表示同一条连接最多允许有多少份报告在途。这一上限也称为确认窗口的大小。设一份报告从发出到收到确认平均需要 R 秒。

假设系统进入稳定状态后，我们连续观察 T 秒，其间共收到 n 份报告的确认。若给每份报告画一条从发出延伸到确认的横线，把线段的长度全部加起来，得到的总时间约为 nR。也可以在图上从左到右移动一条竖线。每一刻，竖线穿过几条横线，就有几份报告正在等待确认。把这个数量对时间积分，得到的正是刚才那些横线的总长度。

观察开始时可能已有报告在途，结束时也可能还有报告未得到确认。观察期足够长、这两端的影响可以忽略时，把总长度除以 T 就得到平均在途数量。再用 K 限制这个平均数，就能推算连接每秒最多可以确认多少份报告。

```math
\overline{L}\simeq\frac{nR}{T}=qR,\qquad
\overline{L}\leq K,\qquad q\lesssim\frac{K}{R}.
```

式中的 q=n/T 表示平均每秒确认的报告数。当 K=1、R=0.04秒时，哪怕服务器一直有报告待发，一条连接平均每秒至多也只能确认约25份。把 K 增至8，理想上限才会提高到每秒约200份。如果数据库先达到处理上限，或者增大窗口以后确认时间也随之增长，实际吞吐量就会低于这个估计。断线时需要逐份核对的报告也会增多。

本章采用每发一份就停下来等确认的方式，便于观察提交与确认之间的那段时间。如果客户端可以同时处理多份报告，还要约定一次确认代表哪些报告已经完成。采用**累计确认**时，只能确认到连续处理完的最高位置。例如，位置4已经处理完，位置3的事务却仍在执行。此时若确认到4，服务器就会把位置3也当成已经处理完的报告。

程序给每一条连接单独记录确认进度。发送协程拿到共享的条件锁以后，只在锁内选出下一条内容已经固定的消息，随即释放锁，再等待网络发送完成。这样，即使一个看板迟迟没有答复，其他看板也能继续从日志中选取消息。

要让服务器长期稳定运行，还得限制每个用户的订阅数、每条消息的大小、等候确认的时长以及一次补发的历史记录数。确认窗口限制的是应用程序已经发出而尚未得到确认的报告数。操作系统的套接字缓冲区、网络库的缓冲区和服务器保留的历史日志仍要分别占用空间。本例为了方便手算，将整份账本载入内存。历史记录增多以后，可以通过索引分批读取日志，只把经常访问的部分保留在内存中。

如果看板离线太久，所需的报告已经超过日志的保留期，服务器应当说明从哪里开始还有记录、哪些报告需要另从归档中查找，并要求看板重新下载快照。若只是网络暂时中断，可以让客户端在每次重试失败后逐渐延长等待时间，直到预先规定的上限。再给每次等待加一点随机变化，就能减少所有看板同时重连带来的压力。

有些浏览器只需要接收服务器发来的提醒。这时还可以考虑服务器发送事件（Server-Sent Events，SSE），需要确认时再单独提交 HTTP 请求。选择轮询、SSE 或 WebSocket 时，除了看双方各自要发什么消息，也要看断线后需要恢复哪些记录。三种方式都得先约定一个能够表示处理进度的位置。

## 38.3 协议取舍、契约测试和向后兼容

### gRPC 调用的对象与一份报告的字段

内部的统计程序想要取回一批报告。开发者可以把这项操作定义成一个方法，并事先约定方法的名称、输入和返回值。一个进程通过网络调用另一个进程提供的方法，这种交互方式叫作**远程过程调用（Remote Procedure Call，RPC）**。

gRPC 常用 Protocol Buffers（Protobuf，协议缓冲区）描述服务和消息。工具根据这些定义为客户端和服务器生成相应的代码。客户端调用的是本地的一段代理代码，称为存根（stub）。它接收请求参数，由运行库把请求编码后发给服务器，服务器再把请求交给相应的方法处理。阅读项目时，可以先从 `service` 中找到方法名，再查看请求和响应分别有哪些字段。调用的写法很像本地函数，但网络中断时，即使调用者没有收到响应，服务器也可能已经执行了部分操作。[gRPC 核心概念](https://grpc.io/docs/what-is-grpc/core-concepts/)

按照请求和响应各有多少条消息，gRPC 把方法分成四类。一元调用只交换一个请求和一个响应，适合查询某个窗口的快照。服务器端流式调用只需提交一个请求，服务器可以分多次发回结果，适合下载整张大表。客户端流式调用则允许客户端陆续发送多条输入，最后从服务器获得一个响应。如果双方都要不断发送消息，就可以使用双向流式调用。

为了观察第二种方法，本例使用 Anaconda 环境中已有的 Apache Arrow Flight，通过 gRPC 连接传输一批批带有列类型的记录。Flight 已经定义了 `DoGet(Ticket)` 方法。客户端提交一张标识数据集的票据，服务器就按批次返回这个数据集。实验双方事先约好了票据。在通用的工作流程中，客户端还可以先取得 FlightInfo，查明该连接哪台服务器、该提交哪张票据。Flight 规定了调用方法和数据批次的格式，平台仍要约定 `cov_bp2` 的金融单位、空值的含义以及记录的排列顺序。[Apache Arrow Flight 协议说明](https://arrow.apache.org/docs/format/Flight.html)

拿位置2的协方差来核对。HTTP 列表和 WebSocket 消息里都有字符串 `"-11/3"`，从 Flight 读回的那一列也应当是相同的字符串。三种方式都用整数记录位置和有效配对数，用空值表示暂时无法计算的协方差。

假如 Flight 客户端为了节省空间而把协方差转为整数，负十一除以三的小数部分就会丢失。程序照样能把整批数据读完，研究员却再也算不回原来的协方差。改用浮点数时，也要事先约定允许多大的误差，以及数值恰好落在判定阈值附近时如何处理。因此，验收程序会把解码后的记录逐行、逐字段与发布表进行比较。

假设从发出请求到取得结果一共只有150毫秒，排队和第一次远程调用已经花了60毫秒。第二次远程调用和返回结果合起来就只剩90毫秒。若再给第二次调用完整的150毫秒，它即使在自己的限时内返回，最初的调用者也可能早就停止等待了。

**截止期限**（deadline）规定调用者最晚愿意等到哪个时刻。把这个期限传给后续服务，各个环节就能根据剩余时间安排工作。超过期限以后，调用者即使放弃等待，服务器上已经完成的写入仍然存在，正在执行的代码也需要主动响应取消请求。读取内容已经固定的快照时，可以用同一张票据重试。若方法会登记复核事项，重试时就要沿用同一个事项编号，以免重复登记。

本例给 Flight 的读取操作留了5秒，给整轮异步实验留了30秒。这两个时限约束的是实际运行程序所花的时间。查询报告时使用的第86410秒则来自人工行情的时间线。[gRPC 截止期限指南](https://grpc.io/docs/guides/deadlines/)

| 读者任务 | 本章选择 | 选择依据与代价 |
|---|---|---|
| 研究员按指定时刻查询某个窗口，或下载一段历史 | REST 风格的 HTTP 接口 | 可以保存查询链接，直接检查响应，并从上次读完的页面继续下载。频繁轮询会增加请求数 |
| 浏览器等待更新、回传确认或取消订阅 | WebSocket | 双方共用一条连接收发消息。平台需要约定如何确认、恢复、探测连接，以及怎样处理读取过慢的客户端 |
| 内部统计程序要按同一份快照成批复核 | gRPC 上的 Flight | 每列都有明确的类型，适合成批处理。接收方需要相应的客户端和支持该协议的网络环境 |
| 在同一个进程中核对五行记录 | 直接调用函数 | 便于逐步调试，也能提供核对业务结果的基准。跨进程传输和编解码需要另外测试 |

这五行记录足以检验三种读取方式是否传递了相同的业务信息。如果要比较速度，实验还要固定数据量、快照版本、字段精度和连接复用方式，并约定怎样才算读取完成。例如，研究员可能关心第一行何时可以显示，统计程序则关心整批记录何时可以参与计算。建立连接、等待第一条记录、接收完整批次和把数据展开为客户端对象所花的时间，可以分开记录。本例用一次 `read_all` 读完小快照，方便逐行核对。处理几十万行的快照时，可以读完一批就处理一批，减少内存占用。

### 完整网络实验

第一次运行前，请先按[第29章](./29_第29章_消息队列、发布订阅与Kafka接入.md)的本地实验生成 `log.db`，再回到仓库根目录执行下面的命令。第一条命令会在第29章的实验目录中找到最近生成的人工行情账本。主程序读取这份账本，在临时目录中另建发布数据库和判读数据库，实验结束后自动清理。

本次使用本机 Anaconda 中已有的 aiohttp 3.11.10、PyArrow 25.0.1 和 Python 标准库。HTTP 与 WebSocket 通过 aiohttp 的测试服务器在本机回环网络上交换消息，Flight 则另外监听一个临时端口。三条路径都在本机运行，读者无需申请云服务凭据或向外网开放端口。[第37章判读器](./code/ch37/boundary_lab.py) · [本章主程序](./code/ch38/protocol_lab.py)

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

可以从位置3的报告开始跟读。`append` 先调用第36章的发布程序，等数据库事务提交后再刷新内存中的只读记录，随后唤醒正在等候新报告的订阅。`page` 选择本次查询的上界和页面内容时，中途没有把执行权交给其他协程。教学程序只有这一个发布入口，因此另一份报告无法在这两步之间插进来。

`stream` 为每条连接安排了两个协程。发送协程要等上一份报告已经确认、下一份报告也已提交，才会继续发送。接收协程随时都可以处理确认或取消订阅的消息。即使此时没有新行情，用户也能取消订阅，程序退出时会直接取消还在等待的发送协程。

把服务扩展到多个进程以后，一个进程中的条件变量只能唤醒本进程内的协程。其他实例可以订阅同一份持久化日志，也可以在接收通知之外定期查询有没有遗漏的记录。无论通过哪种方式得知有新报告，恢复读取时都要以日志中已经提交的位置为准。

`demo` 中的 HTTP 客户端和服务器虽然共用一个事件循环，请求仍会经过真实的网络套接字。Flight 客户端采用同步读取，程序专门把它放到工作线程中执行，以免其他协程在它等待响应时也被迫停下来。

程序从发布表导出五份报告，既用它们构造 Flight 快照，又把它们作为核对的依据。HTTP 返回的五行、发布表导出的五行和 Flight 解码后的五行应当完全相同。WebSocket 则把收到的消息直接交给第37章的判读程序。这样，即使某一种协议能够正常收发消息，只要改了字段名、误解了空值，或者重送时改写了首次判读结果，检验就有机会找出问题。

运行程序后，本机得到以下三行输出。

```text
frozen / fresh / Flight rows: 4 5 5
redelivered suffix: [3, 4] window states: ['not_published', 'insufficient', 'available']
durable decisions: [(0, 190, 0), (1, 193, 0), (2, 248, 1), (3, 86420, 1), (4, 86425, 0)]
```

第一行中的4、5、5分别是三次读取返回的报告数。第一次查询开始时，位置4尚未发布，所以沿着分页链接读到底也只有位置0至3。等位置4发布后，重新查询和读取 Flight 快照都能得到五份报告。程序还单独检查了每页只读一份的情形，确认从位置2以后可以依次读到3和4。

第二行中的 `[3, 4]` 是重连后实际收到的两个位置。位置3已经处理过，位置4上的乙窗口第2版报告则是第一次送到这个客户端。同一行的三个状态对应第189、190、193秒的查询。甲窗口先是还没有报告，接着有了报告但样本不足，最后才有了可用的协方差。

第三行的每个三元组依次记录发布位置、第一次完成判读的时刻和是否新开复核事项。位置3在第86420秒就已登记，第86425秒重发以后，数据库里仍然只有一条记录，时间也保留为86420。位置4到第86425秒才完成判读。乙窗口的复核事项先前已经开启，所以最后一个数是0。

程序还核对了错误确认与主动取消订阅时的关闭码1008和1000，以及三类查询错误和空结果。这里的网络消息确实经过了本机连接，判读时刻则由脚本指定。若要估计实际部署时的延迟，还要在目标网络上计时，并单独安排多节点故障实验。

### 第二个实验：旧程序能读新消息吗

假设旧客户端只认识 `pos` 和 `cov_bp2`，新生产者又增加了 `quality`。旧程序收到新消息时，靠什么判断哪一段字节仍然代表协方差？在 Protobuf 的二进制编码中，接收方靠字段编号识别字段。字段名方便开发者阅读，在转换为其他格式时也可能用到。因此，已经使用过的编号应当留给原来的含义。删除字段时，可以用 `reserved` 保留它的编号和名称，避免日后误用。

协方差还有一个格外容易混淆的情形。对采用隐式存在性规则的数值字段，接收方读到默认值0时，发送方既可能确实算出了0，也可能根本没有提供这个字段。若想区分两者，可以显式记录字段是否存在，也可以使用 `oneof`。本例把保存有理数原文的字符串字段放入 `oneof evidence` 中。没有这个字段表示样本不足，提供了文本 `"0"` 则表示确实算出了零。[Protobuf 语言指南，Updating A Message Type 与 Oneof](https://protobuf.dev/programming-guides/proto3/)

下面的程序用本机已有的 protobuf 5.29.3 在内存中建立两套消息描述，分别模拟升级前后的程序。先让新程序编码，旧程序读入后把整条消息重新编码，最后再让新程序读回来。观察最后一步，就能知道旧程序转发时有没有丢掉它不认识的字段。

这个实验单独检验 Protobuf 二进制消息的兼容性。上一个实验中 Flight 返回的业务数据采用 Arrow 的列定义，修改那些列时还需要单独检查。运行 `D:/Anaconda/python.exe -X utf8 教材/code/ch38/wire_compat.py` 可以复核下列结果。[兼容性实验源文件](./code/ch38/wire_compat.py)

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

程序依次输出 `None checked`、`'0' checked` 和 `'-11/3' checked`。第一列说明旧程序仍能区分缺失值、零和非零的协方差。第二列说明，旧程序虽然不认识 `quality`，但把整条二进制消息读入再写回时，这个字段还保留着。

如果中间程序新建一条消息，只把认识的两列复制进去，`quality` 就会丢失。再反过来想一想，旧生产者从来没有发过这个字段，新消费者收到它的消息时，应当把质量记为“尚未提供”。假若一律记为“已审核”，传输过程即使完全顺利，研究员看到的审核状态也会出错。升级前要分别检验新程序发送、旧程序接收的情形和旧程序发送、新程序接收的情形。消息会经过中间程序时，还要让它实际转发一次。

### 怎样把协议验收写得能发现错误

可以把程序中的检验分成四组，每一组都针对一种容易漏查的错误。

1. 固定查询截止时刻和快照，逐个比较返回的位置及其顺序。如果位置3出现了两次而位置4消失了，只数报告份数就发现不了错误。
2. 对同一位置核对资产、窗口、有效配对数、计量单位、报告版本和空值的含义。特别要检查样本不足时，客户端是否把空值改成了零。
3. 分别在报告发布和完成判读的前后查询。即使最终数值一样，一份当时尚未发布的报告也会改变历史研究可以使用的信息。
4. 让连接在本地事务提交后、确认送达前中断，再查复核事项的条数和首次登记时间。若只看最后两个窗口的状态，最初的样本不足和后来开启事项的过程都会被遮住。

平台上线时，三条读取路径还应遵守同一套访问权限。假设研究组可以查看全部窗口，演示账户只可查看甲窗口。那么 HTTP 的查询范围、WebSocket 的订阅范围和 Flight 票据能够读取的数据集都应当受到相同的限制。即便大家从同一个入口登录，任何一条读取路径漏做权限检查，都可能让演示账户读到乙窗口的报告。

本例只监听回环地址，固定票据用来标识数据集。实际部署时需要在读取时核验权限，并规定权限撤销后如何终止已有订阅。此外还要安排传输加密、浏览器来源检查、日志脱敏和请求配额。排查“看板一直不更新”时，可以先看请求是否成功、报告是否发布，再对照等待发送的报告数、最后连续确认的位置和重连后补齐历史所花的时间，找出处理停在哪一步。

## 本章总结

回到开头那次断线。如果看板已经把位置3的判读结果可靠地写入本地，重连时就请求从位置3之后继续。乙窗口的修订虽然和甲窗口在同一秒发布，却有自己的位置4。如果本地只查到位置2的提交记录，就从位置2以后重新接收，由本地事务处理可能重复到达的报告。研究员下载历史报告时，还需在下载开始时固定查询截止时刻和已提交位置的上界，让后面的每一页都属于同一份快照。

研究员通过 HTTP 引用一份历史报告，值班员通过 WebSocket 订阅更新并确认处理进度，内部程序通过 gRPC 上的 Flight 成批读取带有列类型的数据。三条路径对版本、单位、缺失值和可见时刻的解释一致，状态识别模型和预警服务才能使用同一份输入。本章核对了五份人工报告在传输前后的内容。接下来要评价模型识别市场状态的能力，还需按时间划分数据，安排独立评估。预测未来收益和评价交易策略也各有相应的目标与检验方法。

## 分层练习与详细参考答案

**1．资源与证据。** 第189秒，甲窗口还没有发布报告。到了第190秒，第一份报告已经发布，但其中只有一对有效收益。请为这两次查询分别设计 HTTP 响应。如果第190秒连接数据库失败，响应又该怎样变化？

**解。** 两次查询的都是已经定义的甲窗口，服务器正常完成查询时都可返回200。第一次在响应中写出 `not_published` 和截止时刻189。第二次写出 `insufficient`、截止时刻190、位置0、版本1和有效配对数1，协方差留空。虽然这时还算不出协方差，第一份报告已经发布，考核发布是否及时的时候应当计入这份报告。

若数据库连接失败，服务器这次根本没有查到发布记录，应返回相应的服务错误并记录故障。确认服务暂时不可用时，可以返回503。假如在这里也返回 `not_published`，值班人员会误以为发布环节出了问题。

**2．手算分页。** 五份报告已经全部提交。把查询截止时刻设为第86410秒，每页读一份，从 `after=2` 开始。请先按唯一位置翻页，再试一次每页只取发布时间严格晚于上一页最后一份报告的记录。为什么即使按时间和位置依次升序排列，第二种办法仍然可能漏读？

**解。** 按唯一位置翻页时，第一页取到位置3，下一页从位置3以后取到位置4，至此读完。若只把第一份报告的发布时间86410记作游标，下一页就只会选取第86410秒以后发布的报告。位置4恰好也在第86410秒发布，因此会被筛掉。排序只能改变已入选记录的次序，无法找回先前被筛掉的那一行。

若使用由时间和位置共同组成的游标，下一页应当接受两种记录。第一种的发布时间更晚，第二种的发布时间相同、位置却更大。筛选、排序和保存游标时都要用到这两个字段。

**3．证明与反例。** 某个服务允许在原处改写已经发布的记录。分页时虽然保存了位置上界 H，能否保证同一次下载获得的全部记录曾经在同一个时刻共存？如果用户要花很长时间才能翻完各页，是否适合让同一个数据库事务一直保持到最后一次请求结束？

**解。** 设第一页读到了位置1的旧值，随后一个事务同时修改了位置1和位置2。第二页读到的就是位置2的新值。在修改前，两个位置都是旧值。修改后，两个位置又都是新值。用户下载的那一对数值在数据库中从未同时出现过，尽管它们的位置都没有超过 H。

本书把更正写成新的发布记录，保留原来的内容。也可以让数据库提供带版本的快照，或提前导出一份固定的文件，再约定快照编号和保留期限。如果让用户在翻页期间一直占着一个事务，数据库就要保留连接和相应的历史版本。用户离开页面或请求超时以后还要及时释放资源。可以先测量典型的翻页时长和数据库保留旧版本的代价，再决定哪种做法合适。

**4．轮询预算。** 240个看板共享“平均发现等待不超过1秒、每秒平均请求数不超过100次”的要求。沿用均匀相位模型，固定轮询周期能否同时满足？如果读者都在行情公布前一瞬查询一次会怎样？

**解。** 根据平均等待时间 Δ/2 不超过1秒，可得 Δ 至多为2秒。再把每秒请求数240/Δ 限制在100以内，可得 Δ 至少为2.4秒。两个条件没有共同的取值。若选2秒，平均每秒要发120次请求。若选2.4秒，平均等待时间又会达到1.2秒。

如果每个看板总是在行情公布前刚好查过一次，这份行情几乎要再等一个完整周期才会被发现。此时均匀分布的假设已经不合适了。可以由服务器在行情发布后主动推送，或者由代理服务器代替多个看板合并查询。评价后一个方案时，要分别核对代理向数据源发起的请求数和各看板实际等候的时间。

**5．确认窗口。** 看板每秒要处理完120份报告，每份报告从发出到收到应用层确认平均需要50毫秒。在理想的稳定条件下，服务器至少应允许多少份报告同时在途？如果把上限设为六份，位置105先于104处理完，可以累计确认到105吗？

**解。** 先把50毫秒换成0.05秒。平均每秒完成120份，每份占用窗口0.05秒，所以平均同时在途的报告有120×0.05=6份。上限至少为6份。恰好设为6份时，只要有几次确认回来得慢一些，发送方就有可能停下来等待。

若位置103及以前均已完成，位置105已经完成而104还在处理，连续完成的最后一个位置仍是103。客户端可以先记下105的结果，等104的事务也提交后，再一次确认到105。假如提前确认到105，紧接着发生故障，服务器从106开始重放就会漏掉104。还要留意这两份报告是否属于同一个窗口。如果后一份的判断依赖前一份的结果，就得另外保证业务处理的先后顺序。

**6．编程复核。** 保留主程序的五份报告，依次把读取固定快照时每页的报告数改成1、2、3。写出每次下载各页的位置序列和总页数。再去掉下一页链接中的 `hi`，说明程序中的哪一项断言能发现这个错误。

**解。** 三次开始下载时的位置上界都是3，所以都应当读到位置0至3。每页一份时要读四页，依次是 [0]、[1]、[2]、[3]。每页两份时要读两页，依次是 [0,1]、[2,3]。每页三份时也要读两页，依次是 [0,1,2]、[3]。在本机分别运行这三种配置，最终都收到了四份报告。

程序在读完第一页后才发布位置4。如果下一页链接中丢了 `hi`，第二次查询就会重新取到上界4。三种配置都需要请求第二页，因此都会在下载过程中多读到位置4。检查 `frozen` 中的位置是否依次为 [0,1,2,3] 的断言就会失败。若只检查页面内有没有重复记录，额外读到的位置4恰好只出现一次，这项检查仍会通过。

**7．金融分析。** 研究员在第86422秒截了一张图，说“甲乙两个窗口的次日修订都已触发并登记了新预警”。请根据程序的运行结果，分别核对报告已经发布、数值达到阈值、判读已经登记和新开复核事项这四件事。

**解。** 第86410秒，两份次日修订都已发布，协方差也都达到了第37章设定的教学复核阈值。甲窗口上一次的有效状态是 `clear`，第86420秒登记这次判读时，系统为它新开了一项复核。因此在截图中，甲窗口已经有了新事项。

乙窗口在第248秒就已经进入 `active` 状态。截图时研究员能够读到它的修订报告，但判读程序要到第86425秒才会把这次结果写入数据库。写入以后它仍处于复核之中，原来的事项继续有效，所以记录里的 `opened` 为0。若还要知道值班人员何时收到通知，需要另查通知渠道的回执。

这里用两个相互重叠的小样本窗口，观察同一笔行情更正怎样改变两份报告。若要研究这种负协方差与真实资产下一期收益的关系，还需另行定义预测目标，在真实的历史数据上按时间顺序检验。

**8．二进制消息的兼容性。** 在兼容性程序中，让旧程序解码后另建一个 `old(pos=read.pos)` 对象。只有原消息提供了 `cov_bp2` 时，才把该字段复制过去。将新建的对象编码后交给新程序读取，它还会看到 `quality="checked"` 吗？如何验证你的判断？

**解。** 旧程序把原对象整体重新编码时，还带着先前读入的未知字段。新建的对象只收到程序明确复制过去的内容，其中没有 `quality`。新程序读回这条消息时，得到的是 `quality` 的默认值，也就是空字符串。

本机另外运行了这条重新构造消息的路径。可以让程序对三组输入逐一检查协方差的值和 `HasField` 的结果，确认缺失、零和非零都保持原样。接着检查两条路径读回的质量字段，原对象转发后应为 `checked`，新对象转发后应为空字符串。最后还要看接收方怎样解释空字符串。如果它把“质量未知”显示成“已审核”，就还需要修改业务判断。

**9．选型与故障诊断。** 一位研究员每晚要下载大量已经固定了版本的数据，另有十个浏览器只关注异常窗口。项目组为了方便，想让所有用户都使用 WebSocket。请提出两种可供比较的方案，并说明会根据哪些指标作出选择。

**解。** 一种方案是让研究员通过可以断点续传的 HTTP 分页或导出文件下载，浏览器通过 SSE 接收偶尔出现的异常提醒。另一种方案是让内部统计程序用 Flight 分批接收各列数据，让需要随时更改订阅、回传处理确认的浏览器使用 WebSocket。

研究员需要比较的是读完整批数据的时间、内存占用的峰值、中断以后要重新读取的数据量和安装客户端的成本。对浏览器，先问清楚用户只想看到当前状态，还是要保留每一次异常开始的记录。后一种情况要求服务器能按报告位置补发历史。可以用同一段包含断线的发布记录，分别测量第一条提醒等了多久、漏掉多少条、重复登记多少项，以及重连后要多久才能追上最新进度。

**10．开放式工程设计。** 现在平台要提供“所有资产”和“我有权限的资产”两种视图，日志只保留两天，部分看板会离线三天。设计一套从登录、首次取数到过期恢复的契约，并给出判断方案是否合格的试验。

**参考解。** 先请使用者说明，重新登录时只需看到当前画面，还是要逐项查阅离线三天中发生的所有事项。只恢复当前画面时，可以按登录后核准的权限重新下载快照。要找回三天的全部事项，在线日志只有两天，就得把更早的记录保存在归档中，或者延长保留期。若历史确已丢失，界面应明确列出缺失的时间范围。

登录后，服务器把快照和订阅都关联到同一条数据流、筛选条件、权限范围和协议版本。即使分页令牌被转交给另一个用户，服务器也要按当前请求者的权限核验。客户端把整份快照提交到本地以后，从相应的位置继续订阅。

用户只能看部分资产时，相邻两条可见记录的位置可能并不连续。例如，中间的一份报告属于用户无权查看的资产。服务器可以返回一个表示“已经检查到哪个源位置”的恢复令牌，让客户端知道此处已经检查完毕。若重连时令牌指向的历史已经过期，服务器要给出仍可补读的最早位置，指导客户端重新取得快照。用户的权限一旦被撤销，服务器还要停止相应的推送，客户端也要按约定更新本地视图。

测试时依次安排同秒发布两份修订、翻页期间改变权限、离线三天、提交后丢失确认、用越权票据取数，以及快慢两个客户端同时读取。评分时，恢复目标是否明确、时间和身份是否一致、各条路径是否统一核验权限、历史过期后能否按约定恢复、各项测试能否发现预设故障，每项2分。

## 推荐教材与延伸阅读

- Roy T. Fielding，2000，博士论文 *Architectural Styles and the Design of Network-based Software Architectures* 第5章，重点5.1和5.2。适合已有一个可用 HTTP 接口后，回看“资源”和“表示”各指什么，把 REST 的约束和框架用法分开理解。[作者所在高校的公开论文](https://ics.uci.edu/~fielding/pubs/dissertation/rest_arch_style.htm)
- R. Fielding、M. Nottingham、J. Reschke，2022，RFC 9110，重点第9节方法、第13节条件请求和第15节状态码。适合写第一版查询契约时核对200、206、304、400和404的使用条件。[RFC Editor](https://www.rfc-editor.org/rfc/rfc9110.html)
- Google API Improvement Proposals，2019，AIP-158 *Pagination*。定位 Guidance、Opacity 和 Backwards compatibility，用来检查分页从首版引入、下一页参数和令牌的使用方式。适合能写列表接口的读者。[官方设计指南](https://google.aip.dev/158)
- I. Fette、A. Melnikov，2011，RFC 6455，重点第4节握手、第5节数据帧及控制帧、第7节关闭。先跑通本例，再区分协议控制帧与应用确认。aiohttp 项目持续维护的 WebSocket 小节可对照本章的异步收发代码。[RFC Editor](https://www.rfc-editor.org/rfc/rfc6455.html) · [aiohttp 官方示例](https://docs.aiohttp.org/en/stable/web_quickstart.html#websockets)
- gRPC 项目，持续更新，*Core concepts, architecture and lifecycle* 中的服务方法与调用生命周期，以及 *Deadlines*。适合从单机函数走向内部 RPC 时阅读，特别留意服务端和客户端观察到的完成状态。[核心概念](https://grpc.io/docs/what-is-grpc/core-concepts/) · [截止期限](https://grpc.io/docs/guides/deadlines/)
- Apache Arrow 项目，持续更新，*Arrow Flight RPC* 的 RPC Methods and Request Patterns，重点 `DoGet`、Ticket 和 RecordBatch。适合准备批量传输金融面板的读者，对照实验区分数据集身份、流式方法及列模式。[协议定义](https://arrow.apache.org/docs/format/Flight.html) · [Python Flight](https://arrow.apache.org/docs/python/flight.html)
- Protocol Buffers 项目，持续更新，*Language Guide (proto 3)* 中的 Updating A Message Type、Unknown Fields、Oneof。适合完成兼容性实验后，追踪字段编号、存在性与中间层重序列化的影响。[官方语言指南](https://protobuf.dev/programming-guides/proto3/)

**续写位置。** 第38章完。下一章从39.1「服务输入输出、幂等性与错误分类」开始。
