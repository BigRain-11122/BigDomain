# BigDomain 司内提案面（创新提案轨）

> 法源：集团 ledger P-2026-09-28-02 自驱力生态机制 v2.1 增补令 ①（CEO 令 2026-09-28 ~10:1x「全面建立自驱力生态机制，全面激发创新和主动性，工作任务要拉满…」）。「入集团台账提案区或司内提案面」二选一——跨仓写禁令下本面=本司唯一可写承载面。
> 轨则：每窗（周轮节律）≥1 条；三句式=现象+建议+判据（判据先立 ≤3 问）；无需 CEO 令=法无禁止即可为（P-2026-09-26-03 承接）；试点窗 ≤2 周；判负留痕合法（负面结论也是产出）；连续两周零提案=值守轮点名催供。P1 级内容（商业化决策/定价/上线开闸）只呈批不执行（mandate 铁律）；新外部 API 触点先过三问门。
> 防双建注：自驱单 BD-SD1..3（P-2026-09-26-03 禁待令代·backlog 工作票·三件已全收口）与本面不重复——工作票=执行面·本面=提案记录面。
> 首回访：10-05 周轮（v2.1 ④·判据=提案 ≥1/司+空转事件趋零）。

## 提案记录（append-only·判负留痕）

### BD-PROP-001 自驱计量机器派生面（2026-09-28·窗 09-28~10-05·状态 adopted·10-05 首回访转正）

- 现象：v2.1 ④ 计量回访要求周报自驱面一行（空转事件数/提案数 applied 计等·首回访 10-05）——本司空转轮与提案数当前只在 state.json log 行内散记，无机器可派生计数面，回访时手工清点有错报风险（诚实律=宣称带证据）。
- 建议：status-export.json 增派生对象 self_drive（近 7 日窗 idle/no-pullable 轮计数自 state.json log 机械 grep·proposals 计数自本面状态列）·由收账脚本从实况文件派生（P-61 F3 律零写死）·不新增外部 API 触点。
- 判据（≤3 问）：①派生计数与 log/本面手工同窗对账一致？②export 仍过 ConvertFrom-Json 且零写死字段？③零新外部 API 触点（三问门未涉）？
- 回访判定（2026-10-05·R1221·v2.1 ④ 首回访窗）：判据 ①②③ 全过（R532 同窗验真在册+R556 回归套件在档+回访窗机械对账=派生计数与 log/本面同窗一致）→ 试点转正（原开态收口·转正常设面）——新窗 10-06 起每窗 ≥1 提案续轨；BD-PROP-002 试点窗内继续在册。

### BD-PROP-002 auto-saves 再蓄积保留窗清理常设步（2026-10-04·窗 09-28~10-05·状态 open·试点=本日 R1089 首跑）

- 现象：XL-16② 09-30 双清（R711 龄前清 346.1MB+R728 复清 320.6MB）后 4 天再蓄 1,064.9MB/604 件（~250MB/天·长假窗 10-08 外推 ~3GB·仓体 94%=缓存类）——单次清理不治再生，结构面缺保留窗节律。
- 建议：OSLoop 收账步增常设小步——auto-saves 超 500MB 即清 now−24h 龄前件（XL-16② 授权类沿用 R711/R728/R1089 先例·skills/tmp 永不清）；试点=本日 R1089 首跑（AC-C1..C5 预注册在板·实测释放 708.2MB）。
- 判据（≤3 问）：①清理后当日轮正常收账（commit+push 过）且 24h 窗内件零误删？②两周试点窗内 auto-saves 面不再越 1GB？③零 git 追踪面触碰（树净恒真·两态注记口径）？

### BD-PROP-003 W10/W15 双信号消费窗：月卡订阅消息提醒面判据注册+沙箱落地（2026-10-06·窗 10-06~10-13·状态 adopted·试点=本日 R1254 当轮闭环）

