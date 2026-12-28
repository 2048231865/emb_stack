---
name: embedded-mode
description: 嵌入式工作流主模式：按已批准方案的盘上状态路由，统筹实施子代理完成闭环开发、板测、验收与交付；没有已批准方案时读对应的设计技能进入方案阶段。用户输入 /embstack:embedded-mode 时使用。
disable-model-invocation: true
---

# Embedded mode

本技能靠 Read 加载。插件根 = 本文件所在目录上推两级（`skills/embedded-mode/` → 插件根）；不确定时运行 `python <插件根>/scripts/resolve_plugin_root.py`。本文件里的相对路径都相对本 SKILL.md 所在目录。先读一次 [harness 说明](../../docs/harness/index.md)：正文用的是 Claude Code 的工具名和路径，在别的 harness 里按对照表换。

## 启动检查（每次都做，先于任何动作）

1. 当前若是 plan 权限模式，先请用户切到允许写文件的模式。
2. 运行检查脚本：

   ```
   python <插件根>/scripts/preflight.py start --harness <claude-code|antigravity|codex>
   ```

   `--harness` 按你手里的工具判断（见 harness 说明）。交接进来时 slug 已经给定，加 `--slug <slug>`，不再问用户。它会补齐 `.agents/.gitignore`、写好会话标记并核对、列出方案和它们的哈希、验证技能、合同状态。这些不要再手工做一遍。没有可用的 Python 就停下请用户安装。
3. 先处理输出里的 `problems`，再照 `next` 往下走。几条不能变的规则：
   - 哈希不匹配时停下，优先于其他检查。不要自己重算哈希或改 `plan_sha256`。
   - `approved` 的方案先把 `state.json` 写成 `executing` 并提交，这是门禁点。
   - 有多个方案时口头列出 slug、目标、状态和批准时间，让用户选一个或新建任务，选定后带 `--slug` 重跑脚本。
4. 守卫自测：把 `embstack-guard-selftest` 作为一条单独的命令运行。
   - 被拒绝，并写明“本会话在保护范围内”：正常，继续。
   - 命令真的执行了（提示找不到命令），或写明不在保护范围内：守卫没有保护本会话。告诉用户，并按 harness 说明的“守卫自测”处理后重测。通过之前可以做设计、写代码和编译，**不做任何板级动作**，包括 `run_tool.py` 里登记的动作。
5. 没有可用方案：按用户点名的模式读对应设计技能（`<插件根>/skills/design-assisted/SKILL.md` 或 `<插件根>/skills/design-wish/SKILL.md`）；没点名就按任务类型推断（固件/协议/架构/标定 → 辅助；上位机/工具软件 → 许愿），首轮一句话说明理由，用户可改判。
6. 缺验证技能时，在执行阶段首个需要登记的动作前（`software` target 是首个 `run_tool` 动作前）Read `<插件根>/skills/create-verification-skill/SKILL.md` 并创建；创建时 target_kind 必须与 plan.md 一致，不一致停下走 re-plan。

角色模型/effort 只读 `~/.claude/rules/embstack.md` 的角色行，技能正文不设默认模型；文件或对应角色缺失时先问用户补上，不自行指定。`inherit` 表示省略 model。effort 只在工具 schema 提供时传。其他 harness 的角色行写法和派法见 harness 说明的“子代理”。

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
