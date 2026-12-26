# 方案设计阶段公共流程

本文件是 `design-assisted`（AI 辅助开发）和 `design-wish`（AI 许愿）共用的完整流程。两个技能各自的 `SKILL.md` 只写差异；这里没写的规则两种模式都照办。

加载方式：主代理用绝对路径 Read `<插件根>/skills/design-assisted/SKILL.md` 或 `<插件根>/skills/design-wish/SKILL.md`，插件根由 `resolve_plugin_root.py` 解析（也可从 SKILL.md 路径上推两级）。两个技能开头都要求先 Read 本文件（`<插件根>/references/design-common.md`），再按各自 `SKILL.md` 的差异执行。所有这些文件都靠 Read 加载，正文里不依赖技能变量。先读一次 [harness 说明](../docs/harness/index.md)：正文用的是 Claude Code 的工具名和路径，在别的 harness 里按对照表换。

这套流程只在通过 embedded-mode 或 design-* 进入方案阶段时生效。普通聊天不建文件。回复语言跟随用户（中文用户全程中文、说人话、术语给大白话对照），不在文档里堆裸序号。

## 启动

除创建/维护下面两个文件外，启动阶段只读：

- `.agents/.gitignore`：不存在就创建；已有就补齐缺的行。内容固定为 `/contracts/`、`/evidence/`、`/local/`、`/plans/*/drafts/`、`/plans/*/research/`、`/plans/*/preview/`、`/plans/*/changes.md`。旧项目里残留的 `/plans/*/review.md` 行可以留着，不要求删除。前导 `/` 只匹配 `.agents/` 根，避免误忽略 verify 技能下的同名子目录。
- `.agents/local/sessions/<session_id>.json`：本会话的会话标记，JSON 字段固定为 `session_id`、`project_root`（项目根绝对路径）、`slug`（当前方案 slug，定了才填）、`updated_at`；子会话若共享父会话标记可在父标记里加 `child_sessions` 数组。`session_id` 取环境变量 `CLAUDE_CODE_SESSION_ID`，Antigravity 里取 `ANTIGRAVITY_ROOT_CONVERSATION_ID`；拿不到就写 `unknown` 并在汇报里说明。压缩提醒 hook 和守卫按这些键名读取，不要改名。不会覆盖别的会话的标记。压缩后用这个文件找回当前方案。

然后：

- 当前如果是 plan 权限模式（只读规划），先请用户切到允许写文件的模式（如 acceptEdits），否则写文件会被拦，落盘规则执行不了。用户没切之前不要假装已经落盘。
- 读项目 `AGENTS.md`、`CLAUDE.md`、既有规范文档、相关记忆。项目规范优先，插件默认只兜底。
- 扫 `.agents/plans/`（已有方案及其 state.json）、项目里的 `verify-<target>` 技能和它的 `features/` 卡片。引用旧决策时一句话复述内容、日期、原因，不要求用户先读文件。
- 项目有 `verify-<target>` 就沿用；没有就在 plan.md 的验证计划里写明"需新增 verify-<target>（执行阶段由 create-verification-skill 创建）"，方案阶段不创建、不修改 verify 技能。
- 一份 plan.md 的验证计划只对应一个明确的验证目标（一份 `verify-<target>`）。"多板"指不同种类板/目标（不同 MCU 型号、不同板型、不同链路，或固件与上位机这类不同目标），每种拆一份 verify-<target>；同型号多块实体板共用一份。一个计划不得混用 `hardware` 和 `software` 两种 target_kind，混合任务拆成多个计划。
- target_kind 写进 plan.md：`hardware` = 会碰真实板子/探针/串口/执行器；`software` = 纯上位机、纯 PC 侧工具、无硬件 headless 自测。

## 首轮

按顺序把下面几件事放进首轮回复：

- **模式确认**：说明当前是辅助模式还是许愿模式，以及为什么（用户在 embedded-mode 没点名时，按任务类型推断：固件/协议/架构/标定 → 辅助；上位机/工具软件 → 许愿）。用户一句话就能改判。
- **大/小任务判断**：满足任一条算大任务——需要用户先做架构或需求取舍；涉及多个模块/层/核/仓库，或引入新协议、新数据链路、新对外接口；需要改既有架构约束、项目规范、资源分配表或旧决策；预计跨会话或超过一天、需分阶段交付；多条路线且选择会实质改变交付物。碰板、烧录、电机驱动、硬件风险都不算。判断不了就把"分阶段讨论还是直接给草案（我推荐 X，因为……）"并进首轮编号问题。两种模式用户都可改判；中途发现比预想大，停下说明并提议升级。
- **复述需求理解**：用自己的话复述目标和约束。
- **编号问题清单**：每题给背景一句、选项、推荐项和理由，直接在对话正文输出，不要求用户读文件；默认不调用 `AskUserQuestion` 弹窗，只有用户明确要求用弹窗时才用。答案里用户没明确的，按现方案上下文推断并写进"假设与默认决定"，注明依据。

