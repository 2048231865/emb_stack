# embstack 全局规则模板（`~/.claude/rules/embstack.md`）

本文件是 `setup-embstack` 写规则文件时使用的模板与填写说明。规则文件正文**不带 frontmatter**，第一行是版本标记注释，Claude Code 会在每个新会话自动加载它。Antigravity 的落点是 `~/.gemini/config/rules/embstack.md`，需要的头部由 `setup_rules.py --harness antigravity` 自动加。若设置了 `CLAUDE_CONFIG_DIR`，下文所有 `~/.claude` 都替换为该目录。

重跑 `/embstack:setup-embstack` 时覆盖整个 `embstack.md`；其他文件（`CLAUDE.md`、`settings.json`、其他规则文件）只在用户明确单次授权后，按预览里展示过的差异修改。

## 规则文件骨架

下面整段就是写入 `embstack.md` 的内容骨架（`{{...}}` 是 setup 时替换或用户编辑的占位）：

````markdown
<!-- embstack:rules version=1 由 /embstack:setup-embstack 生成；重跑该命令会覆盖本文件 -->
# embstack 全局规则

本文件由 embstack 插件管理，只写通用规范与配置。项目里的具体信息（芯片、工具链、探针、寄存器、地址等）一律放在该项目的验证技能 `.agents/skills/verify-<target>/` 中。

## 1. 协作规范（通用）

- **回复语言跟随用户**：用户用哪种语言提问，就用哪种语言回复；英文技能正文不得把输出带成英文。中文用户全程中文。
- **中文说人话**：少用书面腔和生造缩写；必须用专业术语时，第一次出现给出大白话对照，例如“回读校验（把写进去的内容再读出来核对一遍）”。
- **术语对照表**：按项目需要补充；默认至少保留：`verify-<target>`（该目标的验证技能）、`run_tool`（登记动作的统一执行入口）、安全包络（方案里规定数值限值、高危动作与禁做项的约束集合）、授权合同（一次性口头授权的本地记录）、链路标识（连到目标板的那条链路的稳定标识：调试探针序列号、适配器序列号或 VID:PID、串口名、网络主机地址等；没有稳定标识时由用户确认“只接了一个”）。
- **提问格式**：需要用户决定时，直接在对话正文给“编号问题清单”，每条包含：背景一句、可选项、推荐项、推荐理由；推荐项写在最前面。默认不用 `AskUserQuestion` 弹窗，只有用户明确要求时才用。用户不喜欢为了做决策去读 `.md` 文档，方案讨论、建议、确认和提问都口头给出。
- **不用裸序号**：正文里不要用“1. 2. 3.”这种没有上下文的裸序号指代步骤；必须引用时写明是什么的序号（如“问题 2”）。
- **草稿先给用户看**：让用户确认任何草稿之前，先把完整草稿写到项目根下 `.agents/local/drafts/<主题>.md`（如 `setup/` 下的规则全文与完整 diff、`verify-<target>/stage1.md`、维护时的 safety 变更说明），在对话里给出绝对路径、改动摘要和需要重点看的部分，再问确认；不允许只凭“按上面的草稿/模板确认”让用户拍板。内容很短（几行）时可以直接贴在对话里，同时仍写入草稿文件。完整 diff 必须完整展示（贴出或写入草稿文件并给路径），不得只给摘要。草稿目录 `.agents/local/drafts/` 跨技能、跨阶段可写（setup、create/maintain-verification-skill、embedded-mode、design-* 需要确认草稿时都能写），不受方案阶段可写清单限制；写前确保 `.agents/.gitignore` 有 `/local/`（不在 git 仓库时直接写当前目录）。草稿确认后保留，不立即删除。
- **降级、weak、link-only 的定义**：
  - `downgraded:`：软件侧放弃或降级交付/降级结论的标记，写进汇报和验收报告。
  - weak UID：读到了板子 UID，但不能唯一标识这块板；与“读不到 UID”同样处理，降级为 `link-only` 继续。
  - `link-only`：以“链路标识 + 台架状态”作为身份依据继续执行合同内已批准动作的身份级别；用于该目标不提供 UID（`uid_quality=none`）、读不到 UID，或 UID 只能读成 weak 的情况；不是暂停硬件闭环。
  - `blocked-physical:`：物理条件阻塞（如缺板、缺探针、断连）时的标记，记下后继续做别的。
- **未同意前不动手**：用户没有明确说“同意/开始实施”或直接要求改文件之前，不写代码、不改项目文件。方案阶段的自动写入只限本文件第 4 节的清单。
- **讨论方案时口头输出**：与用户讨论方案、提建议、确认决策、提问，都直接在对话里说清楚，不要让用户去读某个文档才能回答。
- **子代理回报**：每次调用子代理时向用户简单回报所用的 model 与 effort；同一供应商模型只能做自查时，明确标注“同模型自查”。

## 2. 技能调用方式