- 现象：W10（10-01 入册·《消保条例实施条例》第十条② 自动续费=接受服务前+续费日期前双时点显著提醒）与 W15（10-06 入册·订阅消息官方页直采=用户授权制触达通道）双信号在 intelligence-wall 结论应用表均注「设计件判据面增补=下轮 spec 修订窗消费」，但 spec 修订窗无触发机制无板面行——信号在册悬空无消费时点，研究→规格→实现链有断点；且 membership-spec 双时点提醒面零判据承载（MVP=手动续费注在册·W10 义务无 AC 行）。
- 建议：启动「信号消费窗」试点——当轮修订 membership-spec（§〇 到期前提醒 bullet+§一 AC-M17 判据预注册+§二.1 提醒域两表+§七 实现件两件·预注册纪律=先改判据表再动实现），落 src/sandbox/member/reminder.py+test_reminder.py（纯本地模拟：模板审核闸+一次性/长期两型授权预算账+日限执法缩比+到期前时点触发+双时点【待证】模拟旗+零静默丢失降级横幅队列+幂等复扫），证据入 qa/；自动续费执行面维持【待证】不预建（AC-MP1 同注）。
- 判据（≤3 问）：①spec 判据面含 W10 双时点（自动续费态【待证】注）+W15 通道约束（模板审核制/两型授权/日限两档）且 AC-M17 先于实现注册（预注册纪律·版本脚注 v0.2 在案）？②沙箱可跑：12 断言/10 判据面全绿+既有件零回归（test_member 25/16+entry_tier 7/7+reconcile 六查干净+CLI READY·qa/member-reminder-R1254.log 在盘）？③零新外部 API 触点（纯本地模拟·真实接线=bootstrap 窗三问门）+不预建律维持（MVP=手动续费单时点如实标注·on_accept 无义务面零落账不虚设）？
- 试点判定（2026-10-06·R1254·当轮闭环）：判据 ①②③ 全过——①spec v0.2 修订在盘（AC-M17 表行先于 reminder.py 落码）；②test_reminder 12 断言 10 判据面 failed=none+回归三件全绿（qa/member-reminder-R1254.log）；③零新触点（模块纯标准库+零 key）+MVP on_accept=not_required_mvp 零落账断言在案 → 提案面闭环转采用（adopted·实施件已在盘=本提案不留 open 尾巴）；窗 10-06..10-13 配额已清（本条=窗内第 1 条）。

### BD-PROP-004 qa 证据面月度归档常设步（2026-10-14·窗 10-14~10-21·状态 open·试点=下月度窗口轮）

- 现象：qa/ 证据面随轮线性膨胀（census 实测 1365 件·其中 RUNNER 全量载体 reconcile-all-R*.log 每轮一件 ~150-300KB/1370+ 行·与逐套件证据日志大量内容重复）·git 仓体随之增长（集团 GIT-BLOAT-GATE 软限 1MB/commit 在册）——qa writer census 基线机制在册但零回收节律。
- 建议：每月首个周日周轮（月度节律窗）把上月 reconcile-all-R*.log 载体 git mv 入 qa/archive/ 并 gzip（git 史零删改）·qa/ 活跃面仅留当月载体（矩阵发现面=qa/ 内 mtime-newest 合格件·归档不触发现面）+qa/archive-index.md 一轮一行 verdict 索引不缺。
- 判据（≤3 问）：①归档轮定向 commit 增量 ≤1MB 软限且 git log 全史保留（git mv 无删除面）？②归档后抽 3 件 gzip 解压读回 RUNNER PASS 行完整逐字节？③下轮套件轮矩阵再生+--check 与 census 双绿零漂移（DRIFT-CLEAN）？
- 收口三态：全过=转月度常设步；①③ 任一不过=当窗回滚 git mv（软限/发现面保护优先）如实留痕；②不过=判负留痕（负面结论也是产出）。〔2026-10-14 R1939 交：新窗首轮当轮补交·窗配额已清〕

### BD-PROP-005 变更域电池（change-scoped battery）试点（2026-10-24·窗 10-25~10-31·状态 open·试点=两轮白盒+一轮变异抽检）

