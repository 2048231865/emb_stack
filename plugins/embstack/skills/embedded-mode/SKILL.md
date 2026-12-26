---
name: embedded-mode
description: 嵌入式工作流主模式：按已批准方案的盘上状态路由，统筹实施子代理完成闭环开发、板测、验收与交付；没有已批准方案时读对应的设计技能进入方案阶段。用户输入 /embstack:embedded-mode 时使用。
disable-model-invocation: true
---

# Embedded mode

本技能靠 Read 加载。插件根 = 本文件所在目录上推两级（`skills/embedded-mode/` → 插件根）；不确定时运行 `python <插件根>/scripts/resolve_plugin_root.py`。本文件里的相对路径都相对本 SKILL.md 所在目录。先读一次 [harness 说明](../../docs/harness/index.md)：正文用的是 Claude Code 的工具名和路径，在别的 harness 里按对照表换。

## 启动检查（每次都做，先于任何动作）

1. 创建/维护 `.agents/.gitignore`（内容：`/contracts/`、`/evidence/`、`/local/`、`/plans/*/drafts/`、`/plans/*/research/`、`/plans/*/preview/`、`/plans/*/changes.md`），写本会话标记 `.agents/local/sessions/<session_id>.json`（JSON 字段固定为 `session_id`、`project_root`、`slug`、`updated_at`，键名不要改，压缩提醒 hook 和守卫按这些键读取；`session_id` 取环境变量 `CLAUDE_CODE_SESSION_ID`，Antigravity 里取 `ANTIGRAVITY_ROOT_CONVERSATION_ID`，拿不到写 `unknown` 并说明）。交接进来时 slug 已经给定，直接写进标记，不再问用户。
2. 枚举 `.agents/plans/*/state.json`，按状态路由：
   - `approved` / `executing` 且 `plan.md` 哈希与 `plan_sha256` 匹配 → 进入执行（`approved` 先写 `state.json` 为 `executing` 并提交，这是门禁点）。
   - `approved` / `executing` 但哈希不匹配 → 停下，请用户重新批准或回滚；这一条优先于 safety 哈希检查。
   - `acceptance-pending` → 先校验 `plan_sha256`，不匹配停下请用户处理；匹配就呈现已写好的 `acceptance.md`，再口头列出 slug、目标、批准时间，让用户选通过 / 返工 / 放弃。
   - `drafting` / `awaiting-user` → 续做设计，不是新建；有多份时列出来让用户选，或选"新建任务"。
   - `accepted` / `abandoned` → 忽略。
   - 多个 `approved` / `executing` / `acceptance-pending` 方案时，口头列出 slug + 目标一句 + 状态 + 批准时间，让用户选或选"新建任务"。
3. 没有可用方案：按用户点名的模式读对应设计技能（`<插件根>/skills/design-assisted/SKILL.md` 或 `<插件根>/skills/design-wish/SKILL.md`）；没点名就按任务类型推断（固件/协议/架构/标定 → 辅助；上位机/工具软件 → 许愿），首轮一句话说明理由，用户可改判。
4. 扫描项目 `verify-<target>`（`.agents/skills/verify-<target>/verify.json` 和 `.agents/skills/verify-<target>/SKILL.md`）。当前方案的 target 缺少对应 verify 技能时，在执行阶段首个需要登记的动作前（`software` target 是首个 `run_tool` 动作前）Read `<插件根>/skills/create-verification-skill/SKILL.md` 并创建；创建时 target_kind 必须与 plan.md 一致，不一致停下走 re-plan。
5. 克隆/换机后 state 是 `approved`/`executing` 但本机无合同（`.agents/contracts/active/<slug>.json`）：`hardware` 目标暂停、软件工作继续，口头重新授权后用 `run_tool.py --create --slug <slug> --approval-words "<用户授权原话摘要>"` 生成合同；`software` 目标本来不需要合同，继续。
6. 当前若是 plan 权限模式，请用户切到允许写文件的模式再继续。

角色模型/effort 读 `~/.claude/rules/embstack.md`；文件或对应角色缺失时用本文件与 `worker.md` 的默认值。`inherit` 表示省略 model。effort 只在工具 schema 提供时传。Antigravity 里角色行还可以写成 `<后端>:<模型>`，派法见 harness 说明。

## 执行阶段怎么走