两种模式的差异：

- 辅助模式：大任务按需求组逐组确认；每个议题由用户拍板。
- 许愿模式：首轮给完整需求草案 + 拍板清单，一次确认。追问只在这几类情况触发，且先查后问（先看项目规范、旧决策、SDK、已有代码和调研，查不到才问）：
  - 需求不清/有歧义，或存在会实质改变交付物的多解权衡（含范围边界、是否分期）。
  - 缺失只能由人提供的事实（板数/型号/接线/协议版本/供电/同事分支状态等），或设计期环境异常需人处理（缺文档/SDK/无板可查）。
  - 不可逆、安全、高成本或外部约束（OTP、整片擦除、读保护、推送、打标签、共享分支影响同事），以及与项目既有规范或已确认旧决策冲突、要推翻旧决策。
  - 用户直接感知、事后改起来贵的偏好（界面形态、对外协议、文件格式、命名），且项目规范和调研都没有定论。"用户看得见、改起来贵、规范和调研都定不了"才问；能从文档/SDK/调研查到的写进"假设与默认决定"并注明依据。
  - 方案确认关口。
  - 数值没出处不自己定，标 T 或问用户。用户中途提新想法属于响应规则：接住并评估影响，给选项和推荐，不默默吞下也不直接拒绝。

**用户答完本轮问题后立即落盘**（不等草案成形）：建 `plan.md`（先写目标、已确认决定、未决问题）和 `state.json`（`status: drafting`）。用户每拍板或否决一项，当轮写入 plan.md 的"已确认决定"或"已否决的选项及理由"。

## 摸底与决定点清单

- 先查后问：项目规范、旧决策、SDK 源码、手册、已有代码能回答的，不拿来问用户。只有偏好取舍、不可逆操作、真实死路、意图不清才问人。
- 把方案要定的事整理成“决定点清单”，每个决定点标类型：`人拍板`（取舍、偏好、没出处的数值）、`查得到`（去查出处）、`实验判定`（做一次性原型）、`比方案`（多个可行形状）、`T`（只能实测）。清单口头给用户看，并写进 plan.md。
- 推进节奏：决定驱动，不按文档章节推进；先证据后选项；一次闭环一个决定点，不甩大问卷，也不闷头写完一整份方案才拿出来。

## 调研

- 先在 `research/` 写自己的假设，再派浅调研子代理（网上 + 本地项目 / SDK / 文档 / 资料），每份产出 `research/<topic>.md`。调研范围包含本地项目、SDK 和资料，不只是网上。
- 调研强度按任务规模和用户要求分级：
  - 小任务：默认 1 个浅调研子代理，可只查本地资料 + 少量网上资料。
  - 中等及以上任务：默认 2 个并行子代理（一个查网上、一个查本地项目/SDK/资料）。
  - 更重或 AI 想升级到多于 2 个子代理：先向用户报告数量、范围、成本，经用户确认再派。
  - 用户明确要求简单调研：用 1 个浅调研子代理。
  - 用户明确要求详细/深度调研：直接允许派 3 个及以上子代理（可顺带告知数量/范围），不再等确认。
- 调研子代理的模型和 effort 按 `~/.claude/rules/embstack.md` 的规则选，并在派出时向用户回报；规则里没有就用默认（探索类用 sonnet high）。
- 技术选项和默认值必须在调研之后给出并注明依据。调研子代理返回后，先把结果写进 `research/<topic>.md` 再进入下一步。

## 草案

