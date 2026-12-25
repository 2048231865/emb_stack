---
name: maintain-verification-skill
description: "维护项目验证技能 verify-<target> 与 features 卡片：迁移旧目录和旧 schema、校验并重绑 run_tool.py 哈希、核对安全包络与白名单差集、源阅读加实跑覆盖每个 feature、把踩坑反馈写回卡片。用户输入 /embstack:maintain-verification-skill，或验证技能与代码/方案不一致时使用。"
disable-model-invocation: true
---

# 维护验证技能

本技能靠 Read 加载。插件根 = 本文件所在目录上推两级（`skills/maintain-verification-skill/` → 插件根）；不确定时运行 `python <插件根>/scripts/resolve_plugin_root.py`。先按绝对路径 Read [`<插件根>/docs/harness/claude-code.md`](../../docs/harness/claude-code.md) 一次。涉及合同、`run_tool.py`、身份降级与不可逆动作的细则见 [`<插件根>/skills/embedded-mode/references/execution.md`](../embedded-mode/references/execution.md)。

项目代码变了，验证技能和 features 卡片就会过期。这个技能是 **create-verification-skill** 生成的 `verify-<target>`（或任何带 features 卡片的项目验证技能）的维护循环。维护粒度是 feature 而不是每句话：每个 feature 文件既从源码核对，也实跑一次。不建分支，不发起合并请求。

## 结果

每次维护给出一种结果，并说明是哪一种：

- **clean**：每个 feature 都有源码和实跑覆盖，没有要改的。
- **changed**：已经在验证技能目录里改好并验证了卡片、脚本或登记的修正；改动留在工作区，由主代理按项目 Git 规范决定是否提交。
- **blocked**：覆盖没跑完，或已证实的修正没法安全落地。写清卡在哪一步。

## 编辑范围

只改验证技能自己的目录（`.agents/skills/verify-<target>/` 下的 `SKILL.md`、`verify.json`、`scripts/`、`features/`）和它的指针 `.claude/skills/verify-<target>/SKILL.md`。

- 不改产品代码：卡片描述的行为代码里已经没有了，要么是文档漂移（改卡片），要么是产品缺陷（报告，不在卡片里掩盖）。
- 不改授权合同，不改 `plan.md` 的安全包络，不改 `run_tool.py` 的执行语义。合同只能由 `run_tool.py` 子命令写。
- 合法差集保留：未预授权或未进白名单的 `irreversible` 动作、只登记未授权的动作，单独列出，不删除不修改。

## 维护步骤

0. **定位目标并迁移旧位置。** 找 `.agents/skills/verify-*/`（正文有 launch/drive 段和 features 卡片）。多个候选就问用户；一个都没有就停下指向 **create-verification-skill**，不凭空造目标。
   - 只有旧路径 `.cursor/skills/verify-<target>/` 时，迁移到规范目录 `.agents/skills/verify-<target>/`：有 git 跟踪用 `git mv`，否则移动；删掉空的旧目录；写指针 `.claude/skills/verify-<target>/SKILL.md`（只指向规范目录，不复制正文）；把技能正文、卡片、脚本里对旧路径的引用改成新路径。
   - 旧 `verify.json` 缺 `schema_version` 时做 schema 迁移：补 `schema_version`、`target`、`target_kind`（以 `plan.md` 为准，计划没写就问用户，不猜）、`tool_sha256`（对 `scripts/run_tool.py` 现算）、`protocol_sha256`（放在 `safety` 外）；旧 `safety` 字段按新结构映射后与 `plan.md` 的安全包络比对，不一致只报告差异、不静默改写。迁移时一并处理：`safety.target.uid_quality`（`unique | weak | none`，`none` 时确认没有 `read_uid`、`verify.json.read_uid_evidence` 可省略）、`safety.target.link_kind`（可选，不得留 T）、action 的 `link_mode: probe | direct`（`safe_stop` 必须显式写；有 `probe_enum` 时默认 `probe` 否则 `direct`）、`verify.json.probe_enum` / `supports_probe_sn`、`read_uid_evidence`（`uid_quality` 为 `unique/weak` 时必填非空，按渠道写）、`mcp_readonly` 允许字符串或对象条目。旧动作条目缺 `action_id`/`touches`/`effects` 的逐项列出并请用户确认，缺 `irreversible_kind` 的不可逆动作不自动补，报告为不合法。发现旧合同仍带 `probe_sn`/`probe_confirmed`/`probe-only` 等旧字段时，说明新接口已不接受，提示用户重建合同或按 `run_tool --confirm-link` 重绑，不手改合同。

