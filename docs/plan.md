# emb_stack 完整方案

- 状态：v27：台架安全状态放宽为执行器/输出已关闭（功率级可上电，适配 24 V 共电台架），读 UID、身份绑定、链路变更和 uid_quality=none 迁移都按这个条件（版本 0.5.2）。v26：cli-dispatch 与技能正文不再设默认模型，角色模型只以全局规则文件的角色行为准（见 12.5；版本 0.5.1）。v25，在 v24 上把启动检查与环境检查合成一个脚本，并增加守卫自测（见 12.9；版本 0.5.0）。v24，在 v23 上增加 Codex 适配层（见 12.8；版本 0.4.1；CLI 已实测，App 待用户实测）。v23，在 v22 上把 cli-dispatch 精简后随插件分发（见 12.5；版本 0.3.1）。v22，在 v21 上增加多 harness 结构并适配 Antigravity（见第 12 节；CLI 已实测，App 待用户实测）。v21：方案阶段去掉独立评审子代理，改为“问清楚、查实证、做原型、比方案、主代理自检”；提问默认纯文本编号问题；版本号规则 `0.x.y`。收敛后实施
- 更新日期：2026-12-28
- 说明：本文件是方案讨论稿，供上下文压缩后恢复细节；用户拍板的决定已并入正文。

## 0. 目标与范围

- 为 Claude Code 桌面端做一个类似 pstack 的通用嵌入式工作流插件，给用户和同事使用；Windows + Linux，都走 cc switch 中转站。第一阶段做 Claude Code 版本；第二阶段适配 Antigravity App（v22，见第 12 节）；第三阶段适配 Codex（v24，见 12.8）。
- 仓库：`C:\WorkSpace\embedded_plugin\emb_stack`。
  - 分支：`upstream` 只存 pstack v0.15.51 原始基线并冻结；从 `upstream` 切 `dev` 做日常开发和提交；`main` 只在发版时从 `dev` 合并。所有删除、改名、改造只在 `dev` 上做。
  - 只用 merge 不用 rebase；提交不加任何 AI 署名或 Co-Authored-By。
- 覆盖范围：裸机 MCU、嵌入式 RTOS、嵌入式 Linux，以及上位机（偶尔 Android）软件；固件以 C 为主，上位机语言由 AI 选。
- 程序与数据分离：插件本身只放通用流程与规范，芯片/工具链/探针/仪器/寄存器/地址等具体信息全部放在项目 `verify-<target>` 的 `verify.json` 与 `features/` 卡片里。
- 支持板子连接状态下正常开发：`verify-<target>` 在批准前只读检查；烧录、调试、板测等动作按授权合同在连接状态下执行，编译与静态工作不碰板。
- **target 与 target_kind**：一份 `plan.md` 的验证计划对应一个明确的验证目标（即一份 `verify-<target>` 技能）。这里说的“多板”指**不同种类**的板/目标（不同 MCU 型号、不同板型、不同烧录/调试链路，或上位机与固件这类不同目标），每种拆一份 `verify-<target>`；**同一型号的多块实体板**（例如工位上有两块一样的 HPM6E8Y 板）共用同一个 `verify-<target>` 技能，不拆。需要多板联合的方案拆成多个计划。`state.json` 与 `verify.json` 都带 `target_kind: hardware | software`：
  - `hardware`：任何会碰真实板子/探针/串口/执行器的目标（固件烧录、在线调试、板测、硬件在环）。适用全部合同、标准动作、target 动作锁与授权规则。
  - `software`（含纯上位机、纯 PC 侧工具、无硬件 headless 自测）：不需要授权合同、不占同 target 唯一 active 名额、不要求 `read_uid`/`safe_stop`、不建动作锁；`verify-<target>` 的 `actions` 只描述本机命令，`run_tool` 仍做动作登记、sha256 与安全包络校验（`safety` 可为空对象）。AI 闭环执行与验收流程照常。
  - `target_kind` 以 `plan.md` 为准，设计阶段在 `plan.md` 写明；`create-verification-skill` 生成 `verify.json` 时写入并校验一致，不一致则停下走 re-plan。一个计划不得混用两种 kind；混合任务拆成两个计划（如固件 + 上位机各一个）。
- 工作流分三阶段：需求明确与方案设计 → AI 闭环执行 → 人类验收。
- 两种模式并列入口：AI 辅助开发（人机共建方案与架构）、AI 许愿（方案与架构全部交给 AI，必要时追问）。
- 正常入口：用户 `/embstack:embedded-mode` + 点名模式 + 提需求；embedded-mode 发现项目里没有已批准方案时，自动读取并执行对应设计 skill；设计完成、用户口头授权后，设计 skill 把控制交给 embedded-mode 在同一会话继续执行，主代理作为全局统筹指挥子代理实施和测试（与 pstack 原安排一致）。也支持直接 `/embstack:design-assisted` / `/embstack:design-wish` 进入方案阶段。
- 通用性（v18）：工作流不假定每个硬件目标都有调试探针（J-Link 等）或可读 UID。板子可能只通过 OTA 升级、经 CAN FD/串口/网络读日志做测试。身份机制按目标声明的能力走：链路标识泛指调试探针 SN、USB/adb 序列号、适配器序列号或 VID:PID、串口名、网络主机地址等；没有稳定标识时由用户确认“只接了一个”。板子身份 UID 声明为 `unique | weak | none`，`none` 表示该目标不提供 UID（或经可用链路读不到），跳过 UID 读取与绑定，以链路标识 + 台架状态作身份依据。规则见 4.1、4.3。
- 用户偏好：设计从简、不过度防御；只有可能让电机/执行器动作、伤人、损坏硬件的地方才做硬保护。
- 回复语言跟随用户：中文用户全程中文、说人话、术语用大白话对照；英文技能正文不得把输出带成英文。

## 1. 仓库结构

- 根：`.claude-plugin/marketplace.json`、`README.md`（MIT + 注明源自 pstack）、`LICENSE`。
- `plugins/embstack/`：
  - `.claude-plugin/plugin.json`
  - `skills/`（59 个：改造保留 57 个 + 新增 `design-assisted`、`design-wish`）
  - `skills/setup-embstack/references/collaboration-spec.md`
  - 实施子代理两份定义，正文一致、头部不同（v22）：`agents/embedded-agent.md` 给 Antigravity，`harness/claude-code/agents/embedded-agent.md` 给 Claude Code；Codex 的角色文件由 setup 从后者生成，不另存一份（v24）。v21 删除 `agents/design-reviewer.md`。
  - `hooks/hooks.json`、`hooks/guard.sh`、`hooks/guard_debug_tools.py`、`hooks/compact_reminder.py`（压缩后提醒重读）
  - `scripts/`：`run_tool.py`、`log.py`、`check_diff_guard.py`、`check_contract.py`、`setup_rules.py`（setup 的差异、备份、写入、JSON 合并）、`preflight.py`（环境检查与启动检查，见 12.9）、`resolve_plugin_root.py`
  - `references/design-common.md`
  - `docs/harness/claude-code.md`、`docs/schemas/`

## 2. 技能改造

### 2.1 删除
`no-comments`、`make-bot-ui`、`ketchup-video`、v21 删除的 `agents/design-reviewer.md`；根目录旧 `plugin.json`、旧 `docs/guide/`、旧版 `docs/harness/claude-code.md`、`agents/comment-sicko.md`、`agents/poteto-agent.md`、被删技能目录、`poteto-mode/scripts/` 下 PR/worktree 相关脚本、`poteto-mode/references/bugbot-triage.md`、旧 `README.md`、`.in_use`。

### 2.2 改名与实质改写
- `poteto-mode` → `embedded-mode`：启动先枚举 `.agents/plans/*/state.json` 按状态路由：`approved`/`executing` 且 plan 哈希匹配 → 执行；`approved`/`executing` 但哈希不匹配 → 停下请用户重新批准或回滚；`acceptance-pending` → 进入验收流程（先校验 `plan_sha256`，不匹配则停下请用户处理；匹配则呈现已写好的 `acceptance.md`，再列出 slug/目标/批准时间让用户选通过/返工/放弃）；`drafting`/`awaiting-user` → 续做设计；`accepted`/`abandoned` → 忽略。没有可用方案 → 按用户点名模式读取对应设计 skill，没点名则按任务类型推断（固件/协议/架构/标定 → 辅助；上位机/工具软件 → 许愿）并在首轮一句话说明理由，用户可改判。扫描项目 `verify-*`；缺少对应 `verify-<target>` 时在执行阶段首个需登记动作前（`software` target 为首个 `run_tool` 动作前）调用 `create-verification-skill`；Git 规范项目优先、插件默认兜底；删除 pstack 的 PR/去睡觉等越门禁入口。见 3.2、3.6、4.7。
- `poteto-help` → `embedded-help`。
- `setup-embstack` → `setup-embstack`：写 `~/.claude/rules/embstack.md`（见第 6 节），支持 `--remove`（用户显式 slash 调用，可用 `$ARGUMENTS`；也可交互式询问“是否移除”）。凡是要用户确认的草稿（规则全文、diff、可写清单），先完整写到 `.agents/local/drafts/setup/` 并给出绝对路径和摘要，再问确认（见 2.5）。
- `automate-me`：生成并列个人入口 `<handle>-mode`（见第 7 节）。
- `create-verification-skill`：两阶段（阶段一确认 features 卡片与安全包络；阶段二生成脚本与 headless 自测）；多板；六段式 Launch/Doctor/Drive/Evidence/Cleanup/Helpers + Isolate + golden smoke；规范目录 `.agents/skills/verify-<target>/`，同时生成 `.claude/skills/verify-<target>/SKILL.md` 指针；含上位机 verify 与无硬件 headless 自测；`verify.json` 带 `schema_version`；保留 pstack 原有的 `features/` 卡片设计；原样复制 `run_tool.py` 并把哈希写入 `verify.json.tool_sha256`；从 `plan.md` 安全包络校验/生成 `verify.json` 的 `safety`（只校验/生成，不静默改写）；按不同板型/目标拆分（同型号多块实体板不拆）；按目标声明的能力生成/校验标准动作：`target.uid_quality` 为 `unique | weak` 时必须生成/校验 `read_uid`，为 `none` 时不生成 `read_uid`、不要求 UID 绑定；带执行器的 target 必须生成 `safe_stop`（两者仅 `hardware` target 需要）；不假定调试探针：链路标识、读 UID 的渠道按板子实际能力（SWD、bootloader 查询、应用层协议、OTA 读取等已登记只读动作均可）；阶段一的四项（尤其安全包络草稿）必须先完整写入 `.agents/local/drafts/verify-<target>/stage1.md` 并把绝对路径告诉用户，再问确认（见 2.5）；报告白名单与 actions 的差集。
- `maintain-verification-skill`：去 PR；踩坑反馈、golden 基线、`run_tool.py` 哈希校验与重绑、旧 `verify.json` schema 迁移（含 `uid_quality: none`、action `link_mode`、字符串/对象 `mcp_readonly`、旧 `probe_sn` 合同的提示重建）、旧 `.cursor/skills/verify-*` 路径迁移到 `.agents/skills/verify-*`、`features/` 卡片与验收标准映射维护、frontmatter 漂移检查；提出的 safety 变更或迁移差异先按 2.5 写草稿给用户看，再按 re-plan/批准流程处理。
- `show-me-your-work`：六列 TSV，`log.py`，`done:` / `blocked-physical:` / `downgraded:`，phase=合同项或 `adhoc`，同模型自查标注，重写审计段并清掉 pstack 残留字符串。
- 新增 `design-assisted`、`design-wish`（见第 3 节）。

### 2.3 其他
- 只加固与嵌入式相关、含 Cursor/PR 残留的技能（no-prose、unslop、technical-writing、statechart、create-formal-verification-skill、interrogate、arena、swarm、figure-it-out）：去掉 Cursor 路径、PR/worktree 假设、不适用步骤；通用写作类技能不重写内容，避免引入新风险，但允许做最小字符串替换以通过静态校验。
- 保留 24 条 `principle-*`：只重写与嵌入式/Claude Code 冲突的条目，实施前生成重写清单核对；其余通用技能保留（含 `in-your-own-words`、`architect`）。
- Playbook 22 → 18：删 opening-a-pr / babysit / shipping / autopilot-full / autopilot-stack；新增 `deliver-for-acceptance.md`；`multi-phase-plan` 改名 `plan-and-gate` 并改写为嵌入式闭环版；重写 runtime-forensics 第 3 步等。
- 残留清理正则（静态校验器，带词边界）：`pstack-models`、`agent-transcripts`、`~/.cursor/projects`、`\.cursor`、`\bPR\b|\bpull request\b|\bgh\b|\bworktree\b|\bbugbot\b|\bautomations\b`、`poteto`、被删技能名、裸技能名；automate-me 的会话记录路径改为 `~/.claude/projects/<slug>/<session>.jsonl`。
- 提问方式（v21）：默认直接在对话正文输出编号问题清单，不主动调用 `AskUserQuestion` 弹窗；只有用户明确要求用弹窗时才用。弹窗不可用（如 `-p` 模式）自然走纯文本。写进协作规范模板、`design-common.md`、harness 文档与相关技能。

### 2.5 草稿先给用户看（硬规则）

用户确认任何草稿之前，必须先让用户能看到这份草稿；不允许问“是否按上面的草稿/模板确认”而对话里或文件里没有这份内容。