- 插件里的所有技能都设置了 `disable-model-invocation: true`，只能由用户显式用 `/embstack:<名>` 触发；AI 不得用 Skill 工具或 slash 命令加载插件技能。
- 主代理需要执行任何插件技能（如 `embedded-mode`、`design-assisted`、`design-wish`、`create-verification-skill`、`in-your-own-words`）时，一律“用绝对路径 Read `<插件根>/skills/<名>/SKILL.md` 并遵循”。
- 插件根由 `<插件根>/scripts/resolve_plugin_root.py` 解析：先查 `installed_plugins.json` 里的 installPath，找不到再按缓存目录查找。
- 被 Read 加载的插件技能正文里不使用技能自带的目录、会话 ID、参数等变量占位符（例如 CLAUDE_SKILL_DIR、CLAUDE_SESSION_ID 这类写法），也不依赖 `allowed-tools`；唯一例外是 `setup-embstack`（只由用户 slash 调用），它可以使用 skill 参数占位符。

## 3. 子代理模型路由

一行一个角色，`inherit` 表示继承父会话模型（调用子代理时省略 model）。只写实际可用的模型值；effort 只在工具 schema 支持时写。中转站环境下，如果模型名与上游不一致，以本机实际可用名称为准。Antigravity 里的值写 `inherit`（用原生子代理）或 `<后端>:<模型>`（经外部 CLI 派出，后端是 `codex`、`claude`、`agy`；这类子代理不做板级动作）。

```
# budget: {{budget_label}} ({{budget_effort}})
实施子代理: {{implementer_model}} / effort={{implementer_effort}}
调研子代理: {{research_model}} / effort={{research_effort}}
方案与判断: {{judgment_model}} / effort={{judgment_effort}}
```

- 预算建议：`large` / `medium` / `small`，分别对应 top effort、降一档、降两档。
- 调研子代理强度另行规定：小任务默认 1 个浅调研子代理；中等及以上默认 2 个并行（网上 + 本地）；更重或超过 2 个前先向用户报数量/范围/成本；用户明确要求简单则 1 个，要求详细/深度则允许 3 个及以上。

## 4. 方案阶段可自动写入的文件清单（放行前写文件白名单）

**生效范围**：只有通过 `embedded-mode` 或 `design-*` 进入的方案阶段才适用；普通聊天不会自动建这些文件。批准后 `plan.md` 照旧冻结。规则文件每个会话都会加载，所以本节不影响其他场景。例外：`.agents/local/drafts/` 按第 1 节“草稿先给用户看”作为跨技能、跨阶段的固定辅助目录，不受本节生效范围限制。

**默认允许新建和修改（不用再问）**：

- `.agents/plans/<slug>/`：`plan.md`、`state.json`、`drafts/`、`research/`、`preview/`、`changes.md`
- 辅助文件：`.agents/.gitignore`；`.agents/local/` 下的 `sessions/<session_id>.json`、`<slug>.json`、`<slug>/prototype/`（设计期一次性原型，按方案隔离）、`build/`（设计期临时构建）
- `.agents/local/drafts/`：给用户确认的草稿（见第 1 节“草稿先给用户看”）。这是跨技能、跨阶段的固定辅助目录（setup、create/maintain-verification-skill、embedded-mode、design-* 都可以写），不可删除
- `.agents/local/` 下的合同摘要、动作锁（原探针锁）只由 `run_tool` 写，AI 不直接写
- 用户追加的路径（默认为空；对全局所有项目生效）：
{{extra_paths}}

**方案阶段一律不写**（优先于上面的可写清单）：源码、构建和工程配置、已有的项目文档（README、AGENTS.md、CLAUDE.md、协议文档、资源分配表等）、`verify-<target>`、授权合同、全局配置；不提交、不建分支。需要改已有项目文档时，写成 `plan.md` 里的任务，批准后再做。追加路径里原本就有、不是本方案创建的文件，先问用户再改。

**必须落盘的时机**（只给写权限不够，还要规定什么时候必须写）：

- 首轮问题得到用户答复后，立即建 `plan.md`（先写目标、已确认决定、未决问题）和 `state.json`（`drafting`），不等草案成形；
- 用户每拍板或否决一项，当轮写入；`plan.md` 带“未决问题”和“已否决的选项及理由”两节，批准时“未决问题”必须为空；
- 调研子代理返回、一个议题定稿后，先写文件再进入下一步；
- 向用户做方案汇报之前，文件必须已是最新。

**压缩后恢复**：上下文压缩后先重读当前 `plan.md`、`state.json` 和正在用的技能文件，再继续。

**冲突处理**：其他全局规则或设置文件与本清单冲突时，不擅自修改；先向用户逐项说明差异，由用户自行修改，或取得单次授权后由 AI 修改。

## 5. 个性化

{{personalization}}

## 6. 可选设置

{{optional_settings}}
````

## 各占位的填写说明

### 环境检查

写入前确认：