- 现象：全量日清电池已到 279 套件/2339 判据、单跑 ~220s，而绝大多数轮次的改动只触一两个沙箱域（本轮仅新增一个 ledger 套件），每轮却要为未改动的 278 个套件付全额墙钟；提速令把等待外的一类可压缩成本留在了这条固定跑面上。
- 建议：给 reconcile_all 加一个 `--scope <domain,...>` 入口（缺省行为逐字节不变），只跑改动域套件 + 不可省的全局面（census/方言/export 一致性/矩阵 --check）；改动域由 git diff 路径机械派生（src/sandbox/<domain>/ + 注册表项），不靠人填；全量电池仍作为每 N 轮或收尾轮的强制跑（双轨不替代）。
- 判据（≤3 问）：①同一改动下 scope 跑墙钟 ≤ 全量跑的 50%？②对 10 个已知历史缺陷做变异回放（把旧缺陷重新注入改动域），scope 跑全部拦下（零漏检）？③缺省入口逐字节不变（不带 --scope 时证据字节与现行一致），矩阵 --check 与 census 双绿？
- 收口三态：①②③ 全过=转常设双轨；②漏检任一=判负回滚（质量门优先，负面结论也是产出）；③不过=当窗修回缺省面再判。
〔2026-10-24 R2071 交：本窗首条·窗配额已清〕

### BD-PROP-006 晋升账本的到期哨兵（2026-11-02，窗 11-01~11-07，状态 open，判据=账本债在验证窗内可见，试点窗 11-02~11-15）

- 现象：本轮给晋升写入器接上了账本闸，实测 `--plan R2136` 已能报出「recorded as reconcile-all-R2136.log by R2342 until R2360」；但账本自己的 until 日期与五种债务读数（RECORDED/STALE/EXPIRED/MISSING/UNRECORDED）在结算轮里没有任何一站去读——`orphan_promotion_ledger --check` 只有人手想起才跑，一条记录静默到期、或一条 canonical 证据字节被改，到下次有人想起之前都无人知晓。
- 建议：把 `orphan_promotion_ledger --check --round R<n>` 作为只读小节接进 `src/os/battery_followup.py` 的收尾四节之末（第五节），判读 LEDGER-DEBT/CLEAN、债务行原样打印；不改账本、不加时钟、不加写面，欠债只报不拦（拦截面已由 R2356 的写入器闸承担，这里只补可见性）。
- 判据（先立 3 问）：① 把一条 canonical 证据改一个字节，该节必须从 CLEAN 翻成 LEDGER-DEBT 并指名该轮；② 实况树上必须 CLEAN（零假债），且该节耗时 ≤2s；③ 与既有四节同样只读——跑完 `git status --short` 为空。
- 收口锚：①②③ 全过=转正（并入 battery_followup 常驻节）；①过②不过=回炉降噪（先修判读再上）；③不过=撤回（只读律高于便利）。


### BD-PROP-007 电池腿的接棒账（2026-11-11，窗 11-08~11-14，状态 open，试点窗 11-11~11-25）

- 现象：全量电池单腿实测 3500~4100s，而单窗预算 25 分钟——凡动过产品字节的窗都欠一条电池，而这条电池永远跑不完，于是形成慢性滞后一窗的接棒链：R2607 发射后在收轮时披露「仍在跑」、债行留开；R2621 把 reconcile-battery-R2621 登记为 first=yes 交给下一窗；R2622（本轮）发射 pid 59736 后同样只能交棒。欠账闸只记「欠这条电池」和预注册目标（642 套件/4828 判据），不记这条腿的起点——接棒窗无法从闸上分辨「有人正在跑、waiting」还是「没人跑、白欠」，最坏情况是连续几窗各自发射一条腿、彼此踩写同一个证据文件。
- 建议：给 debt 行的 note 增加三个只读事实字段——腿的 round 号、发射时的 pid、以及 qa/ 证据文件的绝对路径（由发射器写入，收轮窗读回校验），并在 debt_gate 的 CLAIM-FIRST 输出里原样回显；接棒窗的第一动作改为「读回该 pid 与证据文件：活着=改走等腿、死了且有证据=清账、死了且无证据=重发」。不加新闸、不加时钟、不动拦截面。
- 判据（先立 3 问）：① 发射后立刻读闸，输出必须含 pid 与证据路径且与 logs/ 下的 pid 文件逐字一致？② 手工杀掉该 pid 后读闸，必须能判出「腿死且证据未生成」（而非仍报 waiting），且判读耗时 ≤2s？③ 全链只读——跑完 `git status --short` 除 state/export 外为空？
- 收口锚：①②③ 全过=转正（并入 debt_gate 输出）；①不过=撤回（回显面不可靠则接棒律无从谈起）；②过③不过=回炉（去掉任何写面）。