- 完整草稿一律先写到项目根下 `.agents/local/drafts/<主题>.md`（如 `setup/rules-preview.md`、`verify-<target>/stage1.md`），在对话里给出绝对路径、改动摘要与需要用户重点看的部分，再问确认。内容很短（几行）时可以直接贴在对话里，同时仍可写入草稿文件。
- 适用场景至少包括：setup 的协作规范模板全文与写入差异、create-verification-skill 阶段一的四项（目标、安全包络草稿、features 卡片、动作登记）、设计阶段需要用户拍板的方案要点草稿、maintain-verification-skill 提出的 safety 变更。
- `setup_rules.py preview` 返回的完整 diff 必须完整展示（贴出或写入草稿文件并给路径），不得只给摘要；用户确认前，不在 AskUserQuestion 里引用用户没看到的内容。
- 草稿目录是跨技能、跨阶段的固定辅助目录：setup、create/maintain-verification-skill、embedded-mode、design-* 在需要用户确认草稿时都可以写，不受方案阶段可写清单限制，setup 模板里作为固定项列出且不可删除。写文件前按 `.agents/.gitignore` 规则保证 `/local/` 被忽略（不存在就创建或补齐）；不在 git 仓库时直接写当前目录。设计阶段的内部工作草稿仍放 `.agents/plans/<slug>/drafts/`，需要给用户确认的展示副本写到 `.agents/local/drafts/`。
- 草稿位于 `.agents/local/`（已忽略，不提交），确认后保留，不立即删除。
- 写进协作规范（`collaboration-spec.md`）、`design-common.md`、`setup-embstack`、`create-verification-skill`、`maintain-verification-skill`。

### 2.4 调用机制
- 全部技能（含 `setup-embstack`）都 `disable-model-invocation: true`；全局配置只能由用户显式 `/embstack:setup-embstack` 触发。
- 主代理需要执行任何技能（包括 embedded-mode、design-*、in-your-own-words、create-verification-skill 等）一律通过“用绝对路径 Read `<插件根>/skills/<名>/SKILL.md` 并遵循”加载，不依赖 Skill 工具或 slash command；slash command `/embstack:<名>` 只给用户点名用。
- 插件根通过 `resolve_plugin_root.py`（读 installed_plugins.json / 缓存目录）解析。
- Read 加载的硬约束（写进协作规范与静态校验器）：被 Read 加载的插件 skill 正文禁止使用 `${CLAUDE_SKILL_DIR}`、`${CLAUDE_SESSION_ID}`、`$ARGUMENTS` 等 skill 变量，也不依赖 `allowed-tools`；唯一例外是 `setup-embstack`（只由用户 slash 调用、不经 Read 加载）可使用 `$ARGUMENTS`。所有内部引用用插件根绝对路径，或以 SKILL.md 所在目录为基准、由 `resolve_plugin_root.py` 解析。
- README 第一屏写 `/embstack:setup-embstack`。
- 交接机制：设计 skill 批准并提交后，主代理在同一会话 Read `embedded-mode/SKILL.md` 并按它的启动检查继续执行（交接时显式传 slug，避免多方案时再问用户）；新开会话运行 `/embstack:embedded-mode` 也能从盘上状态续上。

### 2.6 v19/v20 接口变更清单（实施时必须同步）

- `docs/schemas/verify.schema.json`：`safety.target.uid_quality` 加 `none`；`safety.target.link_kind`（可选，描述链路类型，不存实际标识值）；`read_uid_evidence` 改为 `uid_quality≠none` 时必填，默认不写死 SWD 字段；action 增加 `link_mode: probe | direct`（普通动作可省略：有 `probe_enum` 时为 `probe`，否则 `direct`；`safe_stop` 必填，走 CAN 等非调试探针链路标 `direct`）；`probe_enum` 仍是可选顶层字段。
- `docs/schemas/contract.schema.json`：字段改为 `link_id: string|null`、`link_confirm_mode: id | single | null`、派生 `link_confirmed: bool`、`identity_level: unbound | bound | link-only`；不再接受旧 `probe_sn`/`probe_confirmed`/`probe-only`（未发布，旧合同给明确报错，提示重建或 maintain 重绑）。
- `scripts/run_tool.py`：CLI 规范名为 `--confirm-link` + `--link-id <id>`（`--confirm-probe`/`--probe-sn` 作为兼容别名）；传脚本的 stdin 同时含 `link_id` 与 `probe_sn`（同值），环境变量同时设 `EMBSTACK_LINK_ID` 与 `EMBSTACK_PROBE_SN`；`link_mode=direct` 的动作不做探针枚举；safe_stop 链路选择按 4.3 的规则表；`uid_quality=none` 的迁移与拒绝规则；`read_uid_evidence` 无默认值；链路变更清 `uid_checked_session` 并重置身份。
- `scripts/static_check.py`、`scripts/check_contract.py`：`UID_QUALITIES` 加 `none`；`uid_quality=none` 时 `read_uid` 不是必需标准动作（登记了 `read_uid` 报错），`unique|weak` 时必须有 `read_uid` 且 `verify.json.read_uid_evidence` 非空；校验 `link_mode` 取值与 `probe_enum` 一致性；`target.link_kind` 不得留 T。
- `skills/create-verification-skill`、`maintain-verification-skill`、`embedded-mode/references/execution.md`、`setup-embstack/references/collaboration-spec.md`、`show-me-your-work`：`probe-only`→`link-only`、`probe_sn`→`link_id`（兼容别名保留说明）、`read_uid` 按 `uid_quality` 条件生成、`read_uid_evidence` 按渠道写、`link_mode` 说明、`: none` 场景、草稿规则；`golden_smoke.py` 生成时把 `<插件根>/scripts/resolve_plugin_root.py` 一并复制到 `verify-<target>/scripts/` 并调用它解析插件根。
- `scripts/setup_rules.py`：新增 `apply` 子命令（`commit` 保留为别名，行为一致），帮助文本与文档改用 `apply`；`tests/test_setup_rules.py` 补 `apply`/`commit` 等价用例。
- 测试：见第 8 节新增用例。

### 2.7 v21 接口变更清单（实施时必须同步）

- 删除 `agents/design-reviewer.md`；`static_check.py` 必查文件清单移除它；`~/.claude/rules/embstack.md` 模板去掉 `评审子代理` 角色行（只剩实施子代理、调研子代理、方案与判断）。
- `references/design-common.md`：去掉“独立评审”整节、`review.md`、“评审结论摘要”；改为“摸底与决定点清单 → 实证与比较（事实出处 / 一次性原型 / 方案比较）→ 草案 → 自检 → 口头汇报 → 批准”；`.agents/.gitignore` 内容去掉 `/plans/*/review.md`；可写清单去掉 `review.md`、加 `.agents/local/<slug>/prototype/`；plan.md 栏目“评审结论摘要”换成“方案比较与自检”。
- `design-assisted`、`design-wish` 的 SKILL.md：描述与差异去掉独立评审，写清自检与原型触发。
- `embedded-mode`、`execution.md`、`plan-and-gate.md`、`feature.md`、`session-pickup.md`、`create-verification-skill`、`maintain-verification-skill`、`embedded-help`：把“回设计评审 / 重新评审”改成“回设计自检 / 重新自检”；`feature.md` 去掉“设计有争议找独立评审子代理”，改为有争议时用 `arena`（用户同意）或做原型；`session-pickup.md` 去掉 `review.md`。
- `arena`、`interrogate`：评审者从 `embstack:design-reviewer` 改为 `general-purpose` 只读 brief（保留“只读、不改文件”要求），模型读 rules 的 `方案与判断` 行；`interrogate` 的评审对象仍是代码变更（diff），不评抽象方案。`show-me-your-work`、`automate-me`：去掉对 `design-reviewer` / `评审子代理` 角色行的引用与 `AskUserQuestion` 强制用法。
- `setup-embstack` 与 `collaboration-spec.md`：提问格式改为默认纯文本编号问题、仅用户明确要求时用 `AskUserQuestion`；角色行去掉 `评审子代理`；可写清单去掉 `review.md`、加 `.agents/local/<slug>/prototype/`；去掉 `review.md` 落盘时机措辞。
- `scripts/run_tool.py`：报错文案“必须回设计评审”改为“必须回设计自检”；`scripts/static_check.py`：移除 `design-reviewer` 必查项，并加反例检查（`design-reviewer`、`评审子代理`、`评审结论摘要`、`review.md` 不得再出现在插件正文/规则模板里，测试样例除外）。
- `docs/harness/claude-code.md`：子代理表去掉 `design-reviewer`，只读评审写 `general-purpose` 只读 brief；`AskUserQuestion` 说明改为默认纯文本；角色行去掉 `评审子代理`；路径表去掉 `review.md`。
- 版本号：`plugin.json` 与 `marketplace.json`（metadata 与 plugins[0] 两处）统一 `0.2.0`；规则写进 `docs/plan.md` 第 11 节与 `README.md` 维护说明：`0.x.y`，较大框架/流程/架构改动 x+1 且 y 置零，小更新 y+1，最前面大版本号只有用户能改；AI 在 `dev` 提交时按规则同步更新两处版本号。

## 3. 方案设计阶段

### 3.1 技能划分
- 两个并列技能 `design-assisted`、`design-wish`，共用 `plugins/embstack/references/design-common.md`（不放在 `skills/` 下，避免被当成技能扫描）。
- 各自 SKILL.md ≤60 行，开头要求先 Read 公共文件再按差异执行。
- 差异：辅助模式 = 用户拍板、逐议题闸门、需求分组确认；许愿模式 = AI 定架构、少打扰、首轮完整需求草案 + 拍板清单、一次确认。

### 3.2 共用流程（设计 skill 在批准并交接 embedded-mode 后结束）
0. **启动（除先创建/维护 `.agents/.gitignore` 与 `.agents/local/sessions/<session_id>.json` 外只读）**：先创建/维护这两个文件，再写任何设计产物；当前若是 plan 权限模式，先请用户切换（该模式会拦住写文件，落盘规则执行不了）；读项目 AGENTS.md / CLAUDE.md / 既有规范 / 相关记忆；扫 `.agents/plans/`、`verify-<target>` 与 features 卡片；引用旧决策时一句话复述内容、日期、原因；不用裸序号。
1. **首轮**：模式确认；大/小任务判断（判断不了就把“分阶段讨论还是直接给草案（我推荐 X，因为……）”并进首轮编号问题）；复述需求理解；编号问题清单（背景一句 + 选项 + 推荐 + 理由，直接在对话正文给；默认不用 `AskUserQuestion` 弹窗）。辅助大任务按需求组逐组确认；许愿给完整需求草案 + 拍板问题。用户答完前不起草架构。**用户答完本轮问题后立即落盘** `plan.md`（先写目标、已确认决定、未决问题）与 `state.json`（`drafting`），不等草案成形。
2. **摸底与决定点清单**：先查后问——看项目规范、旧决策、SDK 源码、手册、已有代码；把方案要定的事整理成“决定点清单”，每个决定点标类型：`人拍板`（取舍、偏好、没出处的数值）、`查得到`（去查出处）、`实验判定`（做原型）、`比方案`（多个可行形状）、`T`（只能实测）。清单口头给用户看并写进 plan.md。问人是最后手段，只有偏好、不可逆操作、真实死路、意图不清才问。
3. **调研**：先在 `research/` 写自己的假设，再派浅调研子代理（网上 + 本地项目 / SDK / 文档 / 资料），每份产出 `research/<topic>.md`。调研强度按任务规模与用户要求分级：
   - 小任务：默认 1 个浅调研子代理，可只查本地资料 + 少量网上资料；
   - 中等及以上任务：默认 2 个并行子代理（一个查网上、一个查本地项目/SDK/资料）；
   - 更重或 AI 自行升级到多于 2 个子代理时：先向用户报告数量/范围/成本，经用户确认再派；
   - 用户明确要求简单调研：用 1 个浅调研子代理；
   - 用户明确要求详细/深度调研：直接允许派 3 个及以上子代理（可顺带告知数量/范围），不再等确认。
   调研子代理模型/effort 按 rules 文件规则并向用户回报；技术选项和默认值必须在调研之后给出并注明依据。调研子代理返回后先写 `research/<topic>.md` 再进入下一步；用户每拍板或否决一项，当轮写入 `plan.md`（含“未决问题”和“已否决的选项及理由”）。
4. **实证与比较**（取代独立评审）：
   - **事实出处**：关键硬件事实标可信度等级——手册页码/SDK 文件行（指到行）、走查、跑过脚本、实机复现；停在哪一级写哪一级，未证标 T。
   - **一次性原型**：能廉价实验判定的决定点，在 `.agents/local/<slug>/prototype/<topic>/`（不提交、按方案隔离）搭最小实验，只回答一个决定；主机侧编译/仿真/headless/脚本，不碰板、不改生产源码与构建配置，不写测试框架、不做抽象；观察本身就是测试；回复写清试了什么、观察到什么、推荐哪个、路径，并声明原型是一次性的。条件触发、不强制数量：能廉价实验判定且有多个候选的默认做；权威资料能定论的不做；纯偏好不做；没有决定就不做原型。
   - **方案比较**：有实质分歧的架构/接口/模块边界，用 `architect` 的双形状法或列 2-3 个候选，在 plan.md“方案比较与自检”里留一行式对照（候选/优点/代价/为何选它）；小任务只写选定方案加一句理由。`arena` 仍只在用户同意时用。
5. **草案**：辅助大任务逐议题（摸底 → 实证/比较 → topic 草案 → 用户拍板 → 下一议题）；小任务直接草案。许愿模式 AI 定技术栈和架构，必要时内部按议题拆分；有界面先出静态 HTML 预览（先自己检查；查看方式：给文件路径 / 浏览器打开；无浏览器工具时如实说明）。草案要覆盖 plan.md 全部栏目（见 3.5）。
6. **落盘**：持续落盘，不停到这一步才开始。写 `plan.md`、`state.json`（status=awaiting-user），向用户汇报前方案文件必须是最新的；小任务的 `preview/`、`changes.md` 按需创建，不为文件齐全增加负担。
7. **自检**（主代理自己做，不派子代理）：汇报前对照清单过一遍，把结果写进 plan.md 的“方案比较与自检”小节（只写有缺口或有分歧的项，无缺口一行结论）：
   - 需求覆盖：每条需求都能落到任务和验收标准；
   - 决定点闭合：每个决定点有去向（已拍板/已查实/已实验/T/未决）；
   - 事实出处：硬门禁有出处，未核实的标 T；
   - 约束一致：不和项目规范、旧决策、资源、安全包络冲突；
   - 接口完整：状态机/数据流/帧边界/错误路径；
   - 验收可测：每条硬门禁可测有出处，能对应到验证计划/卡片；
   - 安全包络完整：限值、高危白名单、禁做项、safe_stop、uid_quality、预授权不可逆动作无遗漏；
   - 不过度设计：没有超出需求的抽象或防御。
   发现问题就改，改完再过；无法闭合的写进未决问题或标 T，在汇报里说明。