- 辅助模式大任务逐议题推进：摸底 → 该议题的实证/比较 → 草案（写进 `drafts/<topic>.md`）→ 用户拍板 → 下一议题。小任务直接出草案。
- 许愿模式由 AI 定技术栈和架构，必要时内部按议题拆分。有界面先出静态 HTML 预览放在 `preview/`，先自己检查；查看方式写明给文件路径或浏览器打开，没有浏览器工具时如实说明。
- 草案要覆盖 plan.md 的全部栏目（见"文件布局"），安全包络用 ` ```embstack-safety ` 围栏放规范化 JSON，数值限值、高危动作白名单（按 action_id）、禁做项、授权范围、`safe_stop` 动作、`target.block_device`、`target.uid_quality`（`unique | weak | none`）、`target.link_kind`（可选：`debug_probe | adapter | endpoint | none`，描述链路类型，实际标识值不写进 safety）写在这里。无出处的数值用 T 结构 `{"value": null, "status": "T", "source": "...", "blocks": ["action_id", ...]}`，action 也可用 `depends_on: ["T_id", ...]` 声明依赖。
- `target.uid_quality`（hardware 目标必填）：`unique` = UID 唯一标识这块板；`weak` = 读得到但不能唯一标识，按降级处理；`none` = 该目标不提供 UID（或经可用链路读不到），跳过 UID 读取与绑定，身份依据为链路标识 + 台架状态。`unique/weak` 时 `read_uid` 的读取渠道不限调试口（SWD、bootloader 查询、应用层协议、OTA 读等已登记只读动作均可），由 verify 技能按板子实际能力写。
- 安全限值、高危白名单、`safe_stop`、`target.uid_quality`（hardware 目标必填）、预授权不可逆动作的参数值不允许留 T，必须在批准前由用户确认。只允许"后续实测阈值"类 T 保留，并列出依赖它们的禁用动作。
- **需要用户确认的草稿先给用户看**：要用户拍板或确认的草稿（安全包络要点、动作清单等）先完整写到项目根下 `.agents/local/drafts/<主题>.md`，在对话里给出绝对路径、改动摘要和需要重点看的部分，再问确认；内容只有几行时可以直接贴进对话并同时写入草稿文件。内部工作草稿仍放 `.agents/plans/<slug>/drafts/`；不放"未展示的草稿"让用户确认。草稿确认后保留在 `.agents/local/drafts/`，不立即删除。

## 实证与比较

- **事实出处**：关键硬件事实标可信度等级——手册页码/SDK 文件行（指到行）、走查、跑过脚本、实机复现；停在哪一级写哪一级，未证标 T。
- **一次性原型**：能廉价实验判定的决定点，在 `.agents/local/<slug>/prototype/<topic>/`（不提交、按方案隔离）搭最小实验，只回答一个决定。边界：主机侧编译/仿真/headless/脚本；不碰板、不改生产源码与构建配置；不写测试框架、不做抽象；观察本身就是测试。回复写清试了什么、观察到什么、推荐哪个、路径，并声明原型是一次性的。
- 原型条件触发、不强制数量：能廉价实验判定且有多个候选的默认做；权威资料能定论的不做；纯偏好不做；没有决定就不做原型。不适合原型的典型情况：要动板子/烧录/改板子状态、成本明显超过收益。
- **方案比较**：有实质分歧的架构/接口/模块边界，用 `architect` 的双形状法或列 2-3 个候选，在 plan.md“方案比较与自检”里留一行式对照（候选/优点/代价/为何选它）；小任务只写选定方案加一句理由。`arena` 仍只在用户同意时用。

## 自检

- 汇报前主代理对照清单过一遍，不派子代理；结果写进 plan.md 的“方案比较与自检”小节，只写有缺口或有分歧的项，无缺口一行结论。
- 清单：
  - 需求覆盖：每条需求都能落到任务和验收标准；
  - 决定点闭合：每个决定点有去向（已拍板/已查实/已实验/T/未决）；
  - 事实出处：硬门禁有出处，未核实的标 T；
  - 约束一致：不和项目规范、旧决策、资源、安全包络冲突；
  - 接口完整：状态机/数据流/帧边界/错误路径；
  - 验收可测：每条硬门禁可测有出处，能对应到验证计划/卡片；
  - 安全包络完整：限值、高危白名单、禁做项、safe_stop、uid_quality、预授权不可逆动作无遗漏；
  - 不过度设计：没有超出需求的抽象或防御。
- 发现问题就改，改完再过；无法闭合的写进未决问题或标 T，在汇报里说明。

## 落盘

- 持续落盘，不是到这一步才开始。
- 必须落盘的时机：首轮问题得到用户答复后立即建 plan.md 与 state.json；用户每拍板或否决一项，当轮写入；调研子代理返回、一个议题定稿后，先写文件再进入下一步；向用户做方案汇报之前，文件必须已是最新。
- 每次落盘都更新 `state.json`（`status` 在草稿期是 `drafting`，等用户拍板时是 `awaiting-user`，`next_step` 写清下一步）和会话标记里的 slug。
- 小任务的 `preview/`、`changes.md` 按需创建，不为文件齐全增加负担。plan.md 的固定栏目照样要有（没有内容就写"无"）。

## 口头汇报

- 第一次完整汇报前先 Read `<插件根>/skills/in-your-own-words/SKILL.md` 并执行，复述用户目标和需求，再口头汇报。汇报直接在对话里输出，不要求用户读文件。
- 口头汇报是完整方案的精简版，必须保证完整性、不能碎片化。checklist：
  - 方案要点
  - 关键取舍
  - 风险与未覆盖项
  - 需要用户准备的硬件与人工操作
  - 验收要点
  - 做了哪些实验/比较与证据（精简版未提及则补上）
  - 完整方案文件路径
  - 待拍板问题
  - 需要用户确认的草稿已按上面写到 `.agents/local/drafts/` 并给出绝对路径（没有则说明）
- 末尾按四段式闸门卡请求授权：目标与门禁、需用户准备的硬件条件、一次性预授权范围与数值限值（hardware 目标并写明"读不到 UID 时会自动降级继续"；方案阶段已确定要做的 OTP、熔丝、读保护等不可逆动作列进这里，写清烧哪一项、值是什么、为什么）、未覆盖项与分支。用户明确拒绝在方案期预授权的不可逆动作，只在安全包络里登记，不列入预授权范围，汇报里说明执行到它时会单独问。

## 批准

用户明确说同意/开始实施后，按顺序办：

- 跑 `python <插件根>/scripts/check_contract.py <plan.md>` 校验 plan.md 的"未决问题"为空、安全包络必填项齐全；不满足就不进入批准，把缺什么告诉用户。用户拒绝预授权、只登记该不可逆动作的方案可以正常批准，check_contract 不因此拒绝。
- 分支检查：看当前分支。dirty 检查用 `git status --porcelain --untracked-files=all`，只排除：本方案的 `plan.md`/`state.json`、其他处于 `drafting`/`awaiting-user`/`abandoned` 的方案的 `plan.md`/`state.json`、`.agents/.gitignore`、`.agents/local/`；不排除整个 plan 目录。本方案在用户追加路径里写过的文件（清单记在 `.agents/local/<slug>.json`）单独列出，由用户选随方案一起提交或保持未提交，不算 dirty。其他路径有修改或未跟踪文件就停下，列出路径，请用户 commit 或 stash，绝不自动 stash。有 dev 分支时任务分支从 dev 切出，无 dev 时从当前默认分支切出。非 git 仓库降级需用户同意。项目 `.gitignore` 若整体忽略 `.agents/`，提示用户放行 plan/verify 路径。
- 同 target 已有旧计划仍处于 `acceptance-pending` 时，批准前口头提示用户；`hardware` target 说明"旧计划待验收，新计划将归档旧合同"，用户确认后再继续。
- 写 `state.json`：`status: approved`、`approval_words`（用户授权原话摘要，脱敏，不含本机路径）、`approved_at`、`plan_sha256`（UTF-8 无 BOM、换行归一 LF 后的 SHA-256）。
- 写执行授权合同：`hardware` target 调 `python <插件根>/scripts/run_tool.py --create --slug <slug> --target <target> --target-kind hardware --approval-words "<用户授权原话摘要>"`（在仓库根运行；`--target`/`--target-kind` 可省，省略时从 `state.json` 读取，`--approval-words` 可省时也从 `state.json.approval_words` 读取；需要 `.agents/plans/<slug>/plan.md` 计算 safety 哈希）生成 `.agents/contracts/active/<slug>.json`（含 target 与 target_kind、授权范围、safety 规范化哈希、plan 引用），同 target 旧合同归档/撤销；`software` target 不写合同（脚本只打印说明并返回 0），`auth_ref` 留空。合同只能由 `run_tool.py` 写，AI 不直接 Edit。
- 按项目 Git 规范提交 `plan.md`、`state.json`、`.agents/.gitignore`（不加 AI 署名/Co-Authored-By；不推送、不提交到 main）。写合同前用 `git check-ignore` 确认 `.agents/contracts/active/` 被忽略。
- 直接交接 embedded-mode：在同一会话里显式传 slug，Read `<插件根>/skills/embedded-mode/SKILL.md` 并按它的启动检查继续执行。设计技能到此结束，不自己进入实施。
- 未批准就按用户反馈改；重大改动重走自检。

## 文件布局 `.agents/plans/<slug>/`

提交的文件：

- `plan.md`（除 re-plan 重新自检/批准外冻结）：目标与范围（含非目标）；前提、分支与合入；已确认决定（只记用户明确确认的选项核心，不把选项里的示例细节当成用户决定）；方案（架构/模块边界/接口协议/数据流；状态机/数据流/协议帧必须有流程图或字符图）；安全包络与高危动作（`embstack-safety` 围栏 + 依据与待确认项）；任务拆分（可验证单元）；验收标准（每条标 `[硬门禁]` 或 `[观测]` 并写出处；无出处只能标 `[观测]` 或 T，并在汇报时请用户确认）；验证计划（对齐 features 卡片 ID，缺的写"需新增卡片"；写清保护证据来源与 protection_check）；假设与默认决定（带依据）；风险与待实测项 T；需要用户准备/参与的硬件与人工操作（列最后）；实现与方案不符时的处理；方案比较与自检（有实质分歧的架构决定一行式对照；自检发现的问题与怎么补的，无缺口一行结论）；未决问题（批准时必须为空）；已否决的选项及理由。
- `state.json`：slug、target、target_kind、mode、size、status、current_topic、next_step、approved_at、approval_words、plan_sha256、auth_ref（相对路径，不含本机绝对路径；`software` 为空）、updated_at。只在门禁点提交（approved、开始执行、待验收、验收完成/放弃、验收返工、re-plan 回 `drafting`/`awaiting-user`）。执行期进度写 `.agents/local/<slug>.json`，不提交。
- `acceptance.md`：验收阶段产出，提交。

本地不提交（按需创建，忽略规则在 `.agents/.gitignore`）：`drafts/`、`research/`、`preview/`、`changes.md`。

## 状态机

`drafting` → `awaiting-user` → `approved` → `executing` → `acceptance-pending` → `accepted` / `abandoned`。

设计阶段只负责到 `approved`。其余转换由 embedded-mode 执行：开始执行写 `executing`，全部完成写 `acceptance-pending`，用户最终确认后写 `accepted`/`abandoned`。验收返工 `acceptance-pending → executing`；`approved`/`executing` 中途放弃 → `abandoned`；re-plan 影响安全包络/验收标准/架构/接口时回到 `drafting` 或 `awaiting-user`（旧合同 revoked 并归档，重新自检/批准后生成新合同）。`drafting`/`awaiting-user` 可继续做设计或由用户说"不做了"改 `abandoned`。

`plan.md` 与 safety 哈希统一按 UTF-8 无 BOM、换行归一为 LF 后计算 SHA-256；JSON 用规范化 JSON（`sort_keys=True, separators=(',', ':'), ensure_ascii=False`）。

## 方案阶段可写文件白名单

这是方案阶段唯一的可写清单（来自全局规则 `~/.claude/rules/embstack.md`，用户可能增删）。只给写权限不够，还要遵守上面的"必须落盘的时机"。

- 不用问就能新建和修改：
  - `.agents/plans/<slug>/` 下的 `plan.md`、`state.json`、`drafts/`、`research/`、`preview/`、`changes.md`；
  - 辅助文件：`.agents/.gitignore`，以及 `.agents/local/` 下的 `sessions/<session_id>.json`、`<slug>.json`、`<slug>/prototype/`（设计期一次性原型，按方案隔离）、`build/`（设计期临时构建，写明用途）；
  - `.agents/local/drafts/`：给用户确认的草稿。这是跨技能、跨阶段的固定辅助目录（setup、create/maintain-verification-skill、embedded-mode、design-* 都可写），不受方案阶段生效范围限制，不可删除；
  - 同目录的合同摘要和动作锁只归 `run_tool.py` 写；
  - 用户在 setup 里追加的路径（默认为空，规则文件全局生效；追加路径里原本就有、不是本方案创建的文件，先问用户再改）。
- 方案阶段一律不写（优先于上面的清单，用户追加路径与 `.agents/local/drafts/` 固定辅助目录除外）：源码、构建和工程配置、`verify-<target>`、授权合同、已有的项目文档（README、AGENTS.md、CLAUDE.md、协议文档、资源分配表等）、全局配置。需要改这些时写进 plan.md 当任务，批准后再做。方案阶段不提交、不建分支。
- 已有的全局规则或设置文件与这份清单冲突时，不改它们，提示用户。

## 表达与交互

- 回复跟用户语言走；术语第一次出现给中文大白话。
- 决策、问题、建议都直接在对话里说，不要求用户读 `.md` 来回答问题。
- 答案里引用文件时给绝对路径；给用户的 slash 命令写 `/embstack:<名>`。
- 用户没明确说"同意/开始实施"之前不写源码、不改项目文件、不提交、不建分支。