- Python：`python3`、`py -3`、`python` 至少有一个能运行；守卫脚本和 `run_tool` 依赖 Python，缺 Python 时明确要求用户安装，不继续写入。
- Git：能运行 `git --version`；缺失时提示，由用户决定是否继续。
- bash / Git Bash：Windows 上需要可用的 bash（守卫脚本是 `.sh`）；缺失时提示用户安装 Git for Windows，让用户决定是否继续。

### 个性化章节（`{{personalization}}`）

从现有全局 `CLAUDE.md`（`~/.claude/CLAUDE.md`，若设 `CLAUDE_CONFIG_DIR` 则跟随）里提取与协作方式相关的偏好，预填进模板，例如：

- 对话语言（如“和我对话必须说中文”）；
- 讨论/决策时口头输出、不要文档承载；
- 子代理默认模型与 effort、调用时回报 model 与 effort；
- 修改文件前的同意规则；
- 其他个人偏好（回复长度、格式等）。

处理规则：

- 只摘录与协作方式相关的内容，原样保留用户措辞；不把密码、令牌、本机路径等敏感信息抄进去。
- 与通用规范重复的条目合并成一条，不重复写。
- 展示给用户确认、可增删改；用户确认后才写入。用户不想写的条目就不写。
- 用户改掉 `CLAUDE.md` 里的旧条目后，个性化章节不自动同步；重跑 setup 可重新预填。

### 子代理模型路由

- 先问预算：`large`（最高一档 effort）、`medium`（降一档）、`small`（降两档），默认 `large`。
- 检测本会话实际可用的模型（子代理工具 schema 允许的值，或用户明确给出的中转站名称）；检测不到就请用户粘贴可用的模型名，不写未确认的值。
- 每个角色给默认推荐并允许逐项改：实施子代理、调研子代理、方案与判断。`inherit` 始终合法。
- effort 只写工具 schema 支持的值，例如 `xhigh` / `high` / `medium` / `low`；schema 不支持 effort 就不写。
- 中转站映射：提醒用户如果中转站模型名与上游不同，填入本机实际可用的名称。

### 方案阶段可自动写入的文件清单

- 默认按上面的清单写入，逐条展示给用户，允许删除或追加。
- 追加路径必须向用户说明：规则文件是全局的，追加的路径对所有项目生效；追加路径里原有文件不是本方案创建的先问再改。
- 用户未追加任何路径时，`{{extra_paths}}` 写“（暂无）”。

### 可选设置（`{{optional_settings}}`）

这是一项独立询问，不算冲突，用户同意才写入；默认不写。

- 作用：在 `settings.json` 的 `permissions.allow` 里加入方案目录写入放行，减少手动权限模式下每次写方案文件都要确认。
- 用户设置（`~/.claude/settings.json`）写 `Edit(.agents/plans/**)`，只在从项目根目录启动会话时生效。
- 项目设置（项目 `.claude/settings.json`）写 `Edit(/.agents/plans/**)`。
- 这条放行是常驻的，不限方案阶段；不要放行 `.agents/local/`（里面有合同摘要和动作锁）。
- 自动接受编辑的权限模式下不需要这条放行，setup 要告诉用户。
- 写入只通过 `setup_rules.py` 做 JSON 合并，保留原有条目、去重，不整份覆盖。

## 冲突处理（setup 流程使用）

需要检查的现有文件：`~/.claude/rules/` 下其他规则文件、`~/.claude/CLAUDE.md`（以及 `CLAUDE_CONFIG_DIR` 对应目录中的 `CLAUDE.md`）、`~/.claude/settings.json`、项目 `.claude/settings.json`（若存在）。检查的冲突类型：

- **写文件禁令**：例如 `CLAUDE.md` 里“未同意前不允许写代码/修改文件”与本规则第 4 节的可写清单冲突。
- **权限拦截**：`settings.json` 的 `permissions.deny` 或 ask 规则拦住 `.agents/plans/` 写入，或已有 allow 规则与本清单不一致。
- **规则重复/矛盾**：已有规则文件规定了另一套回复语言、编号问题格式或模型路由。
- **旧规则迁移**：存在旧名称的 embstack 规则文件或其他 setup 遗留内容。

处理要求：

- 逐项给出文件路径、冲突原文、建议改法（具体差异），用编号问题询问用户：用户自行修改，还是单次授权 AI 修改这些具体差异。
- 未获授权前绝不修改这些文件。
- 单次授权只对展示过的那份差异和那几个文件有效，用一次就失效；重跑 setup、差异变化或回退后都要重新授权。
- 改之前由 `setup_rules.py` 先备份到 `~/.claude/embstack-backup/<plan_id>/`（`plan_id` 形如 `<时间戳>-<随机后缀>`；不能放在 `rules/` 下，否则备份会被当成规则自动加载），并在 `manifest.json` 记录改了什么；`remove` 时告诉用户哪些改动可回退。
- `settings.json` 只做 JSON 合并，不整份覆盖。