8. **口头汇报**：第一次完整汇报前先 Read `in-your-own-words/SKILL.md` 并执行，复述用户目标和需求，再口头汇报。口头汇报是完整方案的精简版，必须保证完整性、不能碎片化；汇报 checklist：方案要点、关键取舍、做了哪些实验/比较与证据、风险与未覆盖项、需要用户准备的硬件、验收要点、完整方案文件路径、待拍板问题；末尾按四段式闸门卡请求授权。需要用户拍板的草稿（安全包络、动作清单等）按 2.5 先落盘 `.agents/local/drafts/` 并给出路径。
9. **批准**：用户明确说同意/开始实施后：
   - 先用 `check_contract.py` 校验 `plan.md` 的“未决问题”为空、安全包络必填项齐全，不满足就不进入批准。
   - 分支检查：当前分支；dirty 检查用 `git status --porcelain --untracked-files=all`，排除本方案的 `plan.md`/`state.json`、其他处于 `drafting`/`awaiting-user`/`abandoned` 的方案的 `plan.md`/`state.json`、`.agents/.gitignore`、`.agents/local/`（不排除整个 plan 目录）；本方案在用户追加路径里写过的文件（清单记在 `.agents/local/<slug>.json`）单独列出，由用户选随方案一起提交或保持未提交，不算 dirty；其他路径有修改或未跟踪文件就停下，列出路径，请用户 commit/stash，绝不自动 stash；有 dev 分支时任务分支从 dev 切出，无 dev 时从当前默认分支切出；非 git 仓库降级需用户同意；项目 `.gitignore` 若整体忽略 `.agents/` 则提示放行 plan/verify 路径。
   - 同 target 已有旧计划仍处于 `acceptance-pending` 时，批准前口头提示用户；`hardware` target 说明“旧计划待验收，新计划将归档旧合同”，用户确认后再继续。
   - 写 `state.json`（approved + 原话摘要脱敏 + plan_sha256）→ 写执行授权合同（`.agents/contracts/active/<slug>.json`，含 target 与 target_kind；同 target 旧合同归档/撤销；`software` target 不写合同）→ 按项目 Git 规范提交 `plan.md`、`state.json`、`.agents/.gitignore` → 直接交接 embedded-mode 同会话执行（显式传 slug）。
   - 未批准按反馈改；重大改动重走自检。

### 3.3 大任务判定（不含硬件风险）
满足任一条按大任务：
- 需要用户先做架构或需求取舍；
- 涉及多个模块/层/核/仓库，或引入新协议、新数据链路、新对外接口；
- 需要改既有架构约束、项目规范、资源分配表或旧决策；
- 预计跨会话或超过一天、需分阶段交付；
- 多条路线且选择会实质改变交付物。

碰板、烧录、涉及电机驱动、有硬件风险都不算。两种模式用户都可改判；中途发现比预想大，停下说明并提议升级。

### 3.4 许愿模式追问触发条件
先查后问：问前先看项目规范、旧决策、SDK、已有代码和调研；查不到才问；数值没出处不自己定，标 T 或问用户。
1. 需求不清/有歧义，或存在会实质改变交付物的多解权衡（含范围边界、是否分期）；
2. 缺失只能由人提供的事实（板数/型号/接线/协议版本/供电/同事分支状态等），或设计期环境异常需人处理（缺文档/SDK/无板可查）；
3. 不可逆、安全、高成本或外部约束（OTP、整片擦除、读保护、推送、打标签、共享分支影响同事），以及与项目既有规范或已确认旧决策冲突、要推翻旧决策；
4. 用户直接感知、事后改起来贵的偏好（界面形态、对外协议、文件格式、命名），且项目规范和调研都没有定论——“用户看得见、改起来贵、规范和调研都定不了”才问；能从文档/SDK/调研查到的写进“假设与默认决定”并注明依据；
5. 方案确认关口。

用户中途提新想法属于响应规则：接住并评估影响，给选项和推荐，不默默吞下也不直接拒绝。