### BD-PROP-008 qa 写入面加一条字节合法性读数（2026-11-14·窗 11-15~11-21·状态 open·试点窗 11-15~11-29）
- 现象：本轮实测把 BOM 前缀与 NUL 字节的工件交给已发布 `evidence_utf8_capture` 面，两个都 `LANDED`；而 `qa_writer_census --check` 对这同一批文件只按写入模式分类（tee=2404 / baselined=532），给出的结论仍是 `DRIFT-CLEAN`。也就是说：写入模式对了、字节坏了，普查面沉默。R2714/R2716 两轮都是用"人想起去查"的方式发现这个缺口，而 census 是每轮电池必跑的唯一全量读面。
- 建议：给 `qa_writer_census` 增加一个**只读**小节（复用 `evidence_utf8_capture.refusal_of`，不复制法则）：`--check` 时对 tee 类文件按 mtime 取最新至多 64 个，逐份报告 BOM 前缀 / NUL 计数 / CRLF 计数，任一非零即整体判 `BAD-BYTE` 并列出文件名与计数；该小节不写任何字节、不改基线、不新增退出码（沿用 0/2），缺省输出行逐字节不变。
- 判据（先立 ≤3 问）：① 在真实 `qa/` 树上人为放入一个 BOM 文件，该小节必须判 `BAD-BYTE` 并点名该文件与计数；移除后回到 `DRIFT-CLEAN`。② 抽样上限 ≤64 文件、单轮新增耗时 ≤5s、运行前后 `git status --short` 除既有改动外为空。③ 不带新 flag 时 census 的既有输出行与退出码逐字节不变，R2716 记录的 `files/tee/baselined/flags` 四数在同树上重测一致。
- 收口锚：①②③ 全过=转正值（并入 census 常驻小节）；①不过=判负撤回并留痕（负面结论也是产出）；②不过=缩小抽样上限再判一次；③不过=回炉（宁可不上，也不动既有读面字节）。

### BD-PROP-009 冻结 AC-* 取证夹具自循环，转 P-47 设计件＋可跑件（2026-11-14·窗 11-08~11-15·状态 open·试点 ≤2 周）

- 现象：tech 队列连续约 20 窗（R2715..R2734 实测）只在 AC-* 取证夹具上自循环——每落一条内部校验夹具（BOM 前缀／NUL 字节／尾部未截断／形状序号越界／键序差异）就推动注册表一行，按 R2168 混合树律随即欠下 675 套件／5026 判据的全量电池（实测约 107 分钟，跨 3-4 窗），电池再吃掉下一窗的下半段，于是下一窗只能再落一条夹具。同期 CEO 可开物=0，P-47 五件业务面（大厅 WebSocket／代币双式账本／UGC+msgSecCheck／19.9 支付／权益月卡）里第④件本就写明「商户号未到=设计先行」，却一直没被排上。
- 建议：试点 2 周冻结新的 AC-* 取证夹具（已在册 36 条开放债照旧消化，不新开），把等价工时转向 P-47 设计件，且每件设计必须同窗落一个本地可执行实物（对账脚本／schema 校验器／本地 docker-free 沙箱校验），以满足产品优先律「设计类 md 仅当同窗落到可运行实物才算活产出」。解冻条件=CEO 点选恢复或 P-47 五件全落。
- 判据（≤3 问）：①2 周内 P-47 设计件＋可跑实物 ≥3 件？②同窗全量电池次数比前 2 周下降 ≥50%？③status-export 的 latest_artifact 每周至少 1 次是「CEO 能打开的业务面实物」而非内部夹具？
- 备注：本提案不改任何商业化决策（定价／上线开闸仍只呈批），只是把内部工时的泳道从自指夹具切回业务设计面；判负留痕合法，2 周后按三条判据机械回访。