- 读 [`playbooks/plan-and-gate.md`](playbooks/plan-and-gate.md) 按方案的任务拆分闭环实施：主代理统筹、分解、派全新实施子代理、验收证据、汇总。
- 合同、`run_tool.py`、`safe_stop`、身份（`link-only` 降级、`uid_quality=none`、`identity_hold`）、动作 `link_mode`、不可逆动作预授权与单次授权、re-plan 的细则读 [`references/execution.md`](references/execution.md)。
- 任务全部完成后，按 `references/execution.md` 的验收顺序收尾：仍在 `executing` 时读 [`playbooks/deliver-for-acceptance.md`](playbooks/deliver-for-acceptance.md) 跑自动验收项 → 写 `acceptance.md` → 写 `state.json` 为 `acceptance-pending`，两者一起提交。
- 用户最终确认后：通过写 `accepted`，放弃写 `abandoned`，返工回 `executing`（见 `references/execution.md`）。合入 dev、推送、打标签由用户决定，AI 不执行。

## 怎么派子代理

- 每次派的实施子代理都是全新的独立子代理，不续用旧子代理的上下文；除非任务需要它手里的事实且成本高（如仍在跑的进程），才续用。brief 第一行写 `Read <本技能目录绝对路径>/worker.md before anything else.`，再写目标、范围、验收标准、相关文件路径和本条目的绝对路径，不要把整份 SKILL.md 当 brief。
- 实施子代理用 `subagent_type: "embstack:embedded-agent"`（frontmatter `model: inherit`），不读整份 SKILL.md。
- 只读评审用的子代理（`arena`/`interrogate` 用）用 `general-purpose` 加只读 brief，模型按 rules 文件的“方案与判断”角色；探索/调研子代理按 rules 文件的角色选模型。
- 每次派子代理时向用户简单回报它的 model 和 effort。
- 并行：没有写冲突的任务可并行派多个；有共享文件或共享板子的任务串行。板级动作受 `run_tool.py` 的 target 动作锁保护，同一 target 同一时刻只跑一个板级动作。
- 经外部 CLI（如 `codex`、`claude -p`、`agy`）派出的子代理不经过本插件的守卫，不给它们板级动作，只派写代码、编译、调研和评审。

## Playbooks

按任务打开对应步骤，先把步骤抄进待办清单：

- 闭环实施与闸门：[`plan-and-gate.md`](playbooks/plan-and-gate.md)
- 交付验收：[`deliver-for-acceptance.md`](playbooks/deliver-for-acceptance.md)
- 调查：[`investigation.md`](playbooks/investigation.md)
- 缺陷修复：[`bug-fix.md`](playbooks/bug-fix.md)
- 性能问题：[`perf-issue.md`](playbooks/perf-issue.md)
- 持续调优：[`hillclimb.md`](playbooks/hillclimb.md)
- 运行时取证：[`runtime-forensics.md`](playbooks/runtime-forensics.md)
- 离线轨迹取证：[`trace-forensics.md`](playbooks/trace-forensics.md)
- 新功能：[`feature.md`](playbooks/feature.md)
- 重构：[`refactoring.md`](playbooks/refactoring.md)
- 原型：[`prototype.md`](playbooks/prototype.md)
- 视觉一致性：[`visual-parity.md`](playbooks/visual-parity.md)
- 写/改技能：[`authoring-a-skill.md`](playbooks/authoring-a-skill.md)
- 评测：[`eval.md`](playbooks/eval.md)
- 无人值守运行：[`autonomous-run.md`](playbooks/autonomous-run.md)
- 会话接手：[`session-pickup.md`](playbooks/session-pickup.md)
- 安全暂停：[`pause-safely.md`](playbooks/pause-safely.md)
- 构建与缓存清理：[`build-cleanup.md`](playbooks/build-cleanup.md)

## 写作与自主性

- 回复语言跟随用户；说人话，术语给大白话对照；每句话给证据或标明来源（实测/推断/猜测）。
- 被 Read 加载的技能文件只能从项目规范的目录（`.agents/`、`.claude/`）和插件目录来，不自己发明路径。
- 可逆的软件工作直接做，不问"要不要做"；不可逆动作（烧 OTP/熔丝/读保护、整片擦除）只在安全包络预授权范围内、或拿到单次授权后做。
- 需要用户确认的草稿（如 safety 变更、动作清单）先完整写到项目根下 `.agents/local/drafts/` 并给出绝对路径与摘要，再问确认；草稿确认后保留。
- 物理阻塞记 `blocked-physical:` 后继续做别的或攒批；软件卡死记 `downgraded:` 并写进汇报和验收报告。
- 长任务用 `show-me-your-work` 的 `log.py` 留审计表（`done:` / `blocked-physical:` / `downgraded:`，phase 写合同项或 `adhoc`，同模型自查要标注）。
- 任何 MCP 工具可用；板级变更类 MCP 工具名会被 hook 拦截，只有 `verify.json.mcp_readonly` 白名单里的只读工具能直接用。