### 3.5 文件布局 `.agents/plans/<slug>/`
- `plan.md`（提交；除 re-plan 重新自检/批准外冻结）：
  - 目标与范围（含非目标）
  - 前提、分支与合入
  - 已确认决定 D（只记用户明确确认的选项核心，不把选项里的示例细节当成用户决定）
  - 方案（架构/模块边界/接口协议/数据流；状态机/数据流/协议帧必须有流程图或字符图）
  - **安全包络与高危动作**：一个 ` ```embstack-safety ` 围栏内放规范化 JSON（数值限值、高危动作白名单（按 action_id）、禁做项、授权范围、`safe_stop` 动作、`target.block_device`、`target.uid_quality`、`target.link_kind`（可选：`debug_probe | adapter | endpoint | none`，描述链路类型；实际标识值不写进 safety，只记在合同里）等）；另写依据与待确认项。`target.uid_quality`（`hardware` target 必填）取值 `unique`（UID 唯一标识这块板）、`weak`（读得到但不能唯一标识，按降级处理）、`none`（该目标不提供 UID，或经可用链路读不到；不做 UID 读取与绑定，身份依据为链路标识 + 台架状态）；`unique/weak` 时 `read_uid` 的渠道不限调试口（SWD、bootloader 查询、应用层协议、OTA 读等已登记只读动作均可），由 verify 技能按板子能力写。无出处的数值用 T 结构 `{"value": null, "status": "T", "source": "...", "blocks": ["action_id", ...]}`；action 也可用 `depends_on: ["T_id", ...]` 声明依赖；**安全限值、高危白名单、safe_stop、`target.uid_quality`（`hardware` target 必填）、预授权不可逆动作的参数值不允许留 T，必须在批准前由用户确认**；只允许“后续实测阈值”类 T 保留，并列出依赖它们的禁用动作（依赖未确认 T 的动作一律拒绝，`run_tool` 按 `blocks`/`depends_on` 强制）
  - 任务拆分（可验证单元）
  - 验收标准（每条标 `[硬门禁]` 或 `[观测]` 并写出处；无出处只能标 `[观测]` 或 T，且须在汇报时请用户确认）
  - 验证计划（对齐 features 卡片 ID，缺的写“需新增卡片”；写清保护证据来源与 protection_check）
  - 假设与默认决定（带依据）
  - 风险与待实测项 T（不预设阈值，由人判定）
  - 需要用户准备/参与的硬件与人工操作（列最后）
  - 实现与方案不符时的处理（细节 AI 定并记录到 `changes.md`；影响安全包络/验收标准/架构/接口就停下，回设计自检并重新批准）
  - 方案比较与自检（有实质分歧的架构决定一行式对照；自检发现的问题与怎么补的，无缺口一行结论）
  - 未决问题（批准时必须为空）
  - 已否决的选项及理由
- `state.json`（提交，最小状态，规范化 JSON）：slug、target、target_kind、mode、size、status、current_topic、next_step、approved_at、approval_words（脱敏摘要，不含本机路径）、plan_sha256、auth_ref（相对路径，不含本机绝对路径；`software` 为空）、updated_at。只在门禁点（approved、开始执行、待验收、验收完成/放弃、验收返工 `acceptance-pending → executing`、re-plan 回 `drafting`/`awaiting-user`）提交；执行期进度写 `.agents/local/<slug>.json`（不提交）。
- `drafts/`、`research/`、`preview/`、`changes.md`：本地不提交（按需创建），忽略规则统一写在 `.agents/.gitignore`（v21 起不再有 `review.md`）。
- `acceptance.md`：验收阶段产出，提交。

### 3.6 状态机
`drafting`（设计进行中）→ `awaiting-user`（待确认）→ `approved`（已批准）→ `executing`（embedded-mode 执行中）→ `acceptance-pending`（待人类验收）→ `accepted`（验收完成）/ `abandoned`（放弃）。

规则：
- embedded-mode 执行 `approved`/`executing` 且 plan 哈希匹配的方案；全部任务完成后的收尾顺序见 4.7：先在 `executing` 状态跑完自动验收项，再写 `acceptance.md`，最后写入 `acceptance-pending`（门禁点把 `state.json` 与 `acceptance.md` 一起提交）。
- 验收返工：`acceptance-pending → executing`（门禁点提交；记录用户验收意见到 `changes.md`/`acceptance.md`；safety 未变则合同保持有效，无需重新授权；safety 变了按 re-plan 处理）。
- `acceptance-pending → abandoned`（用户决定放弃）。
- `approved`/`executing` 中途用户决定放弃 → `abandoned`（门禁点提交；`hardware` target 的合同 revoked 并归档）。
- re-plan：影响安全包络/验收标准/架构/接口时停下，状态回到 `drafting` 或 `awaiting-user`（门禁点提交），旧合同标记 revoked 并归档，重新自检/批准后生成新合同。
- `drafting`/`awaiting-user` → 续做设计而非新建；有多份时列出来让用户选，或选“新建任务”；
- `drafting`/`awaiting-user` → `abandoned`（用户明确说不做了；此时没有合同，从未提交过的方案不必为此提交）；
- `accepted`/`abandoned` 忽略；
- 多个 `approved`/`executing`/`acceptance-pending` 方案时口头列出 slug + 目标一句 + 状态 + 批准时间，让用户选择或选“新建任务”；
- 克隆/换机后 state 是 `approved`/`executing` 但本机无合同 → 硬件目标暂停、软件目标可继续（`software` 本来不需要合同），口头重新授权后生成合同；
- `plan.md` 哈希不匹配 → 停下，请用户重新批准或回滚（优先级高于 safety 哈希）；
- `accepted`/`abandoned` 由主代理在用户最终确认后写入；除 re-plan 撤销外，**此时**才把合同从 active 归档到 archive；`acceptance-pending` 期间 `hardware` target 的合同保持 active，但 `run_tool` 只允许 `safe_stop`、只读动作和身份复读；用户验收时还需要 AI 烧录或驱动，就按返工回到 `executing`；
- 状态更新写入 `state.json`（门禁点）或 `.agents/local/<slug>.json`（执行期进度）。

哈希规范化：`plan.md` 与 safety 统一按 UTF-8 无 BOM、换行归一为 LF 后计算 SHA-256；JSON 用规范化 JSON（`sort_keys=True, separators=(',', ':'), ensure_ascii=False`）；`plan.md` 围栏里的 safety 与 `verify.json` 的 `safety` 都按同一算法哈希。动作参数（预授权条目、`irreversible_grants`、运行时调用参数）也统一按同一套规范化 JSON 比较，先补上 schema 默认值再比，不按字符串原样比较。

### 3.7 放行前写文件白名单
本节是方案阶段唯一的可写清单（已由用户确认）。setup 把它作为默认模板写进全局规则文件，用户可增删。批准前不提交；批准后写合同并按 Git 流程提交 `plan.md`、`state.json`、`.agents/.gitignore`。

目的：方案讨论时间长时，防止上下文压缩丢失没有落盘的细节。只给写权限不够，还要规定什么时候必须写。

- 默认模板，方案阶段不用问就能新建和修改：
  - `.agents/plans/<slug>/`：`plan.md`、`state.json`、`drafts/`、`research/`、`preview/`、`changes.md`；
  - 辅助文件：`.agents/.gitignore`，以及 `.agents/local/` 下的 `sessions/<session_id>.json`、`drafts/`（给用户确认的草稿，见 2.5）、`<slug>.json`、`<slug>/prototype/`（设计期一次性原型，按方案隔离）、`build/`（设计期临时构建，写明用途）；同目录的合同摘要和动作锁只归 `run_tool` 写；
  - 用户在 setup 里追加的路径（例如项目习惯用的 `docs/plan.md`、`docs/research/`），默认为空。规则文件是全局的，追加的路径对所有项目生效，setup 要向用户说明；追加路径里原本就有、不是本方案创建的文件，先问用户再改。
- 方案阶段一律不写（优先于上面的可写清单；用户追加路径里的文件按上一条办）：源码、构建和工程配置、`verify-<target>`、授权合同、已有的项目文档（README、AGENTS.md、CLAUDE.md、协议文档、资源分配表等）、全局配置；不提交、不建分支。需要改已有项目文档时，写成 `plan.md` 里的任务，批准后再做。
- 必须落盘的时机：
  - 首轮问题得到用户答复后，立即建 `plan.md`（先只有目标、已确认决定、未决问题）和 `state.json`（`drafting`），不等草案成形；
  - 用户每拍板或否决一项，当轮写入；`plan.md` 增加“未决问题”和“已否决的选项及理由”两节，批准时“未决问题”必须为空；
  - 调研子代理返回、一个议题定稿后，先写文件再进入下一步；
  - 向用户做方案汇报之前，文件必须已是最新。
- 压缩后恢复：`SessionStart` hook（matcher `compact`）提示 AI 先重读当前方案文件和正在用的技能文件再继续，细节见第 5 节 Hooks。
- 生效范围：通过 embedded-mode 或 design-* 进入的方案阶段；普通聊天不自动建文件。规则文件每个会话都会加载，所以规则正文里必须写明这个范围。批准后 `plan.md` 照旧冻结。例外：`.agents/local/drafts/` 按 2.5 作为跨技能、跨阶段的固定辅助目录，不受本节范围限制。
- 约束方式：靠规则文本，不加 hook 拦截。
- 已有的全局规则或设置文件与本清单冲突时，按第 6 节“冲突处理”办。

### 3.8 复用 pstack 能力
- `in-your-own-words`：直接用。
- `architect`：借双形状法与检查表（追踪涉及系统、模块边界与签名、每份状态一个 owner），不单独调用。
- `prototype`（`playbooks/prototype.md`）：方案阶段的一次性原型规则见 3.2 第 4 步；执行阶段的 prototype playbook 保留。
- `blast-radius`：借可信度等级（指到行/走查/跑过/实机复现），用于方案阶段的事实出处标注。
- `interrogate`：不用于抽象方案；保留为代码变更（diff）的对抗式评审，评审者用 `general-purpose` 只读 brief（发现必须能跑出来、只报不修、按意图判断）。
- `arena`：默认不用，仅架构路线真有争议且用户同意时可选；交叉评审同样用 `general-purpose` 只读 brief。
- `create-verification-skill` / `maintain-verification-skill`：方案阶段只读检查，放行后由执行阶段调用。

## 4. 嵌入式执行机制

### 4.1 授权合同
- 口头四段式闸门卡：目标与门禁、需用户准备的硬件条件、一次性预授权范围与数值限值、未覆盖项与分支。`hardware` target 的闸门卡加一句“读不到 UID 时会自动降级继续”，让没参与过这个决定的同事也知情。方案阶段已确定要做的 OTP、熔丝、读保护等不可逆动作，应列进“一次性预授权范围”，写清烧哪一项、值是什么、为什么；用户说“开始闭环实施”即一并授权，闭环里不再单独问。用户明确拒绝在方案期预授权的，只在安全包络里登记该动作，不列入预授权范围，执行到该动作时按 4.3 单独询问；这是合法方案，`check_contract.py` 不因此拒绝批准。
- 一次性口头授权，自方案批准起在整个执行期间有效，人离开电脑也有效；无 TTL、无 renew-auth、无逐动作 human_present 矩阵。
- 合同 `.agents/contracts/active/<slug>.json`（本机不提交，由 `.agents/.gitignore` 的 `/contracts/` 忽略；仅 `hardware` target 需要）：slug、target、target_kind、授权范围、用户口头授权原话摘要、时间、链路标识：`link_id`（字符串或 null：调试探针 SN、USB/adb 序列号、适配器的 USB 序列号或 VID:PID、串口名、网络目标的主机地址等）与 `link_confirm_mode`（`id` = 用具体 `link_id` 确认；`single` = 无稳定标识，用户确认只接了一个，此时 `link_id` 为 null；`null` = 未确认）；`link_confirmed` 为派生布尔（`link_confirm_mode != null`），不单独维护；未确认前为 unbound、目标板 UID（`uid_quality=none` 时不适用）、身份级别 `identity_level`（`unbound` → `bound`，或降级/无 UID 时为 `link-only`，附原因与时间，见 4.3）、`identity_hold`（身份异常时的硬件暂停标记）、`uid_checked_session`（哪个会话已复读过身份）、台架状态（用户口头认定：功率级是否上电、执行器/输出是否关闭等）、safety 规范化哈希、plan 引用、revoked、低危动作变更日志、`irreversible_grants`（单次不可逆授权记录：`action_id`、精确参数值、用户原话摘要、时间、是否已消费；不属于 `safety`，不参与 safety 哈希）。
- **合同只能由 `run_tool.py` 子命令创建和修改**：`--create`、`--confirm-link`（确认链路标识：`--link-id <id>`；无稳定标识时省略，记 `link_confirm_mode: single`；`--confirm-probe`/`--probe-sn` 保留为兼容别名）、`--bind-identity`、`--rebind`、`--set-bench`、`--log-low-hazard`、`--authorize-irreversible`、`--revoke`、`--archive`、`--status`、`--clear-halt`，全部留痕；项目里有 `verify-<target>` 时用项目里的 `run_tool.py`，还没有时（刚批准、生成前就放弃或 re-plan）用插件目录里的 `scripts/run_tool.py`，插件这份只处理不碰板的合同子命令（`--create`、`--confirm-link`（兼容 `--confirm-probe`）、`--set-bench`、`--revoke`、`--archive`），不执行任何板级动作；每次修改后由 `run_tool` 同步重算并写回 `.agents/local/contracts/<slug>.sha256`；AI 不得直接 Edit 合同。
- 合同摘要（SHA-256）存 `.agents/local/contracts/<slug>.sha256`；`run_tool` 每次校验，不一致则整份合同失效并记日志。
- 同一 `hardware` target 只允许一个 active 合同；新合同批准时旧合同归档/撤销。`software` target 不占名额、不建合同。
- 用户可随时口头撤销：`run_tool --revoke` 把 `hardware` target 的合同标 `revoked: true`，阻止后续 `run_tool` 动作，只保留 `safe_stop`（在途动作等当前步骤结束，或由 `run_tool` 在步骤间检查撤销标志；不承诺物理瞬间停止）；AI 记录并通知用户。
- weak UID（读到了但不能唯一标识这块板）：与“读不到 UID”同样处理，降级为 `link-only` 继续，见 4.3。`target.uid_quality` 取值 `unique | weak | none`（`none` 表示不提供 UID，跳过 UID 流程），随方案批准，不靠运行时猜。
- 台架状态变更（如用户说“现在断电了”或“EN 已拉低”）：由 AI 运行 `run_tool --set-bench` 更新并记日志。安全状态指执行器/输出已关闭，功率级可以上电（24 V 共电台架断电会掉逻辑电，靠拉低 EN 关闭输出）。

### 4.2 verify.json、安全包络与授权失效
- `plan.md` 的 `embstack-safety` 块是批准时安全包络的唯一真源；合同只存它的规范化哈希。
- `verify.json`（在 `verify-<target>` 内，带 `schema_version` 与 `target_kind`）拆两块：
  - `safety`：与 `plan.md` 安全包络一致的高危动作白名单（`action_id` 列表）、数值限值、禁做项、授权范围、`safe_stop` 动作、`target.block_device`、`target.uid_quality`、`target.link_kind`（可选，随 safety 哈希，不参与运行时匹配）；按规范化 JSON 计算哈希，必须与合同一致（`software` target 的 `safety` 可为空对象，不做合同比对）。预授权的不可逆动作在授权范围里以结构化条目列出（`action_id`、精确参数值、原因；参数值不得为 T 或依赖未确认 T），`run_tool` 同时校验动作和参数值；
  - `protocol_sha256`（协议文件路径与哈希）：独立字段，不在 `safety` 内，不参与授权哈希；不一致时只警告并记录；
  - `actions`：动作登记（`action_id`、name、脚本路径、sha256、`hazard: none|high`、`touches: none|probe|target`、`effects` 列表：read/attach/write/erase/reset/halt/flash/program/actuate、`link_mode: probe|direct`、参数 schema、`depends_on`、`protection_check`、`irreversible_kind`（`otp | fuse | read_protection | bootloader_no_recovery`；`irreversible: true` 必须带其中之一，没有则拒绝）。
  - `mcp_readonly`：允许直接使用的只读 MCP 工具白名单及确认依据（不 attach/halt/reset 的才可列入）。增删 `mcp_readonly` 条目记入合同低危变更日志（`software` target 记 `.agents/local/<slug>.json`），并在下次汇报告知用户；变更类工具名拦截优先于白名单，即使被误列进白名单也照样拦截。
- `action_id` 是 `safety` 白名单与 `actions` 的关联键；`run_tool` 按 `action_id` 匹配白名单；唯一例外是 `irreversible` 动作凭合同的 `irreversible_grants` 单次授权执行（见 4.3）。
- `create-verification-skill` 只校验/生成 `verify.json` 的 `safety`，不静默改写；`hardware` target 必须生成/校验：带执行器的 target 的 `safe_stop`；`target.uid_quality` 为 `unique | weak` 时的标准动作 `read_uid`（`none` 时不生成、不要求）；`probe_enum` 仅在调试探针类链路上可选生成（不生成时 `run_tool` 不查找探针，直接用合同里的 `link_id`）。并报告白名单与 actions 的差集（`irreversible` 动作未预授权、未进白名单属于合法差集，单独列出，不算 safety 漂移，不静默删除或改写）。与合同不一致 → 合同失效，口头重新授权。
- 三条变更路径：
  - (a) `verify.json` safety 意外漂移 → 从 `plan.md` 恢复并重新生成合同（口头重新授权）；
  - (b) 有意新增/修改高危动作或安全包络 → 更新 `plan.md` 安全包络 → 回设计自检 + 重新批准 → 新合同。唯一例外：执行中途才发现必须做的 `irreversible` 动作，可先登记进 `verify.json.actions`（标 `irreversible: true`），但未获单次授权前不能执行，按 4.3 办；这一步不改 `verify.json.safety` 和 `plan.md`，不触发 safety 哈希失效；
  - (c) 低危动作新增/修改 → 只改 `verify.json` 的 `actions`，记入合同变更日志，合同继续有效，下一次汇报时告知用户。
- 运行时所有动作参数按 `safety` 限值校验；依赖未确认 T 或 unbound 身份的动作拒绝（`safe_stop` 除外，见 4.3）。
- 授权失效语义：safety 哈希与合同不一致 → 整个合同失效，`run_tool` 拒绝除 `safe_stop` 外的所有动作；软件工作继续，按上面三条路径处理。
- 低危动作登记约束：脚本必须放在 `verify-<target>/scripts/` 内，登记时记录路径与 sha256，参数受 safety 限值约束。
- 高危/低危分类强制按 `touches` + `effects`：只有不改变 target/probe 状态、且 `effects` 仅为 `read`（不含 attach/halt/reset/write/erase/flash/program/actuate）的动作才能 `hazard: none`；任何包含 attach/write/erase/reset/halt/flash/program/actuate 的动作必须 `hazard: high` 且出现在白名单（常规烧录/擦除/写入/复位动作和 `read_uid` 在批准时预先登记进白名单；低危新增仅限只读类动作；`irreversible` 动作的单次授权例外见 4.2 路径 (b) 与 4.3，其他高危动作一律不适用）；schema 与 `run_tool` 强制，create/maintain verify 时复核。`software` target 不做白名单/合同强制，仅保留 schema 校验（本机命令默认 `hazard: none`、`touches: none`）。
- 高危动作靠 hazard 枚举判定（电源、电机/执行器、高压、不可逆擦除、OTP/熔丝、时钟/PLL 变更、attach/halt/reset 等）。

### 4.3 run_tool.py
- 只执行 `verify.json` 登记且哈希匹配的动作；动作必须是 CLI/SDK 脚本；只有 MCP 暴露的硬件操作必须提供 CLI wrapper 或明确报错“不支持”，不留隐形缺口。
- 链路类别（按动作决定）：`verify.json.actions.<id>.link_mode` 取 `probe`（走可枚举的调试探针链路）或 `direct`（不做探针枚举，直接把合同里的 `link_id` 或空值传给脚本，适用于 CAN FD/串口/OTA/网络链路）；不写时默认：`verify.json` 顶层有 `probe_enum` 则为 `probe`，否则 `direct`。`safe_stop` 必须显式写 `link_mode`（走 CAN 等非调试探针链路写 `direct`），避免同一 target 同时有 J-Link 和 CAN 时被拿去枚举探针。`link_mode=probe` 的动作由 `run_tool` 把链路的探针 SN（或空）通过 stdin `link_id`/`probe_sn` 与 `EMBSTACK_LINK_ID`/`EMBSTACK_PROBE_SN` 传给脚本；`direct` 动作只传合同的 `link_id`（可为空，空表示用户确认单连接），脚本自己用默认端口/地址。
- 普通动作（`link_mode=probe`）选链路：`verify.json.supports_probe_sn`（动作级可覆盖）为真时传合同 `link_id`（为空则传空）；为假时运行前用 `probe_enum` 枚举：只枚举到一个就用它（与合同 `link_id` 有值且不一致则拒绝），零个或多个则拒绝并提示人工确认。`direct` 动作不枚举。
- **`safe_stop` 始终可用**：只要求动作已登记、脚本 sha256 匹配。合同缺失、归档、撤销或失效，身份 unbound，台架状态未登记，`identity_hold`，会话不匹配，方案状态，都不阻止它，只记日志。
  - `safe_stop` 必须显式声明 `link_mode`（create/static_check 强制，不靠推断）。用哪个链路标识按这个优先级：
    - 第一步看当前 active 合同自身：`single` 且无 `link_id` → 直接传空、不枚举、不取归档旧标识（脚本用默认连接），停机后提示人确认；有 `link_id` → 记为记录标识（`direct` 直接传它；`probe` 且 `supports_probe_sn=true` 传它，不支持指定时进入枚举）。active 合同缺失（不存在/已归档/被替换）时才回退：取同 target 最近一份有 `link_id` 的归档合同的 `link_id`（没有则记录标识为空）。
    - `direct`：传记录标识（可为空），不枚举。
    - `probe` 且 `supports_probe_sn=true`：记录标识非空就传它，不枚举；为空时枚举，恰好一个就用它，零个或多个则报错并要求人立即断电。
    - `probe` 且 `supports_probe_sn=false`：运行前枚举。恰好一个：有记录标识且不一致时仍用它停机，然后提示人确认是否真的停住、没停住就断电；一致或没有记录则直接用。零个或多个：记录标识无法指定给工具，一律报错并要求人立即断电。
  - 锁的处理：target 动作锁无心跳时直接接管；锁被仍在运行的动作占用时，先终止那个动作再停机。占用者是 `irreversible` 动作时不强行终止，立即要求人断开功率级电源，等它结束后马上停机；占用者是另一个 `safe_stop` 时等它完成。
  - 唯一例外是 `run_tool.py` 自身哈希不匹配（执行的代码不可信），此时要求人立即断电。
- 其他动作校验：方案状态（`approved`/`executing` 放行；`acceptance-pending` 只放行只读动作和身份复读；其余状态拒绝；身份复读在 `uid_quality=none` 时不存在）、合同存在且未 revoked、未处于 `identity_hold`（处于时只放行只读动作和身份复读）、合同摘要一致、safety 哈希一致、target 动作锁、`verify.json.tool_sha256` 与当前 `run_tool.py` 一致（不一致硬阻断，提示运行 maintain 重绑）、`protocol_sha256`（不一致警告并记录）、会话来源。`software` target 跳过方案状态、合同、safety 哈希、动作锁与 UID/链路标识校验，仍做 `tool_sha256`、会话来源、动作登记、脚本 sha256、`depends_on` 与参数限值校验；`protocol_sha256` 若存在仍按警告处理。
- 会话来源：hook 用 stdin JSON 的 `session_id`；主代理/子代理执行 `run_tool` 时取环境 `CLAUDE_CODE_SESSION_ID`，若环境有 `CLAUDE_CODE_CHILD_SESSION`（或 stdin 字段标明为子会话）则视为父会话的一部分；环境无会话 id 时取 `.agents/local/sessions/` 下最近更新的一份并记日志，一份都没有则拒绝硬件动作。
- target 动作锁（原探针 SN 锁，按 target 互斥，不依赖探针存在）：文件 `.agents/local/locks/<target>.lock`，owner + 时间戳 + 心跳；TTL 大于单动作最大超时（默认 30 分钟，可在 `verify.json` 配置）；每次调用续期；过期且无心跳可接管并记日志。
- **unbound 两阶段规则**（unbound 指合同 `identity_level=unbound`：链路标识还没确认；或 `uid_quality=unique/weak` 时 UID 既没绑定也没降级；或 `uid_quality=none` 时链路已确认但台架还没登记为执行器/输出已关闭；区别于 T 数值）：合同 unbound 时，除 `safe_stop` 外只允许链路标识确认、`read_uid`（`uid_quality≠none` 时）和探针枚举，且台架状态必须是已登记且执行器/输出已关闭（功率级可上电）、不 halt/不复位目标。其余所有改变板子状态、驱动执行器、烧录、reset/halt 的动作必须身份级别为 `bound` 或 `link-only`，且链路标识已确认（`--confirm-link --link-id <id>`，无稳定标识时 `--confirm-link` 不带 `--link-id` 记 `link_confirm_mode=single`；兼容别名 `--confirm-probe`/`--probe-sn`）。绑定流程与结果记日志。
- **身份绑定与降级规则**（按 `target.uid_quality` 分两条路）：
  - `uid_quality=unique | weak`：`verify.json.read_uid_evidence` 必须非空，列出所选读取渠道的连接证据字段名（调试口如 `idcode`/`chip_model`，bootloader 如 `bootloader`/`query_ack`，应用层/OTA 如 `can_ack`/`fw_version` 等），由 create-verification-skill 阶段一按渠道写好，`static_check`/`check_contract` 校验其存在；`run_tool` 只认这份声明，不写死 SWD 字段。`run_tool --bind-identity` 自己执行已登记的 `read_uid`，不接受调用方传入结果；脚本输出结构化结果和连接证据。分三种结果写入合同：
    - `ok`（读到 UID）：`unique` 时绑定 UID，身份级别 `bound`；`weak` 时记下读到的值，按下一条降级；
    - `unavailable`（脚本明确返回该结果，并且连接证据与 target 一致；适用于芯片没有 UID、接口读不出、读回全 0/全 F）：链路标识已确认且台架状态已登记时，自动降级为 `link-only`，用“链路标识 + 台架状态”作身份依据，继续执行合同内已批准的全部动作（含烧录和执行器动作；数值限值、`safe_stop`、`protection_check` 照旧）。AI 在对话里告知一次并记日志，不等用户回复；`acceptance.md` 列明本次是降级执行；
    - `link_fail`（连不上目标）：属于连接故障，不降级；硬件暂停、软件继续。超时、非零退出、输出无法解析、没有连接证据或证据与 target 不符，一律按 `link_fail`。
    - 身份异常暂停：读到的 UID 与合同不符（含 weak UID 的值变了），或合同已经 `bound` 后来却返回 `unavailable` → `run_tool` 在合同写 `identity_hold`，软件继续，请用户确认。复读一致就自动解除。
    - 解除暂停或换板：用户口头确认后用 `--rebind` 重新判定一次，并重新确认台架状态，不用重新批准方案。`ok` 重新绑定；`unavailable` 降为 `link-only`；`link_fail` 保持暂停。
    - 身份复读：`run_tool` 在本会话第一次执行改变板子状态的动作前自动复读一次，一致则记入 `uid_checked_session`；`--set-bench` 会清掉这个记录。复读得到 `link_fail` 就拒绝这次动作，下次动作再试。功率级上电且执行器/输出未关闭时不能复读（见 4.5），放行并记日志；功率级上电但输出已关闭时可以复读。
    - `link-only` 之后又读到 UID（`uid_quality=unique`）→ 升级为 `bound` 并记日志。链路标识未确认时不降级，保持 `unbound`。
    - 已知局限：`link-only` 分不出同一链路下被换过的同型号板子，换板由用户告知。
  - `uid_quality=none`：不生成 `read_uid`（登记了 `read_uid` 的 verify 直接报错），不走 `--bind-identity`、不复读。状态迁移：`--create` 后合同为 `unbound`；`--confirm-link` 或 `--set-bench` 任一条命令执行后，若同时满足“`link_confirmed`（`link_confirm_mode` 为 `id` 或 `single`）+ 台架已登记且执行器/输出已关闭（功率级可上电）”，立即把 `identity_level` 置为 `link-only`（记 `identity_reason=uid_quality_none`）；重复调用幂等。若台架登记为 `actuators on`（执行器/输出未关闭），不迁移，保持 `unbound`，并提示先关闭执行器/输出并登记；之后改回断电再触发迁移。`uid_quality=none` 下 `--bind-identity`、`--rebind` 明确拒绝。`link-only` 后按 4.3 放行台架动作，无 UID 复读。若之后想改用 UID，必须回设计改 `safety.target.uid_quality` 并重新批准。
  - 链路变更：再次 `--confirm-link` 得到的 (`link_id`, `link_confirm_mode`) 与合同已记录的不同，视为换链路。换链路前台架必须已登记为执行器/输出已关闭（否则拒绝）；变更判定按 `(link_id, link_confirm_mode)` 比较，变更后清空 `uid_checked_session`：`unique/weak` 下把 `identity_level` 重置为 `unbound`、清空 `target_uid`，需重新 `--bind-identity`（已 `bound` 的板换链路按换板处理，记日志）；`none` 下若台架为安全状态则保持/置为 `link-only`，否则 `unbound`。已有 `link_id` 时省略 `--link-id` 等于把链路改成单连接确认，同样按变更处理；不静默保留旧 `link_id` 又标 single。
  - **不可逆动作的授权**：方案阶段已预授权的 `irreversible` 动作（在 `safety` 授权范围里按 `action_id` + 精确参数值列出）直接执行，不再单独问。未预授权的（含用户拒绝在方案期预授权、或执行中途才发现必须做的）按下面办：
    - 执行中途新发现的，AI 先写脚本并在 `verify.json.actions` 登记（标 `hazard: high` 和合法 `irreversible_kind`），这是“高危必须回设计自检”的唯一例外；登记后仍不能执行。没有合法 `irreversible_kind` 的动作不算不可逆，一律回设计自检。
    - `run_tool` 发现 `irreversible` 动作不在预授权范围、也没有有效单次授权时，在动手前那一刻拒绝执行。AI 停下单独问用户：说清烧什么、为什么、不可逆后果是什么。
    - 用户明确同意后，运行 `run_tool --authorize-irreversible`（带 `action_id` 和精确参数值）：`run_tool` 校验该 `action_id` 已在 `verify.json.actions`、带合法 `irreversible_kind`，把这次授权写进合同的 `irreversible_grants` 并重算合同摘要；记录同时包含当时该动作脚本的 sha256，执行时脚本变了该授权作废、重新询问。它不属于 `safety`，不改 `verify.json.safety` 和 `plan.md`，不触发 safety 哈希失效。
    - 单次授权只对应这一个 `action_id` 和这一组精确参数值，用一次就失效；动作开始执行即标已消费，失败或超时后重试要重新询问；参数值或 `action_id` 不符一律拒绝。
    - 用户不同意就记 `blocked-physical:` 并继续做别的。
    - 单次授权只解除“未预授权”这一道拦截，不绕过合同有效性、身份（`unbound`/`identity_hold`）、链路标识、台架、方案状态、safety 数值限值、禁做项、未确认 T 依赖和 `protection_check` 等其余检查。`link-only` 下同样按这条规则办。
- 枚举探针不连接目标板，要覆盖所用工具可能连到的所有适配器；枚举失败时，由用户确认只接了一个探针和一块板，确认后可放行不支持指定标识的工具。`link_mode=direct` 的动作和无 `probe_enum` 的目标（例如 OTA/CAN 链路）不枚举，链路标识由用户确认或从适配器信息得到。
- 未设置即 absent：没有 `verify.json` 或没有登记该动作时，`run_tool` 明确报 absent，不执行任何替代操作。
- 动作执行前后若声明了 `protection_check`，由 `run_tool` 检查；触发则立即调用已登记的 `safe_stop`；`safe_stop` 失败则停止全部硬件动作并要求人工立即断电。
- `--revoke` 标记撤销，阻止后续 `run_tool` 动作，只保留 `safe_stop`（撤销后仍要能停机）。
- 信任模型：防误操作和防篡改留痕，不是对抗性安全边界。

### 4.4 碰板动作范围
- 会改变板子状态、驱动执行器或可能 attach/halt/reset 目标的操作必须走 `run_tool.py` 登记动作。
- 真正只读白名单（列探针、读日志、查询状态等不 attach / 不 halt / 不 reset / 不改时钟的操作）可直接用只读 MCP（仅限 `verify.json.mcp_readonly` 白名单内）或只读命令，不需登记；读寄存器/内存若需 attach 或 halt 会改变目标运行状态、不算只读，必须走 `run_tool` 登记动作（unbound 阶段除 `read_uid`（`uid_quality=none` 时无）和链路标识确认外不放行）。
- 设计阶段只允许上述真正只读查询，且仅在用户已说明台架安全时。
- AI 需要新动作时自己写脚本并在 `verify.json` 登记：低危立即生效并记日志；高危必须回设计自检并重新批准（见 4.2 三条路径）；`irreversible` 动作中途发现的例外见 4.3，登记后仍需用户单次授权。
- 编译/静态检查/不碰板的构建不属于碰板动作，不登记。

### 4.5 安全与失败处理
- UID 读取只在执行器/输出已关闭（功率级断电，或拉低 EN 等关闭输出、逻辑保持上电）、不 halt/不复位目标（不停机）状态。
- 调试器 halt 时 PWM 仍保持占空比，halt 不能当作安全停机。
- `safe_stop`：每个带执行器的 target 在安全包络里登记一个 `safe_stop` 动作（PWM 0、关闭输出、关栅极驱动、复位到输出安全态等）；保护证据来源（fault 标志、日志、电流/采样）写进验证计划。保护触发时调用已登记且验证过的 `safe_stop`；没有 `safe_stop` 就停止一切硬件动作并明确要求人立即断电；禁止用 halt 代替停机；记录证据、通知用户。
- **触发检测最小机制**：`verify.json` 每个 action 可声明 `protection_check`（命令/证据字段）；`run_tool` 在动作前后检查，触发则立即调用已登记 `safe_stop`；未声明检查的动作，由 AI 在下一步前按验证计划检查；`safe_stop` 失败则停止全部硬件动作并要求人工立即断电。`software` target 动作一般不声明 `protection_check`；若声明且触发，则停止本机动作并记录。补故障注入测试。
- base-gate：进入下一步前必须满足的前置基线门（例如编译通过 + 基础自检通过）。
- 同一失败签名（含代码/配置/构建哈希）不重试第二次；用户确认硬件已修复后可手动放行重试一次。
- 物理阻塞记 `blocked-physical:` 后继续或攒批上台架；软件卡死记 `downgraded:`（降级交付/降级结论，写进汇报与验收报告）。
- 内联重写 `worker.md`：面向交付非 PR；板子安全优先；项目 Git 规范优先、插件默认兜底；保护触发即真实故障。
- `log.py`；`check_diff_guard.py` 只对代码改动做警告（不再监控授权文件，合同摘要与 safety 哈希已覆盖）；`check_contract.py` 结构校验 + 批准前“未决问题”为空校验 + 引用警告（`[硬门禁]` 需 `file:line` 或手册页码，`[观测]` 仅观测）。
- 协议单一可编译源 + ≥3 帧黄金字节向量 + 上位机无硬件 headless 自测。
- 范围说明：嵌入式 Linux/Android 的烧录/擦除（dd、adb/fastboot 等）第一阶段通过 `verify-<target>` 的自定义 `run_tool` 动作支持，守卫内置最小规则（见第 5 节 Hooks）；不作为独立子流程。

### 4.6 实现与方案不符（re-plan）
停下 → 写 `changes.md` → 低风险实现细节记录后继续；影响安全包络/验收标准/架构/接口 → 状态回到 `drafting`/`awaiting-user`，旧合同 revoked 并归档，回设计自检并重新批准，批准后生成新合同。

### 4.7 验收阶段
- `embedded-mode` 全部任务完成后按这个顺序收尾：仍在 `executing` 时 Read `deliver-for-acceptance` playbook，跑完能自动跑的验收项 → 写 `.agents/plans/<slug>/acceptance.md`（列清待人工硬件项、未覆盖项、已知缺陷）→ 写 `state.json` status=acceptance-pending，与 `acceptance.md` 一起提交（门禁点）。此后 `hardware` target 的合同保持 active，但 `run_tool` 只允许 `safe_stop`、只读动作和身份复读；`software` target 无合同限制。
- 用户做最终验收：通过 → 主代理写 `state.json` status=accepted；不通过要求返工 → `acceptance-pending → executing`（记录意见；safety 未变无需重新授权）；放弃 → `acceptance-pending → abandoned`。`accepted`/`abandoned` 写入时合同从 active 归档到 archive。
- 合入 dev / 推送 / 打标签由用户决定，AI 不执行。

## 5. Claude Code 实现细节

- 命令 `/embstack:<名>` 只给用户；主代理 Read 绝对路径加载技能。
- 子代理 `embstack:embedded-agent`（实施，frontmatter `model: inherit`，不读整份 SKILL.md）；只读评审（`interrogate`/`arena` 的对抗者与交叉裁判）用 `general-purpose` 加只读 brief，不设专用评审角色。
- 角色模型/effort 从 `~/.claude/rules/embstack.md` 读取（`inherit` 表示省略 model；只用 Agent schema 允许值；effort 只在 schema 提供时写）：实施子代理、调研子代理、方案与判断。
- 脚本只用 Python 标准库，Windows/Linux 兼容。
- 项目规范目录 `.agents/`：`.agents/plans/<slug>/`、`.agents/contracts/active|archive`、`.agents/evidence/`、`.agents/local/`、`.agents/skills/verify-<target>/`（含 `features/` 卡片）；`.claude/skills/verify-<target>/SKILL.md` 为指针。
- `.agents/.gitignore`（提交，由 setup、设计 skill 或批准流程/embedded-mode 进入时创建/维护）：`/contracts/`、`/evidence/`、`/local/`、`/plans/*/drafts/`、`/plans/*/research/`、`/plans/*/preview/`、`/plans/*/changes.md`（前导 `/` 只匹配 `.agents/` 根下，避免误忽略 verify 技能下的同名子目录）。写合同前用 `git check-ignore` 校验。
- 提交/忽略矩阵：
  - 提交：`.agents/plans/<slug>/plan.md`、`state.json`、`acceptance.md`；`.agents/skills/verify-<target>/`（SKILL.md、verify.json、scripts、features/）；`.claude/skills/verify-<target>/SKILL.md`（指针）；`.agents/.gitignore`。
  - 忽略：`.agents/plans/<slug>/` 下 `drafts/`、`research/`、`preview/`、`changes.md`；`.agents/contracts/`、`.agents/evidence/`、`.agents/local/`（含设计期原型）。
- Git 硬规则（来自用户全局规则，项目规范不可覆盖）：不直接提交/推送到 main、不写 AI 署名/Co-Authored-By。
- 可被项目规范覆盖的默认：其余全部（分支命名、merge 不 rebase、任务分支从 dev 切出等；无 dev 时从当前默认分支切出）。
- 批准前分支检查见 3.2 第 9 步。
- Hooks：
  - **作用域统一**：项目标记 = 存在 `.agents/plans/`、`.agents/skills/verify-*` 或 `.agents/contracts/` 之一；embstack 会话标记 = embedded-mode / design-* 进入时写本会话自己的 `.agents/local/sessions/<session_id>.json`（项目根 + 当前方案 slug，slug 确定或切换时更新），每个会话一份，互不覆盖；Bash 守卫与 MCP 守卫共用同一判定：项目标记存在且（会话标记匹配当前会话或子会话，或环境无会话 id 时按项目标记）。非 embstack 项目/会话不拦截。hook 从 stdin JSON 取 `session_id`。
  - **PreToolUse 守卫 `guard.sh`**：依次找 python3 / py -3 / python；找不到解释器时，若原始命令匹配已知烧录/调试工具族则拒绝，否则放行并警告；解析或运行错误时，仅当原始命令疑似工具族才 fail-closed（退出码 2），否则放行并警告。解析范围：直接命令 + 常见包装器（分隔符、嵌套 shell、xargs、完整路径、`python -m`/`-c`、make flash、powershell -Command、cmd /c、.bat/.cmd）+ 已知工具族 + 脚本浅层扫描；不保证拦截任意间接调用，文档写明防误操作非安全边界。只放行哈希匹配（`verify.json.tool_sha256`）的 `<项目根>/.agents/skills/verify-*/scripts/run_tool.py`，以及插件目录里那份 `run_tool.py` 的合同子命令（见 4.1）；`--version`/`--help` 与真正只读命令放行。
  - **dd/adb/fastboot 子命令规则**：`adb devices`/`logcat`/`get-state` 放行，`adb shell`/`sideload`/`push`/`reboot`/`install` 需 run_tool；`fastboot devices`/`getvar` 放行，`fastboot flash`/`erase`/`reboot` 拦截；`dd` 解析 `of=` 参数：指向任何块设备/设备路径（Linux `/dev/*`、Windows `\\.\PhysicalDrive*`、`\\.\*` 等）一律拦截（目标块设备走 run_tool，其他块设备拦截并警告）；`of=` 不指向设备路径（含尚不存在的普通文件目标）时放行；无 `of=` 视为写 stdout，放行。
  - **MCP**：同一作用域；拦截会改变探针或板子状态的工具名（flash | erase | write_memory | load_image | load_bootloader | reset | start_gdb_server | mfg_clear | device_create | device_delete | mfg_set | rom_config | otp.*program | openocd_flash | openocd_start_gdb_server 等）；只读工具只放行 `verify.json.mcp_readonly` 白名单内的（或项目无 verify 技能时的固定只读清单 device_list | device_discover | mfg_doctor | mfg_get | rom_query_rte | rom_verify_checksum）；未知工具名含变更类关键词则拦截，否则放行。
  - **SessionStart（matcher `compact`，`compact_reminder.py`）**：只在会话标记匹配当前会话时注入提示，普通聊天不注入（官方文档：SessionStart 的 stdout 会加入 Claude 上下文）。提示内容：先重读会话标记里那份方案的 `plan.md` 与 `state.json`，再按绝对路径重读正在用的技能文件，因为经 Read 加载的技能正文压缩后不会自动回来。`drafting`/`awaiting-user` 重读对应的 `design-*` 与 `design-common.md`；`approved`/`executing`/`acceptance-pending` 重读 `embedded-mode/SKILL.md`。实施时先实测压缩后 `session_id` 是否不变。
  - 不设全局会话指针文件，只用项目内 `.agents/local/sessions/`。

## 6. setup-embstack

- 环境检查（Python、Git、bash/Git Bash；缺 Python 时明确要求安装，因为守卫和 `run_tool` 依赖它）。
- 子代理模型路由（schema 允许值或继承省略；大/中/小预算；中转站映射提醒）；其余可配置项参考 pstack 的 setup 做法（独立配置文件、可重复运行、差分预览）。
- 协作规范模板（通用规范 + 个性化章节，个性化从现有 CLAUDE.md 预填，用户确认后写入；含回复语言跟随用户、中文说人话、术语对照、编号问题格式（默认纯文本，仅用户明确要求时用 `AskUserQuestion`）、`downgraded:`、weak、链路标识与 `link-only`（原 probe-only）的定义）。角色行只含实施子代理、调研子代理、方案与判断。
- 落点：写独立文件 `~/.claude/rules/embstack.md`（Claude Code 官方全局规则目录，每个新会话自动加载；pstack 的 Claude Code 适配同样写 `~/.claude/rules/pstack-models.md`）。setup 自己的内容只写这个规则文件，不往 `CLAUDE.md` 写入或做块替换；只有下面的“冲突处理”经用户单次授权后才改冲突处。若用户设置了 `CLAUDE_CONFIG_DIR`，规则目录、插件清单和会话记录都改从该目录取（官方文档规定）。
- 方案阶段可自动写入的文件清单：提供默认模板，用户可增删，写入同一个规则文件（内容见 3.7）。
- 冲突处理：遇到已有的全局规则或设置文件（`~/.claude/rules/`、`CLAUDE.md`、`settings.json` 等）与 setup 写入内容或文件清单冲突时，逐项说明冲突与差异（如 `CLAUDE.md` 的“未同意前不改文件”与文件清单冲突），询问用户意见：用户自行修改，或单次授权 AI 修改。未获授权前不允许修改这些文件。
  - 单次授权只对展示过的那份差异、那几个文件有效，用一次就失效；重跑 setup、差异有变化、回退都要重新授权。
  - 改之前先备份到 `~/.claude/embstack-backup/`（不放在 `rules/` 下，否则备份会被当成规则加载），并记录改了什么；`--remove` 时告诉用户哪些改动可以回退。
  - `settings.json` 只做 JSON 合并，不整份覆盖。
- 可选项（不算冲突，用户同意才加）：在 `settings.json` 放行方案目录写入，省去手动权限模式下的逐次确认；自动接受编辑的权限模式下不需要。写用户设置用 `Edit(.agents/plans/**)`，只在从项目根启动会话时生效；写项目设置用 `Edit(/.agents/plans/**)`。这条放行是常驻的，不限方案阶段；不放行 `.agents/local/`，里面有合同摘要和动作锁。
- 流程：与现有规则/CLAUDE.md/settings 冲突说明（逐项给出差异；用户自行修改或单次授权 AI 修改，未授权不修改）→ `preview`（dry-run diff + 备份，不改目标文件）→ 按 2.5 把将写入的规则全文、完整 diff 与逐项差异写到 `.agents/local/drafts/setup/`，把绝对路径、摘要和重点段告诉用户 → 明确授权 → `apply` 原子覆盖写入 `embstack.md`（带版本标记、无 frontmatter；覆盖写入只用于这个文件）→ 提示开新会话 → 可选推荐 `create-verification-skill`。用户要求修改后重新 `preview` 产生新的 `plan_id`。`--remove` 单独运行，直接删除 `embstack.md`。`setup_rules.py` 的写入子命令名为 `apply`（`commit` 保留为兼容别名，文档里不再用 `commit` 以免被误认为 git commit）。

## 7. automate-me

- 生成并列个人入口 `~/.claude/skills/<handle>-mode/`（或项目级）。
- 生成时复制 `resolve_plugin_root.py`。
- 运行时从 installed_plugins.json 取 installPath（找不到按缓存目录 glob），Read 插件里的 embedded-mode SKILL.md 并遵循，叠加个性化覆盖；插件缺失停下给指引。
- 个性化从 Claude Code 会话记录 `~/.claude/projects/<slug>/<session>.jsonl` 挖掘；可覆盖项示例：沟通语言、是否允许 AI 自动触发技能（覆盖 `disable-model-invocation`）、模型路由与 effort；提问默认纯文本编号问题，仅用户明确要求时用 AskUserQuestion；不建 worktree、不建 PR。

## 8. 测试

- unittest：
  - 守卫：作用域统一（项目标记 + 会话标记 + 子会话）、第二个会话进入后第一个会话仍被拦截、拦截族、嵌套 shell、powershell/cmd、只放行哈希匹配 run_tool.py、只读放行、dd/adb/fastboot 子命令规则（`dd of=/dev/sdb` 被拦、`dd of=/dev/sda` 被拦并警告、`dd of=./x.img` 放行、无 `of=` 放行）、缺解释器对工具族 fail-closed / 其它放行警告、解析错误疑似才 fail-closed、MCP 作用域与 `mcp_readonly` 白名单匹配（变更类工具名拦截优先于白名单）。
  - run_tool.py：无合同、合同 revoked、unbound 两阶段放行/拒绝矩阵、UID 不可用或 weak 时降级 `link-only` 并放行合同内动作、`link_fail` 不降级、链路标识未确认不降级、已 `bound` 后读不到不降级、UID 不匹配拒绝、safety 哈希变更整个合同失效、规范化 JSON 哈希稳定、低危动作新增不影响授权、低危脚本哈希不符拒绝、按 touches/effects 误标高危被拒（含 attach）、高危动作新增走三条路径、链路标识 `link_id` 不匹配/变更后清 `uid_checked_session` 与身份重置、`link_mode=direct` 不枚举探针且 safe_stop 走 CAN 可用、`read_uid_evidence` 按应用层证据校验且 `unavailable` 触发 `link-only`、会话不匹配与子会话、无会话 id 回退/拒绝、锁互斥/续期/过期接管、tool_sha256 不匹配硬阻断、protocol_sha256 警告、合同摘要篡改失效、合同只能经受控子命令修改且修改后摘要同步重算、`depends_on` 未确认 T 拒绝、`software` target 跳过合同/动作锁且能跑通闭环、blocked-physical 继续、探针枚举失败人工确认、未设置 absent、`--revoke`、`--set-bench`、`--bind-identity`、`--confirm-link`/`--link-id`（含 `--confirm-probe`/`--probe-sn` 兼容别名，插件副本同样接受 `--confirm-link`）、`--log-low-hazard`、safe_stop 触发与无 safe_stop 时停止并要求断电（direct/probe 两种链路、合同缺失/撤销/归档、`single` 模式）、protection_check 故障注入；`uid_quality=none` 迁移（confirm 与 set-bench 任意顺序、幂等、power on 不迁移、`--bind-identity`/`--rebind` 被拒、登记 read_uid 被拒）。
  - setup：写 `~/.claude/rules/embstack.md`（首次创建、覆盖、备份、diff、幂等、`--remove` 删除、无 frontmatter、`apply` 与 `commit` 别名等价）；冲突处理（未授权不改 `CLAUDE.md`/`settings.json`；授权后只改被授权的差异，差异变化后旧授权失效；`settings.json` 合并后原有条目不丢；备份不落在 `rules/` 下）；`CLAUDE_CONFIG_DIR` 生效时落点跟随；方案阶段可写文件清单模板可增删并写入规则文件。
  - 方案阶段（v21）：`check_contract.py` 在“未决问题”非空时拒绝批准；`compact_reminder.py` 只对会话标记匹配的会话注入，并按方案状态给出正确的重读文件；`static_check.py` 反例：`design-reviewer`、`评审子代理`、`评审结论摘要`、`review.md` 不出现在插件正文与规则模板；`.agents/.gitignore` 不含 `/plans/*/review.md`；`plan.md` 栏目含“方案比较与自检”模板说明。
  - `safe_stop` 可用性：合同缺失、归档、撤销、失效，unbound 的新合同，`link_mode=direct` 传合同 `link_id`/空值不枚举、`probe` 且 `supports_probe_sn=true` 传记录标识/无标识时枚举单探针可用/零个或多个报错断电、`probe` 且 `supports_probe_sn=false` 枚举单探针与记录不一致仍停机并提示/多个报错断电、active 合同为 `single` 且归档合同有 `link_id` 时传空不取归档旧 ID、active 缺失时回退最近归档 `link_id`、`identity_hold`，会话不匹配，验收状态，残留锁，锁被运行中的动作占用，每种情况都按 4.3 执行；占用者是 `irreversible` 动作时不强行终止；`run_tool.py` 哈希不匹配时拒绝并要求断电。
  - 插件目录的 `run_tool.py`：没有 `verify-<target>` 时能创建、撤销、归档合同，执行板级动作被拒。
  - 方案状态限制：`acceptance-pending` 下烧录/驱动被拒，只读和身份复读放行；返工回 `executing` 后恢复。
  - 草稿先展示：setup 的 `preview` 后、create 阶段一、maintain 提出 safety 变更时，草稿文件存在且内容包含完整规则/安全包络/diff；用 `AskUserQuestion` 时的问题文本引用的草稿与文件一致；草稿确认后保留在 `.agents/local/drafts/`；`.agents/local/drafts/` 跨阶段可写且不被 `.gitignore` 提交。
  - 不可逆动作：方案阶段预授权的 `irreversible` 动作按参数值匹配后直接执行，值不符被拒；未预授权的在动手前拒绝，AI 停下询问，同意后经 `--authorize-irreversible` 记入合同再执行，不同意记 `blocked-physical:` 并继续；单次授权写入前后 safety 哈希不变、合同保持有效；只可用一次，第二次被拒；换参数值或换 `action_id` 被拒；动作开始即标已消费，失败或超时后重试被拒、须重新询问；换参数值、换 `action_id` 或动作脚本 sha256 变化均被拒；`--authorize-irreversible` 对未登记动作或无合法 `irreversible_kind` 的动作拒绝；单次授权不绕过 `unbound`、`identity_hold`、`acceptance-pending`、合同失效或撤销、safety 数值限值、禁做项、未确认 T 依赖和 `protection_check`；中途新登记的 `irreversible` 动作登记后、授权前被拒，授权后可执行；用户拒绝预授权、只登记进白名单的方案可正常批准；`link-only` 下同规则。
  - 身份与降级补充：`read_uid` 超时、乱输出、缺连接证据都按 `link_fail`；`link-only` 下超限值和依赖未确认 T 的动作仍拒绝；`identity_hold` 下只放行 `safe_stop`、只读和身份复读，复读一致自动解除；`--rebind` 三种结果；本会话首个改变状态的动作前自动复读、`--set-bench` 后重新复读、复读 `link_fail` 拒绝该次动作、功率级上电且输出未关闭时跳过并记日志，功率级上电但输出已关闭时正常复读；`link-only` 升级为 `bound`；多探针且工具不支持指定标识时拒绝；无 SN 的链路按用户确认放行；`uid_quality=none` 时不生成/不要求 `read_uid`，`--confirm-link` + 断电台架登记后直接 `link-only`，无 UID 复读，超限值和依赖未确认 T 的动作仍拒绝；无 `probe_enum` 时不做探针枚举直接跑（如 OTA/CAN 链路）；缺 `target.uid_quality` 拒绝批准；没有 `verify-<target>` 时能创建合同。
  - 设计状态机与交接：drafting/awaiting-user 续做、approved/executing 无合同（硬件暂停、软件继续）、哈希不匹配启动即停、多 approved/acceptance-pending 方案选择/新建任务、新会话进入 acceptance-pending 走验收流程、同 target 旧计划待验收时批准前提示、CRLF 哈希稳定、acceptance-pending 写入（state.json 与 acceptance.md 一起提交）、返工 acceptance-pending→executing、approved/executing 中途放弃→abandoned、accepted 写入与归档时机、re-plan 回设计。
  - Git：dirty 检查只排除 3.2 第 9 步列出的文件（不排除整个 plan 目录）、有其他未批准方案时不挡住本方案批准、追加路径里的文件单独列出、干净仓库首次设计后批准 dirty 检查通过且 `.agents/.gitignore` 被提交、`.agents/.gitignore` 前导 `/` 不误忽略 verify 子目录、`git check-ignore`、非 git 降级、upstream 冻结、有/无 dev 分支规则。
  - automate-me 生成入口与插件根解析；create/maintain verify（旧 schema 迁移、`.cursor/skills` 迁移、features 卡片与验收标准映射、safety 与 plan 一致性、标准动作生成与差集报告、`target_kind` 判定）；check_diff_guard / check_contract；Windows 路径与命令。
- 静态校验器带反例：清单、frontmatter、链接、残留字符串（pstack-models、agent-transcripts、`~/.cursor/projects`、`\.cursor`、`\bPR\b` 等词边界正则、poteto、裸技能名、disable-model-invocation 矩阵、skill 变量与 allowed-tools 禁用）、design-common 共享引用、state.json / plan 目录结构、schema 校验。
- 会话审计（模型行为，单元测试测不了，靠端到端会话和读会话历史检查）：首轮答复后建 `plan.md`/`state.json`、拍板或否决当轮写入、调研和实验后先写文件、汇报前文件最新、降级时告知用户一次。
- 干净配置端到端安装与 hook 集成测试（CLI 不可用走降级）。
- 无板环路覆盖：设计 → 批准 → 同会话交接 → 假探针 → 验收；纯上位机（`software` target）设计 → 批准 → 闭环执行 → 验收。
- Linux 侧没有环境就明确列为待验证项。

## 9. 实施顺序

1. 复制 pstack v0.15.51 原始基线到 `upstream` 并冻结 → 从 `upstream` 切 `dev` → 所有删除、改名、改造只在 `dev` 上做。
2. 纵向切片：design-assisted / design-wish、design-common、embedded-mode、setup-embstack、log.py / run_tool.py、guard hook、create-verification-skill、schema。
3. 无板环路：假探针 + 编译 + 静态闭环 + 设计到验收全链路。
4. 分批语义改造其余技能/playbook（含 automate-me、maintain-verification-skill、deliver-for-acceptance）。
5. 全量测试 + 静态校验。
6. 交用户在新会话真实板测试，之后读会话历史审计。

## 10. 用户参与清单

- 安装：`/plugin marketplace add <仓库路径>`、`/plugin install embstack@<marketplace>`。
- 运行 `/embstack:setup-embstack`（讨论并授权写 `~/.claude/rules/embstack.md`）。
- 用户自己改掉 `~/.claude/CLAUDE.md` 里与方案阶段可写清单冲突的内容（用户已说明会自行处理）。
- 准备目标板（功率级/执行器断电）、J-Link 探针、最小真实项目。
- 新会话测试完整闭环后让助手读会话历史审计。

## 11. 已拍板决定（用户确认）

1. 仓库用 `dev` 日常开发、`main` 只发 release；`upstream` 只存基线。
2. 口头授权一次，整个方案执行期间有效，人离开也有效；不做 TTL / renew-auth / 逐动作 human_present。
3. 只有会改变板子状态或驱动执行器的动作必须走 `run_tool.py` 登记；真正只读查询可直接用工具或只读 MCP。
4. 授权只绑定 `safety`（高危白名单 + 数值限值 + 禁做项 + 授权范围）+ 链路标识 `link_id` + 板 UID（读不到或 `uid_quality=none` 时见第 15、20 条；换同型号板子口头确认后重新绑定）+ 台架状态；低危动作新增不影响授权；safety 变化则整份合同失效。
5. Git：项目规范优先，插件默认只兜底。
6. 两个设计 skill：`design-assisted`、`design-wish`，共用公共流程；支持手动调用；大/小任务 AI 先判断，难判断并进首轮问题；两种模式用户可改判；判定不含硬件风险。
7. 方案文件放 `.agents/plans/` 并提交仓库；调研报告、草案、预览本地不提交；执行授权合同放 `.agents/contracts/active/` 本地不提交。
8. 设计阶段定下验收标准和验证计划；没有 `verify-<target>` 时留到执行阶段由主流程调用 `create-verification-skill` 创建；保留 `features/` 卡片。
9. 口头汇报是完整方案的精简版，必须完整不碎片化，并补上要点/取舍/风险/硬件/验收/实验与比较证据及完整方案路径；第一次完整汇报前先执行 `in-your-own-words`。
10. 用户批准后设计 skill 直接交接 `embedded-mode` 同会话执行，主代理统筹指挥子代理。
11. 调研范围含本地项目/SDK/资料，所有调研产出 `.md` 报告；调研强度：小任务 1 个浅调研子代理、中等及以上默认 2 个并行（网上 + 本地）、更重或超过 2 个前先报数量/范围/成本；用户明确要求简单则 1 个，要求详细/深度则允许 3 个及以上。
12. 授权记录放本地不提交；批准后同会话交接。
13. 一份 `plan.md` 对应一个验证目标（一份 `verify-<target>`）；“多板”指不同种类板/目标，同型号多块实体板共用一个 `verify-<target>`；需要多板联合或混合类型的任务拆成多个计划。
14. setup 的全局规则落点写 `~/.claude/rules/embstack.md`（Claude Code 官方全局规则目录，每个新会话自动加载；与 pstack 的 `~/.claude/rules/pstack-models.md` 同款做法，便于频繁修改）；setup 自己的内容不写进 `CLAUDE.md`，遇到冲突按第 17 条处理。
15. 板子读不到 UID 时允许降级继续：告知用户后以“链路标识 + 台架状态”作身份依据，不暂停硬件闭环（v18 起 `link-only`，细则见 4.3）。
16. 方案阶段可自动写入的文件清单写入全局规则文件（setup 提供默认模板、用户可增删），并规定必须落盘的时机；只对通过插件进入的方案阶段生效。
17. setup 遇到既有全局规则或设置文件（`~/.claude/rules/`、`CLAUDE.md`、`settings.json` 等）冲突时，询问用户：用户自行修改，或用户单次授权 AI 修改；未获授权前不修改。
18. 不可逆动作（OTP、熔丝、读保护）：方案阶段已确定要做的列进一次性预授权范围（写清项目、精确参数值、原因），批准即授权，闭环里不再单独问；用户明确拒绝在方案期预授权的，以及执行中途才发现必须做的，动手前停下单独问用户（说清做什么、为什么、不可逆后果），明确同意后经 `--authorize-irreversible` 生成单次授权再执行，不同意记 `blocked-physical:` 并继续做别的。单次授权记录在合同里，不进 `safety`、不触发 safety 哈希失效；中途新发现的动作先登记进 `verify.json.actions`。
19. 需要用户确认的草稿必须先让用户看到：完整草稿写到项目根下 `.agents/local/drafts/<主题>.md`（跨技能跨阶段可写的固定辅助目录）并在对话里给出绝对路径与摘要后再问确认；内容很短可同时贴对话；`preview` 的完整 diff 不得只给摘要；草稿确认后保留。
20. 身份机制按目标声明的能力走（不假定调试探针或可读 UID）：`target.uid_quality` 取值 `unique | weak | none`；`none` 时不生成 `read_uid`、跳过 UID 绑定，确认链路标识并登记断电台架后进入 `link-only`；`read_uid` 的读取渠道不限调试口，证据字段由 `verify.json.read_uid_evidence` 按渠道声明；链路标识可为探针 SN、适配器序列号/VID:PID、串口名、主机地址等，无稳定标识时用户确认单连接；`probe_enum` 只在调试探针类链路可选，动作用 `link_mode: probe | direct` 决定是否走探针枚举；`probe-only` 更名为 `link-only`，动作锁按 target 互斥；合同字段 `link_id` + `link_confirm_mode`（派生 `link_confirmed`）；`--confirm-link`/`--link-id` 为规范命令（插件副本也接受），旧名作别名；链路变更清 UID 复读并重置身份。
21. `setup_rules.py` 写入子命令改名 `apply`（保留 `commit` 兼容别名）；create-verification-skill 生成的 `golden_smoke.py` 查插件根要走 `resolve_plugin_root.py` 或兼容多层缓存目录，不再写死单层 glob。
22. 方案阶段去掉独立评审子代理：质量靠问清楚、查实证（事实出处分级）、一次性原型（条件触发、不强制数量、主机侧、不碰板、不改生产源码与构建配置，放 `.agents/local/<slug>/prototype/<topic>/`）、方案比较（plan.md 一行式对照），加主代理自检清单（落 plan.md“方案比较与自检”小节，轻量，只写缺口）；汇报 checklist 用“做了哪些实验/比较与证据”取代“评审改了什么”。
23. 提问默认直接在对话正文输出编号问题与选项，不主动用 `AskUserQuestion` 弹窗；只有用户明确要求时才用弹窗。
24. 版本号规则 `0.x.y`：较大框架/流程/架构改动 x+1 且 y 置零，小更新 y+1；最前面大版本号只有用户能改；AI 在 `dev` 提交时按规则同步改三份 `plugin.json`（Claude Code、Antigravity、Codex）与 `marketplace.json`。本次改动升 `0.2.0`。
25. 多 harness 采用“一个插件目录、一套内容、每个 harness 一层薄壳”，不分叉；先做 Antigravity App，Codex 后加（v22）。
26. Antigravity 的子代理按对照表调度，不做统一调度器；跨厂商模型走插件自带的 `cli-dispatch` 精简版（v22，v23 改为随插件分发）。
27. Codex 的全局规则写进 `~/.codex/AGENTS.md` 里带起止标记的一段，`--remove` 只删这一段；实施子代理注册成角色文件 `~/.codex/agents/embstack-embedded-agent.toml`，不改 `config.toml`；59 个技能都关掉模型自行触发（v24）。
28. setup 的环境检查和 `embedded-mode`、`design-*` 的启动检查由 `scripts/preflight.py` 一次做完，三端共用；另加守卫自测命令 `embstack-guard-selftest`，在 setup 和 `embedded-mode` 启动时各跑一次（v25）。

## 12. 多 harness 结构与 Antigravity、Codex 适配（v22，v24 加 Codex）

harness 指运行插件的宿主工具：Claude Code、Antigravity、Codex。

### 12.1 原则

- 一个插件目录、一套内容，每个 harness 只加一层薄壳。不分叉、不加构建步骤，直接从仓库目录安装。
- 共用：`skills/` 正文、`references/`、`scripts/`、`docs/schemas/`、`.agents/` 数据格式、守卫的判定逻辑。
- 各写一份：清单、hook 注册与协议适配、子代理定义的头部、`docs/harness/<harness>.md` 对照表、全局规则落点。
- 子代理调度不做统一调度器。技能只写角色，对照表写明该角色在本 harness 里怎么派。

| | Claude Code | Antigravity | Codex |
| --- | --- | --- | --- |
| 清单 | `.claude-plugin/plugin.json` | `.antigravity-plugin/plugin.json` | `.codex-plugin/plugin.json` |
| hook 注册 | `hooks/hooks.json` | 插件根 `hooks.json`（只认这个位置） | `harness/codex/hooks.json`（由清单 `hooks` 字段指定） |
| 守卫入口 | `hooks/guard.sh` | `hooks/guard_antigravity.py` | `hooks/guard_codex.py` |
| 子代理定义 | `harness/claude-code/agents/`（由清单 `agents` 字段指定） | `agents/`（只认这个位置） | setup 生成到 `~/.codex/agents/`（插件不能自带） |
| 全局规则 | `~/.claude/rules/embstack.md` | `~/.gemini/config/rules/embstack.md`，头部 `trigger: always_on` | `~/.codex/AGENTS.md` 里带标记的一段 |
| 会话 ID | `CLAUDE_CODE_SESSION_ID` | `ANTIGRAVITY_ROOT_CONVERSATION_ID` | `CODEX_SESSION_ID` |
| 禁止模型自行触发技能 | `disable-model-invocation` | `disable-model-invocation` | 每个技能的 `agents/openai.yaml` |

### 12.2 实测事实（2026-12-26，`agy` 1.6.2 与 1.6.4，Windows，临时项目）

- 插件 hook 会执行；工作目录是插件根；字段是 `toolCall.name`、`toolCall.args.CommandLine`。
- 退出码 0 加 `{"decision":"deny"}` 能拦住；退出码 2 **照常执行**。原守卫直接搬过去等于没有守卫。
- MCP 调用的工具名统一是 `call_mcp_tool`，真实名字在 `args.ServerName`、`args.ToolName`。
- 子代理里的命令也过插件 hook，`rootConversationId` 是主会话 ID；命令环境里有 `ANTIGRAVITY_ROOT_CONVERSATION_ID`。
- 命令跑在 PowerShell 里。按 Bash 解析会漏掉 `& "x.exe"`、`Start-Process`、`iex`、`$a = x`、`if (..) { x }`。
- 子代理定义不写 `tools` 时没有执行命令和写文件的工具；`tools` 里写 `call_mcp_tool` 时子代理无法启动（`not found in registry`），不写反而能用 MCP。
- `disable-model-invocation: true` 有效；`/embstack:<名>` 可用；`$ARGUMENTS` 会替换；模型知道 SKILL.md 的绝对路径。
- 从一个 harness 里启动另一个时，两边的会话变量会同时存在。
- Claude Code 清单写了 `agents` 后，不再加载默认的 `agents/`（2.1.358 实测）。
- 没实测：App。App 与 CLI 的 hook 文档相同，但要用户在 App 里确认一次。

### 12.3 守卫

- `guard_debug_tools.py` 保留判定核心，新增 `evaluate_command(command, root, cwd, shell)` 和 PowerShell 解析 `scan_powershell`。`shell=powershell` 时 Bash 与 PowerShell 两种解析任一拒绝就拒绝。
- PowerShell 解析只判断“命令位置”上的程序，不对整段文本做关键字匹配，所以 `Get-Content openocd.log`、`git commit -m "...openocd..."` 放行。例外：`& $变量` 这类看不出目标的动态调用，整段文本出现烧录工具名就拒绝。
- `guard_antigravity.py` 只做协议转换，任何情况都退出码 0。内部出错时，原始命令像烧录工具就输出 deny，否则放行，和 `guard.sh` 的回退规则一致。
- MCP 名字先把非字母数字换成 `_` 再判定（`openocd.flash` → `openocd_flash`）；`mcp_readonly` 按短名匹配，因为两端的服务器前缀不同。
- 作用域规则不变。会话候选为 `rootConversationId`、`conversationId` 和环境里的会话变量，任一匹配会话标记就生效。
- Claude Code 的 `PowerShell` 工具原来不在匹配范围，一并补上。
- 已知限制：没有 Python 时 Antigravity 会放行，由 setup 强制检查；`run_workflow` 脚本和向已有终端写输入不经过守卫。真板保护的主防线仍是 `run_tool.py` 的合同与哈希。

### 12.4 会话、插件根、规则

- `run_tool.py`：环境里有多个会话变量时，优先选在本项目有会话标记的那个，都没有时按 Claude Code、Antigravity 的顺序取。
- `resolve_plugin_root.py`：脚本自己就在 embstack 插件目录里时，直接返回该目录，避免 Antigravity 里解析到 Claude Code 的旧缓存。复制到别处的副本再按当前 harness 查安装目录。
- `setup_rules.py` 增加 `--harness claude-code | antigravity`，默认 `claude-code`。Antigravity 由脚本加 `trigger: always_on` 头部，不写 `settings.json`，超过 24,000 字节时警告（会被截断）。
- 压缩提醒：Antigravity 没有压缩事件，靠规则文件里的“压缩后恢复”一条，不用每次调模型都触发的 `PreInvocation` 代替。

### 12.5 Antigravity 的子代理

- 默认用原生 `invoke_subagent`，`TypeName: embedded-agent`、`Model: inherit`。它过守卫。
- 需要指定厂商、型号或 effort 时，规则文件的角色行写 `<后端>:<模型>`（后端为 `codex`、`claude`、`agy`），经插件自带的 `cli-dispatch` 派出：`harness/antigravity/cli-dispatch/` 下是精简说明 `SKILL.md` 和原样复制的 `run_cli.py`。原说明里个人网关的模型默认表和 `/pstack:*` 编队说明不带走，模型与 effort 只由角色行决定；说明和 `run_cli.py` 都不设默认模型，缺 `--model` 或 `--effort` 直接报错（v26）；仓库这份是唯一来源，用户本机的技能目录那份删除，全局规则改指插件内路径。对应后端的 CLI 没装或没登录时用 `inherit` 并告诉用户。
- **外部 CLI 子代理不做板级动作**，因为它们不经过 embstack 守卫。它们只写代码、编译、调研、评审；板级动作留给主代理或原生子代理，并且照样只走 `run_tool.py`。

### 12.6 防漂移

`static_check.py` 增加：两份清单存在且各处版本号一致；两份子代理定义正文一致，Antigravity 那份列了 `tools` 且不含 `call_mcp_tool`；根 `hooks.json` 指向的脚本存在；技能正文用到的 harness 专有写法（工具名、路径、环境变量）在每份 harness 对照表里都有对应行。

新增一个 harness 的步骤：加清单、写守卫入口、写子代理定义、写 `docs/harness/<harness>.md`，在 `static_check.py` 的 `HARNESSES` 里登记，再补一组守卫输入样例测试。技能正文不动：正文里不列各 harness 的变量名和落点，一律指向 harness 说明；setup 的差异写在该 harness 说明的“setup 差异”一节（v24）。

### 12.7 验收

- `[硬门禁]` 单元测试、`static_check.py`、`agy plugin validate`、`claude plugin validate` 全部通过。
- `[硬门禁]` 把插件放进临时项目，用 `agy` 端到端跑：烧录命令和烧录类 MCP 被拒，普通命令放行，没有会话标记的项目不受影响。
- `[观测]` 用户在 Antigravity App 里重复一次上面的检查。

### 12.8 Codex 适配（v24）

**实测事实**（2026-12-26，`codex-cli` 0.179.0，守卫与角色在 0.180.0 上复测，Windows，临时 `CODEX_HOME`，没动用户的 `~/.codex`）：

- 仓库现有的 `.claude-plugin/marketplace.json` 可直接用：`codex plugin marketplace add <仓库>`，再 `codex plugin add embstack@embstack`。同时有几份清单时用 `.codex-plugin/plugin.json`；它的 `hooks` 字段会顶替默认的 `hooks/hooks.json`。
- hook 命令在 Windows 上由 PowerShell 执行，`${PLUGIN_ROOT}` 由 Codex 展开，工作目录是会话目录。PowerShell 5.1 不支持 `||`，所以 Windows 命令单独写在 `commandWindows`。
- 命令到 hook 时工具名是 `Bash`，内容却是 PowerShell。原守卫能拦 `openocd ...`，漏掉 `& "openocd" ...` 和 `Start-Process openocd`。烧录类 MCP 能拦。
- **用户没信任过的插件 hook 会被静默跳过**，烧录命令照常执行。信任按哈希记录，插件更新后要重新信任。
- 子代理命令也过 hook，`session_id` 是主会话的。子代理的命令环境里 `CODEX_SESSION_ID` 指向主会话，`CODEX_THREAD_ID` 是它自己的。
- `~/.codex/agents/*.toml` 会被自动发现，不需要改 `config.toml`。派子代理可单独指定 `model`、`reasoning_effort`，前提是 `fork_turns: "none"`。
- `agents/openai.yaml` 写 `allow_implicit_invocation: false` 后，模型的技能列表里看不到该技能，用户用 `$embstack:<名>` 仍能调用，正文完整给到模型，并附绝对路径。
- 上下文压缩后会触发 `SessionStart`（`source: compact`）。
- **默认沙箱（`workspace-write`）里 `.agents/` 只读**，补丁和命令都写不进去。权限配置里把 `.agents` 设为可写后，补丁能写；不提权沙箱里的命令仍被系统拒绝。
- PowerShell 读中文文件要带 `-Encoding utf8`，否则乱码。
- 没实测：App；提权沙箱里命令能否写 `.agents/`（要弹管理员授权框）。

**设计**：

- 守卫：`guard_codex.py` 只做协议转换。Windows 上把 `Bash` 当 PowerShell 判定（两种解析任一拒绝就拒绝）；MCP 按短名匹配白名单；拒绝用标准输出的 `permissionDecision: deny`，全部 ASCII，不受 PowerShell 退出码和代码页影响；内部出错时的回退规则与 Antigravity 相同，正则放进共用的 `guard_fallback.py`。压缩提醒走同一个入口。
- 规则：`setup_rules.py --harness codex` 只增改 `AGENTS.md` 里 `<!-- embstack:begin -->` 到 `<!-- embstack:end -->` 之间的内容，其余原样保留（含换行风格）；标记不成对或文件不是 UTF-8 时拒绝写入。`AGENTS.override.md` 存在时警告，因为 Codex 会改读它。
- 角色文件：由 setup 从 `harness/claude-code/agents/embedded-agent.md` 生成，和规则一起预览、备份、写入、移除。模型和强度不写进角色文件，仍由规则里的角色行决定、派出时传入。
- 沙箱：不替用户改 `config.toml`。说明里写清楚：写 `.agents/` 会请求批准；会话标记没写成功就不进入后续流程，因为守卫靠它生效；`run_tool.py` 要在沙箱外执行，按提示请求批准。想少点批准的用户，可照说明自己加权限配置。

**验收**：

- `[硬门禁]` 单元测试、`static_check.py`、三端安装或校验命令通过。
- `[硬门禁]` 用 `codex exec` 端到端：直接写法、`&` 写法、`Start-Process` 写法的烧录命令和烧录类 MCP 被拒，普通命令放行，没有会话标记的项目不受影响，子代理里同样被拒，角色能按名派出。
- `[观测]` 用户在自己的 Codex 里安装、信任 hook，并跑一次自检。

### 12.9 统一检查脚本与守卫自测（v25）

**为什么**：

- 启动检查原来由 AI 逐条跑命令，会话标记由 AI 手写。标记写错时守卫静默失效，没有任何提示。
- `plan.md` 换行被 Git 转成 CRLF 后，直接算 SHA-256 与记录值不同，会误判“方案被改过”。归一规则写在 `execution.md` 和 `design-common.md`，启动检查那一段没提。
- Codex 里 hook 没信任、信任因更新失效，或任何一端缺 Python 时，守卫不生效且没有提示。
- 守卫只在有 `.agents/plans/`、`.agents/contracts/` 或 `verify-*` 的项目里生效。全新项目刚写完会话标记时三样都没有。

**`scripts/preflight.py`**：只用标准库；`--harness claude-code|antigravity|codex` 必填，由 AI 按手里的工具判断后传入（环境变量可能同时存在，脚本判不准）。输出一份 JSON，`ok`、`problems`、`next` 在最前面；有问题时退出码 1，用法错误 2。

- `setup`：Python、Git、bash（只有 Claude Code 需要）、插件版本、规则文件状态和冲突候选。后两项直接调用 `setup_rules.py` 的函数，不另写一份。只读。
- `start [--slug <slug>]`：建 `.agents/plans/`，补齐 `.agents/.gitignore`；写会话标记，并用守卫自己的匹配函数读回核对；列出所有方案的状态、方案哈希（用 `run_tool.py` 的归一算法）、验证技能和合同是否齐全；按路由规则给出下一步。可以重复运行，保留标记里已有的 `slug` 和 `child_sessions`。
- 不改 `state.json`，不替用户选方案或模式，不判断 plan 模式。没有 Python 时脚本跑不起来，由 AI 先探测并停下让用户安装。

**守卫自测**：AI 直接运行 `embstack-guard-selftest`。守卫见到它一律拒绝，不看项目和会话，拒绝理由里写明本会话是否在保护范围内。命令真的被执行（提示找不到命令），就说明守卫没生效。

- 自测不能放进 `preflight.py`：守卫只检查 AI 直接发出的命令，看不到脚本启动的子进程。
- 不靠读 `config.toml` 的信任记录：它只能说明用户点过信任，查不出缺 Python、更新后失效、会话标记写错，而且格式是 Codex 内部的。
- setup：没通过就按该 harness 说明处理后重测；仍没通过，收尾时写明配置没有完成。
- `embedded-mode` 启动：没通过，或通过了但本会话不在保护范围内时，可以继续设计、写代码和编译，不做任何板级动作。
- 单独进入 `design-*` 时不测：方案阶段不碰板，交接到 `embedded-mode` 时会测。

**验收**：

- `[硬门禁]` 单元测试、`static_check.py`、三端校验通过。
- `[硬门禁]` 三端各实跑一次 `preflight.py start` 和自测：守卫启用时被拒且显示在保护范围内；Codex 不信任 hook 时自测命令真的被执行。
- `[观测]` 用户更新插件、重新信任 hook 后在自己的 Codex 里跑一次自测。

**实测结果（2026-12-26）**：

- Codex CLI 0.180.0：信任时，写标记前后两次自测都被拒，理由分别是不在、在保护范围内；没信任时自测命令真的被执行。
- Antigravity CLI：自测结果同上。`preflight.py start` 第一次写 `.agents/` 被沙箱拒绝，按输出提示在沙箱外重跑后成功。
- Claude Code：本机命令行没有登录，没能由模型实跑。只验证了用真实会话 ID 写标记，再按 hook 输入格式调用 `guard.sh`，结果正确；hook 登记文件与 0.4.1 相同。待用户更新后在新会话里跑一次自测。