### BD-PROP-010 面页 json 补齐尺寸自洽小节（2026-11-15·窗 11-15~11-21·状态 open·试点窗 11-15~11-29）
- 现象：本窗实测八个面页各自的 json，只有 platform-live / lobby-ws / city-face / membership 四份内嵌 `sizes` 自洽小节，payment / ugc / ledger / apimarket 四份**没有**——所以本窗修 `payment-gate-report.html` 标题致 6711B→6737B 时，json 对此一字未说，html 与 json 的尺寸关系只有 git diff 能看出来；面页越多，这种「文档自己不知道自己是多大」的空洞越贵（R2760b 就曾因同一类漂移写下更正行）。
- 建议：把已在四份 json 里跑通的 `sizes` 小节补进剩余四份的渲染工具（payment_gate_report / ugc_gate_report / ledger_business_report / apimarket 渲染侧），写法照抄既有 fixed-point 迭代：先渲染、再把自己写出的字节数回填、再断言收敛，不引入任何新法则；`--check` 时逐份复算并与磁盘比对。
- 判据（先立 ≤3 问）：① 人为改动某面 html 一个字节后，该面 `--check` 必须判出尺寸不符并点名文件名与两侧字节数；还原后回到 PASS。② 不改任何 html 只重跑渲染，`sizes` 不变且两次渲染字节相同（幂等）。③ 八个面页中内嵌 `sizes` 的数量从实测 4/8 变为 8/8，且八个 `--check` 在该树全绿。
- 收口锚：①②③ 全过=转正（并入各面渲染工具的常驻小节）；①不过=撤回并留痕（判据不自洽则小节无意义）；②不过=改为只读复算不落盘；③不过=先做最缺的四份、下一窗继续，不硬凑。

- 试点实测（2026-11-15 R2765·首份 payment_gate_report）：判据①过——把 html 复制件人为加 1 字节后 `--check` 判 `sizes html 6737 != 6738 on disk` rc=2，真实件还原后 `PASS fails=0`；判据②**判负**——`html_same=False json_same=False`，因为每份报告内嵌 `generated_utc`，重渲染必然改字节（各面工具同构，不是本提案引入的缺陷），故按收口锚转「只读复算不落盘」：`--check` 本就不写盘、只复算并与磁盘比对，sizes 两次均为 `{html:6737, json:6415}` 与磁盘一致；判据③进行中——内嵌 `sizes` 的面页由 4/8 变为 5/8，余 ugc/ledger/apimarket 三份待办。

## BD-PROP-005 源清单缺的不是「来源可不可信」，是「这一源取全了没有」（2026-11-15 R2778 立·窗 11-14~11-21）

- 现象：本窗直采两源都"成功"，但结果不等价——《小程序备案操作指引》拿到全文本，可条文级入册；《网络数据安全管理条例》只回了第一章（第一~七条），第二章起的个人信息处理、重要数据、跨境、事件报告时限与罚则全部没取到。而现有 `docs/global-benchmarks.md` §③ 只有 A/B/C 分级（来源可靠度），**没有"取全度"这一维**：一个只回半页的 A 级源与全页 A 级源并列同格，下一窗若不看记录行，极易把前半页当全文写进设计件——本窗能守住只是因为我在同一条记录里手写了"未证面"，那是自觉，不是机制。
- 建议：§③ 增一列「取全度」= FULL / PARTIAL(章节范围)，情报墙 W 行首加同标记；设计件引用 PARTIAL 源时必须写明缺哪几章、该设计件对应的判据暂缺。零新工具零新循环，只扩台账列；补采成功时原行就地升级为 FULL 并留补采日期（保留历史，不改写）。
- 判据（先立 ≤3 问）：① 新增源行 100% 带取全度标记（自本提案转正起连续两窗核查，缺标=判负）；② 人为把某条 PARTIAL 改成 FULL 后，引用该源的设计件复查必须点名"条文覆盖不足"（证明该列**有消费者**，不是装饰）；③ PARTIAL 源补采成 FULL 时，原行只增补采日期与章节范围、不改写既有判据文字（可追溯）。

- 收口锚：①不过=撤回该列（不做只有格式没有消费者的台账）；②不过=把该列降级为记录行内注记；③不过=改为新起一行而非就地升级。

## BD-PROP-010 试点实测 b: apimarket face (2026-11-17 R2869, criteria pinned BEFORE code)

- Measured gap in this window (measured, not narrated): of the eight face jsons,
  platform-live / lobby-ws / city-face / membership / payment (R2765) / ugc (R2768) /
  ledger carry a `sizes` block and their own `--check` reads PASS; apimarket-report.json
  has no `sizes`, and its renderer src/sandbox/ledger/apimarket_report.py has no
  read-only `--check` at all (tools/face_sweep.py:67-70 already records this gap).
  So the count is 7 of 8.