1. **索引与映射。** 读 `features/README.md` 并 glob 同目录文件，修缺失、多余、重复、失效条目。把 `plan.md` 的验收标准与卡片 ID 逐条映射，缺少对应卡片就新增或报告“需新增卡片”；卡片四段式固定为 `Sub-features`、`How to get to it (user POV)`、`Driving it with <harness>`、`Gotchas`。

2. **`run_tool.py` 哈希校验与重绑。**
   - 算 `scripts/run_tool.py` 的 SHA-256，与 `verify.json.tool_sha256` 比对。不一致时 `run_tool` 会硬阻断，必须先处理。
   - 和插件目录 `<插件根>/scripts/run_tool.py` 比：项目副本是插件旧版、插件已更新时，说明差异，征得用户同意后重绑——把插件版本原样复制过来，更新 `tool_sha256`，再跑静态校验与 headless 自测。项目副本被手改过（与插件任何版本都不一致）也算漂移：展示差异，确认没有本地有意改动后，从插件副本重绑，不手工合并逻辑。
   - 重绑后确认 `verify.json` 里所有动作仍能通过 `run_tool` 的登记校验；旧的名 `tool_sha256` 被改掉就同步更新。

3. **安全包络与白名单核对。** 重新解析 `plan.md` 的 ` ```embstack-safety ` 块，与 `verify.json.safety` 按规范化 JSON（`sort_keys=True, separators=(',', ':'), ensure_ascii=False`）比对。

   - 一致：只核对结构与必填项（`high_risk_whitelist`、`limits`、`forbidden`、`authorization_scope`（预授权不可逆在 `authorization_scope.irreversible`）、`safe_stop`、`target.block_device`、`target.uid_quality`（`unique | weak | none`，`hardware` 缺 `uid_quality` 报告不合法）、`target.link_kind`（可选，`debug_probe | adapter | endpoint | none`）；`protocol_sha256` 不在 `safety` 内）。`uid_quality` 为 `unique/weak` 时 `verify.json.read_uid_evidence` 必须非空且按渠道写；为 `none` 时不要求也不允许登记 `read_uid`。
   - 不一致：报告差异，不覆盖。这是 safety 漂移：恢复后要重新生成合同并口头重新授权，由用户决定。
   - 提出的 safety 变更或迁移差异先按草稿规则写进 `.agents/local/drafts/verify-<target>/maintain-<主题>.md`，把绝对路径、差异摘要和重点给用户看，再按 re-plan/批准流程处理（safety 变更回设计自检并重新批准，不自行改 `plan.md` 或 `verify.json.safety`）；草稿确认后保留。

   白名单与 `actions` 的差集三类分开报告：白名单有但 `actions` 没有（缺口，补登记）；`actions` 里有、不在白名单、也非 `irreversible` 的高危动作（漂移，报告）；未预授权 `irreversible` 动作（合法差集，保留）。按 `touches` + `effects` 复核每个动作的 `hazard`，复核 `link_mode` 取值、`safe_stop` 是否显式写了 `link_mode`、与 `probe_enum` 的一致性，违规的逐项报告。`hardware` 在 `uid_quality` 为 `unique/weak` 时必须有可用的 `read_uid`，带执行器时必须有 `safe_stop`；`mcp_readonly` 只能列不 attach/halt/reset 的只读工具，增删记入合同低危变更日志（`software` 记 `.agents/local/<slug>.json`）并在汇报时告知用户。

4. **源码扫描。** 每个 feature 文件派一个全新的只读子代理，并发执行。模型和 effort 按 `~/.claude/rules/embstack.md` 的“调研子代理”选，并告诉用户。每个子代理从源码回答“这个用户可见功能怎么工作”，标出可能的文档漂移并给引用，返回一份简短的实跑配方。子代理不驱动目标、不碰板、不改文件。返回格式：功能摘要 / 源码入口 / 可能的漂移（或没有） / 一份配方。

5. **对齐。** 每个 feature 都有返回摘要。合并重复配方到尽量少的目标状态。抽查引用的漂移，不重复证明干净的部分。扫最近改动里的用户可见面，是否漏了卡片；说漏了要有具体源码路径。

6. **实跑覆盖。** 源码看着干净也要跑。协调者独占驱动，按验证技能自己的 Launch 模型：长活实例串行驱动，短命 CLI 每次驱动开独立隔离会话。每个 feature 至少跑一次，全程守三条不变量：
   - 每次驱动前跑 Doctor；会话为单位时每个新会话前跑一次，驱动失败后再跑；Doctor 看不到的（进程正常但界面/固件卡死）复位或重启到已知状态，不靠运气；实例异常后没重新体检过就不驱动。
   - 证据在每个 Cleanup 后都还在命名位置，实际检查，不假设；Cleanup 不删证据。
   - 驱动启动的东西不能活过它的用途；失败迭代的残留按会话清理（共享实例只清残留，不清实例）。
   - `hardware` 目标：碰板动作只能走 `run_tool.py` 登记动作；方案未批准、合同缺失/失效、会话不在其中、无台架授权时，只跑无硬件部分（golden smoke、静态校验、源码核对），把实跑项记 `blocked-physical:` 并留到有授权的闭环执行。`uid_quality=none` 时无 UID 读取与复读，按链路标识 + 断电台架登记进入 `link-only`；`unique/weak` 下 UID 读不到按 `link-only` 降级规则办，`link_fail` 不降级、硬件暂停。
   - Doctor 因技能漂移失败时算漂移，改完重试一次（只重启被改动影响的东西）再判 `blocked`。某 feature 到不了，只有写出具体前置条件（认证、权限、系统、外部状态）和尝试过的路径才算 `verified-unreachable`；卡片漏写该前置条件就是漂移。任何脚本修正都要实跑重新证明。
   - 最后一次驱动之后再做总清理（包括重新证明用的驱动）。

7. **Golden smoke 与基线。** 跑验证技能自带的 golden smoke（无硬件也能跑的那套：静态校验、协议黄金字节向量、headless 自测）。比较基线与当前输出：行为有意改变且已确认的，更新基线并把改动写进卡片 `Gotchas` 或 `Helpers`；行为意外变化的，按漂移或缺陷分诊，先不更新基线。`hardware` 的板上 golden smoke 在本次有授权时才跑，否则记 `blocked-physical:`。

8. **frontmatter 与指针漂移。** 检查 `.agents/skills/verify-<target>/SKILL.md` 的 frontmatter：`name` 与目录名一致、`description` 非空、`disable-model-invocation: true`；正文八段（Launch、Doctor、Drive、Evidence、Cleanup、Helpers、Isolate、Golden smoke）齐全且路径真实；`.claude/skills/verify-<target>/SKILL.md` 存在、只指向规范目录、不复制正文。指针缺失或不一致就修。

9. **分诊与踩坑反馈。**
   - 卡片描述不对或缺用户视角描述 → 文档漂移，改卡片。
   - 行为能跑但脚本驱动不了 → 脚本缺口，改脚本；脚本改完按 Helpers 规则把完整调用写进正文。
   - 行为本身坏了 → 产品缺陷，记给用户，不写进这次修正。
   - 每次实跑踩到的坑（前置条件、时序、需要人操作的台架步骤）写回对应卡片的 `Gotchas`，不削弱配方来让它过。

10. **收尾。** 改了文件：重读每个改过的文件，跑静态校验和 headless 自测，给出 `changed` 和改动清单（留在工作区，不建分支不提交）。`clean` 或 `blocked`：如实报告覆盖范围与结论。运行笔记（覆盖了哪些 feature、到不了的前置条件、确认的漂移、结果）放临时位置，不提交。

## 自检命令

```
python <插件根>/scripts/static_check.py --verify .agents/skills/verify-<target>
python <插件根>/scripts/static_check.py --project <项目根>
```

前者校验一份验证技能的 schema、sha256、hazard 分类、白名单差集与标准动作；后者校验项目的 `.agents/` 目录结构、`state.json`、`plan.md` 与 `verify.json`。