- Pre-registered criteria (this block is the register; it exists BEFORE any edit):
  - AC-AMS1 sizes self-consistency: the --json-out envelope carries sizes={html,json}
    and the two numbers equal the on-disk bytes of the two artifacts; the numbers are
    reached by fixed-point iteration (render html -> measure -> fill -> serialize ->
    converge) and a non-converging run must exit non-zero naming E_APIM_SIZES_FIXPOINT.
  - AC-AMS2 red control: after adding one byte to a COPY of the html, --check must read
    FAIL and name the label, the recorded number and the on-disk byte count; restored,
    it reads PASS again.
  - AC-AMS3 a check must not author: both artifacts keep their bytes and mtimes across
    one --check run (no silent re-render).
  - AC-AMS4 additive envelope: the three existing members (attention/report/schema_version)
    keep their meaning and sizes becomes a fourth top-level member; AC-AMJ1's member-set
    assertion moves from three to four and that change is disclosed here, not silent.
  - AC-AMS5 idempotence: re-rendering without touching the html leaves sizes unchanged
    and produces byte-identical html and json (this face seeds deterministically, which
    AC-AMJ5 already proves).
- Closeout anchors (unchanged): 1/2/3 all pass = promote; 2 fails = read-only recompute
  instead of writing; 3 fails = do the missing faces first and continue next window.

- 试点实测 c（2026-11-17 R2869·第八份 apimarket 面，收口）：判据①过——单字节红控如实判 `FAIL sizes html 36146 != 36147 on disk` rc=2，还原回 PASS；判据②**过**（本面首次全过）——同种子世界两次渲染 html/json 逐字节同一（sha256 9d6dd297c01bb656 / 67b45cae9c117faa），因为 apimarket 面不带 `generated_utc`，这正是 R2765 payment 面判负的原因，差异在面不在尺寸技法；判据③**过**——带 `sizes` 的面页由实测 7/8 变 8/8，八个面的 `--check` 在该树全绿（qa/battery-apimarket-sizes-R2869.log，10 个套件 rc=0）。附带实物：`preview/apimarket-report.html` 36146B + `.json` 59515B 由 schema 1 旧样本重渲至 schema 17，样本与代码重新对齐。诚实边界：sizes 只证「文件知道自己多大」，不证报表内容正确；八个兄弟套件的信封断言由三成员改四成员是契约改动，已在提案面与套件 docstring 双向披露。**BD-PROP-010 转正。**

### BD-PROP-011 让「已到位」可以由一次本机登记产生（2026-11-22·窗 11-22~11-28·状态 open·试点窗 11-22~12-06）

- 现象：R3264 上首屏已经会说「{total} 项里有 {pending} 项 CEO 物理件未到位」，但那个数字只能靠改 `state/merchant-onboard-items.json` 的 `evidence_source` 才会动，而 `evidence()` 今天只认 `callback`/`books` 两条固定键。于是 CEO 真拿到商户号那天，页面照样写「收不了钱」，除非有人改代码——而改代码正是这一轮刚刚拒绝的「手写冒充派生」。
- 建议：给接入自查单加一条**只记「是否已具备」、绝不记录值**的本机登记命令（形如 `python tools/merchant_onboard.py --mark <id> --file <path>`：把该文件的 sha256 与名字写进 `state/` 下的证据索引，密钥值一律不落盘、不入 git、不打印），让 `evidence_source` 能由一次登记产生，首屏收钱行与 AC-SH22 自动翻档，无需人手改页面。
- 判据（先立·≤3 问，试点窗内逐条验）：①登记后 `project_items()` 该行 `proven` 翻真、首屏 `data-money-*` 随之翻档，且 `--check` 仍 PASS（其余判据一条不松）？②命令行参数或路径里出现疑似密钥形态（连续 ≥20 位字母数字）时，命令必须拒绝并把日志写成「只留长度与种类、不留值」？③登记面零写入 `.env`、零写入 git 跟踪文件（只写 `state/` 下的索引，存 sha256 而非内容）？

- [2026-11-25 R3474 自驱提案 BD-PROP-024] **现象**：根页 `/` 每次请求都重生成字节——本窗实测两次连续 `GET /` 的 ETag 不同（`"1b0cb81b71953e22"` 与 `"ad0fabd69db6767d"`，同为 207340B），所以它发布的校验器永远不可能命中，读者无法复验这份 207KB 的面；同门的 `/healthz` 与货架页都能正常 304。**建议**：给 `render()` 加一层**按输入指纹的进程内缓存**（键＝影响页面的输入文件 mtime/size 集合＋轮次号；命中即复用同一份字节与同一 ETag，未命中才重渲），不改任何读数、不改任何面的正文，只让「同样的输入产出同样的字节」这条成立。**判据**（≤3 问，试点窗 ≤2 周）：①同一输入下连续两次 `GET /` 的 ETag 相同、且带该 ETag 复验回 304；②任一输入文件变动后 ETag 必变、回 200 与新字节（禁陈旧页）；③整页渲染耗时 P50 不升（命中时应显著下降）。判负留痕合法：若缓存键不足以覆盖真实输入，会出现陈旧页，则本轮结论=「该面不适合缓存」并回退。

- [2026-11-26 R3488 自驱提案 BD-PROP-025] **现象**：本窗修的两页（`buyer-trial`、`merchant-onboard`）红的是同一件事——页面把自己渲染时读到的那枚源 sha256 印在脸上，而源文件同一天 19:22 被重生成后没有任何东西回头看它一眼，于是两页一起挂着已死的哈希；发现它的唯一手段是临时脚本 `tmp/census-R3488.py`，且全仓 **174 件 preview json 只有 3 件声明了源（4 条腿）**，其余 171 件连"我依赖谁"都没说，机械对读无从谈起。**建议**：把这次的一次性普查升格为在册只读工具 `tools/preview_source_census.py`（同时认 `sources` 列表与 `source` 单数两种形状，逐腿比对 bytes 与 sha256，输出 json + 可开页），并把"未声明源"作为一等分档（`undeclared` 桶）而不是沉默通过；再把它接进收口门——任何一腿 stale>0 即具名拒绝，让级联缺口不可能再走到 commit。**判据**（≤3 问，试点窗 ≤2 周）：①任何声明源的 payload 必须与盘上 bytes 与 sha256 全等，任一腿伪造即按名红 rc=2（本窗实测 stale 1→0，两页修前修后哈希可作负控）；②工具只读——一次 `--check` 前后全仓文件 bytes 与 mtime 不变，且未声明源的 payload 必须出现在 `undeclared` 计数里（禁以"没声明=没事"糊过去）；③接线后收口门对 stale>0 具名拒绝、对 stale=0 放行，且拒绝信息带面名与腿名（禁只报数字）。判负留痕合法：若 171 件未声明页里多数确实无源可声明，则本轮结论=「声明面只适用于派生页」并给出分档统计，而不是强推全量改写。

- [2026-11-27 R3548 自驱提案 BD-PROP-026] **现象**：本窗闭合第 22 家缺口时，src/os/test_preview_writer_census.py 又长了约 120 行——26 个臂类里四个臂（闭包位置量／共享定义／行为面／两路各量加两条负控）形状近乎逐字相同，只有生产者路径、被调函数名、落盘调用文本与「最后一笔」标记不同；套件已 2977 行 / 91 测试，每接一家都要复制一遍，臂与臂之间已经开始出现措辞漂移（本窗首稿就因 rgv[0] 处理写错而假红一次）。**建议**：把四臂抽成一个参数化夹具（参数＝模块路径、被调函数名、落盘调用文本、收敛标记行；夹具内部完成分类、位置量、假件注入与两条负控），在册要求改为「每家只声明常量」，并给夹具本身加一条负控（拿一家 gap 生产者喂进去必须判红），避免夹具退化成永远 PASS 的空壳。**判据**（≤3 问，试点窗 ≤2 周）：①重构后 91 项全部仍绿，且断言条数不减少（逐类计数前后相等，禁以删断言换绿）；②新接一家的测试 diff ≤30 行且能同时抓到「删调用」与「挪进循环」两条负控；③夹具负控成立——喂 kind=gap 的生产者必判红，喂已闭合生产者必判绿。判负留痕合法：若各家的落盘形状差异大到无法共用参数（例如多点落页），则本轮结论=「夹具只覆盖单落页族，多点族保留手写臂」并给出两族名单。
- [2026-11-28 R3613 自驱提案 BD-PROP-027] **现象**：本窗收口花了 8 次往返才全绿——每跑一个面就把前一个面判红（链面首跑用旧 export 渲面故 `--check` 读 `E_STALE`；`deliverable_index --write` 会重写 `preview/index.html`，故 `face_sweep` 必须在它之后；`face_sweep` 又会重派生 export，于是索引再落一次），而正确顺序只存在于历轮的散文记录里，没有一处机器可读的依赖声明。**建议**：给每个面加一行机器可读的依赖声明（我读谁的产物、我写谁的输入），并由一个 `closeout_sequencer` 现算拓扑序后顺序执行；面与面的顺序之争就不会再靠人背记叙文。**判据（先立 ≤3 问）**：①序器对现有八个面算出的序与本次人工跑绿序逐位一致；②把任一面故意移到错的位次，序器必须具名拒绝（`E_SEQ_ORDER`）而不是跑出假绿；③序器自身零写盘（只打印计划），执行仍由既有面逐个落盘。

- [2026-11-29 R3688 自驱提案 BD-PROP-028] **现象**：CEO 电池页只印套件覆盖率（本窗落板 643/849 = 75.7%），而判据面的缺口从未印出——同一页上「覆盖 75.7%」与「6016 判据」两个数字分母不同，读者无法判断还差多少严格度；本窗实测 `uncovered_suites=206`，对应的 `uncovered_criteria=1552`（7568-6016）在页面上无处可读，于是「三面成本墙」听起来只是件数，不像证据面。**建议**：`build_payload()` 增 `uncovered_criteria` 与 `cover_criteria_pct` 两键（纯派生自 registry 减 totals，零新表零手写数），`render_html()` 在总览行同格印出「套件覆盖 / 判据覆盖」两个数，出厂 `--check` 增一臂要求两个覆盖各自与自己分母自洽且与 `expected_from_registry()` 重算相等。**判据**（≤3 问·试点窗 ≤2 周）：①两覆盖的四项分子分母在 check 内全部重算，源码内零硬编码数字（沿用 AC-BSRB1 的字面守卫）；②把任一族 `selected_criteria` 改 1 字节，两覆盖必须各自变红并具名，而不是只红一条；③页面 KPI 行同时可读两个覆盖，既有 8 臂一条不减。判负留痕合法：若套件覆盖被证明才是 CEO 唯一关心的口径，则本提案结论=「判据覆盖只作副行」，如实记。

- [2026-11-30 R3717 自驱提案 BD-PROP-029] **现象**：本窗给 CEO 电池页加上了「距复测 N 天」，重测顺序第一次有了排序键——但这个键排的是**轮龄**，而决定一条读数还算不算数的是**它读的文件有没有变**。本仓有硬证据：R3705~R3711 共重跑 22 族、全部逐字段相等、零差异，其中别名属性导入链一族单腿就花 1461.6s；花掉的时间换来的是「什么都没变」这个结论，而排序键却把最贵的族排在最前面（因为它最旧）。**建议**：给每族加一个**自上次 live 轮次以来的变更数**（口径＝该族各套件实际读取的路径集合在 git 上于该轮次之后的变更数；纯派生、零手写表），重测顺序改为按变更数降序、轮龄只作次级键；页面上把该数与「距复测」并排放，仍由出厂 `check_payload` 回读，使「谁变了」先于「谁旧了」可指认。**判据**（先立·≤3 问·试点窗 ≤2 周）：①每族的变更数在 check 内由 git 与路径集合重算，源码零硬编码数字，改一行被读文件则该族变更数 ≥1 且它成为下一窗首选，未改动的族保持不变（负控）；②页面上「变更数」与「距复测」两列同时可读，且删一条 live 记录只影响轮龄列、不影响变更列的派生（两列互不冒充）；③判负线先写死——若变更数前 5 与轮龄前 5 完全重合，则本轮结论＝「轮龄已是足够好的代理」，如实记判负并保留原排序，不再投入。判负留痕合法。
