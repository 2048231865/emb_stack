---
name: create-verification-skill
description: "为一个验证目标生成项目级验证技能 verify-<target>：先确认 features 卡片与安全包络，再生成六段式脚本、run_tool.py 与无硬件 headless 自测；固件板测（hardware）与上位机（software）都适用。用户输入 /embstack:create-verification-skill，或执行阶段发现方案缺少 verify-<target> 时使用。"
disable-model-invocation: true
---

# 创建验证技能

本技能靠 Read 加载。插件根 = 本文件所在目录上推两级（`skills/create-verification-skill/` → 插件根）；不确定时运行 `python <插件根>/scripts/resolve_plugin_root.py`。先按绝对路径 Read [`<插件根>/docs/harness/claude-code.md`](../../docs/harness/claude-code.md) 一次，了解工具、hook 与路径。

调用来源：

- `embedded-mode` 在执行阶段发现当前方案的 `target` 还没有 `verify-<target>` 时调用，见 [`<插件根>/skills/embedded-mode/references/execution.md`](../embedded-mode/references/execution.md)。
- 用户直接输入 `/embstack:create-verification-skill`。
- 调用方应在对话里给出方案路径或 slug、`target` 名称、`target_kind`；没给就从 `.agents/plans/*/plan.md` 读（多个方案时问用户选哪个）。`target_kind` 以 `plan.md` 为准，与 `verify.json` 不一致时停下走 re-plan，不自行改。

一份 `plan.md` 的验证计划只对应一个明确目标（一份 `verify-<target>`）。“多板”指不同种类：不同 MCU 型号、不同板型、不同烧录/调试链路，或固件与上位机这类不同目标，每种拆一份 `verify-<target>`。同一型号的多块实体板（例如工位上两块一样的 HPM6E8Y 板）共用同一份 `verify-<target>`，不拆。需要多板联合或混用 `hardware`/`software` 的任务拆成多个计划；发现一个计划混了两种目标时停下报告，不自行拆分。

`target_kind`：

- `hardware`：会碰真实板子、探针、串口或执行器。适用全部合同、标准动作、探针锁与授权规则。
- `software`：纯上位机、纯 PC 侧工具、无硬件 headless 自测。不需要授权合同，不占同 target 的唯一 active 名额，不要求 `read_uid`/`safe_stop`，不建探针锁；`actions` 只描述本机命令，`run_tool` 仍做动作登记、sha256 与参数校验，`safety` 可为空对象。

## 阶段一：确认 features 卡片与安全包络（不写脚本，不碰板）

读完 `plan.md`（重点：安全包络与高危动作、验证计划、验收标准、任务拆分）和项目现状后，在对话里给出下面四项，请用户确认。用户没确认前不进入阶段二。

1. **目标与拆分结论。** 目标名 `target`、`target_kind`、为什么是一份 `verify-<target>`（若计划里出现多种板型/链路，逐种列出各自的 target 名）。

2. **安全包络。** 从 `plan.md` 的 ` ```embstack-safety ` 围栏解析规范化 JSON，逐项核对：
   - 必填字段齐全：高危动作白名单（`high_risk_whitelist`，按 `action_id` 列表）、数值限值（`limits`）、禁做项（`forbidden`）、授权范围（`authorization_scope`，预授权不可逆条目的键是 `irreversible`，每项含 `action_id`、`params`、`reason`）、`safe_stop` 动作、`target.block_device`、`target.uid_quality`（`hardware` 必填，取值 `unique` 或 `weak`）。`hardware` 缺 `uid_quality` 就不生成，停下报告。
   - 预授权的不可逆动作在 `authorization_scope` 里以结构化条目列出：`action_id`、精确参数值、原因。执行时 `run_tool` 同时校验动作和参数值。
   - 不允许留 T 的项：数值限值、高危白名单、`safe_stop`、`target.uid_quality`、预授权不可逆动作的参数值。它们出现 T（`{"value": null, "status": "T", ...}`）或依赖未确认 T 时停下报告，请用户补确认。只允许“后续实测阈值”类 T 保留，并列出依赖它的禁用动作（`blocks`/`depends_on`）。
   - `protocol_sha256` 不属于 `safety`。它是 `verify.json` 的独立字段（协议文件路径与哈希），不参与授权哈希；不一致时只警告并记录。
   - `safety` 是批准时安全包络的唯一真源，本技能只校验或原样生成，不静默改写。`verify.json.safety` 缺失时从 `plan.md` 原样生成；已有但不等于 `plan.md` 时停下报告差异（这是 safety 漂移，只能由用户决定恢复并重新授权），不要覆盖。

3. **features 卡片。** 从用户视角列出本目标的功能卡片草稿（已有的保留并补缺，缺的标“需新增卡片”），并把它和 `plan.md` 的验收标准逐条映射：每条验收标准注明对应的卡片 ID。卡片四段式见 [`references/feature-map-example/`](references/feature-map-example/)：`Sub-features`、`How to get to it (user POV)`、`Driving it with <harness>`、`Gotchas`。对齐 `plan.md` 验证计划里写的卡片 ID。

4. **动作登记与差集。**
   - 列出每个动作的 `action_id`、脚本、`hazard`、`touches`、`effects`、是否 `irreversible` 及 `irreversible_kind`。分类强制按 `touches` + `effects`：不改变 target/probe 状态且 `effects` 只有 `read` 才能 `hazard: none`；含 `attach`/`write`/`erase`/`reset`/`halt`/`flash`/`program`/`actuate` 的必须 `hazard: high` 且进白名单。`irreversible: true` 必须带合法 `irreversible_kind`（`otp`、`fuse`、`read_protection`、`bootloader_no_recovery`），没有就不算不可逆，按普通高危动作处理或回设计评审。
   - 标准动作（仅 `hardware`）：必须生成/校验 `read_uid`（读板子 UID 并输出结构化结果与连接证据）和 `safe_stop`（带执行器即电机/PWM/功率级/高压的 target 必须有）。`read_uid` 预先登记进白名单；`safe_stop` 按 `safety.safe_stop` 的 `action_id` 登记，且脚本必须是可执行的停机动作（PWM 0、关输出、关栅极驱动或复位到输出安全态），不能是 halt 或复位。
   - 报告白名单与 `actions` 的差集，三类分开写：白名单里有但 `actions` 没有的动作（缺口，必须补）；`actions` 里有、不在白名单、也不是 `irreversible` 的高危动作（漂移，停下报告）；未预授权或未进白名单的 `irreversible` 动作（合法差集，单独列出，不删除不修改）。低危新增动作记入变更日志，见下。
   - `mcp_readonly`：只列不 attach/halt/reset 的只读 MCP 工具及依据。`software` target 只保留 `safety` 为空的 schema 校验，不做白名单/合同强制。

## 阶段二：生成脚本与无硬件 headless 自测

用户确认后生成以下文件。目录用规范路径 `.agents/skills/verify-<target>/`，不新建旧工具的技能目录。

```
.agents/skills/verify-<target>/
  SKILL.md
  verify.json
  scripts/run_tool.py        # 原样复制，见下
  scripts/<动作脚本>
  features/README.md
  features/<feature>.md
.claude/skills/verify-<target>/SKILL.md   # 指针，正文只有一行指向规范目录
```

- **`scripts/run_tool.py`**：从 `<插件根>/scripts/run_tool.py` 原样复制，不改一行。把副本的 SHA-256 写进 `verify.json.tool_sha256`。`run_tool.py` 自己校验该哈希，不一致就硬阻断并提示用 **maintain-verification-skill** 重绑。
- **`verify.json`**：带 `schema_version` 与 `target_kind`；顶层字段：`schema_version`、`target`、`target_kind`、`tool_sha256`、`protocol_sha256`（可省略）、`safety`、`actions`、`mcp_readonly`。`safety` 内容与 `plan.md` 的围栏块规范化 JSON 完全一致（只校验或原样生成，不改写）。`actions` 是以 `action_id` 为键的对象映射 `{action_id: action}`，每个 action：`name`、`script`（必须在 `verify-<target>/scripts/` 内）、`sha256`、`hazard`、`touches`、`effects`、`params`（参数 schema）、`depends_on`（可省）、`protection_check`（可省）、`irreversible`、`irreversible_kind`（可省）。`software` target 的动作默认 `hazard: none`、`touches: none`。脚本必须是 CLI/SDK 脚本；只有 MCP 暴露的硬件操作要提供 CLI wrapper，或明确登记为不支持，不留隐形缺口。
- **动作脚本**：每个动作一个脚本，参数全部走命令行或 JSON 文件，输入不得依赖交互式提示。碰板的动作由 `run_tool` 把合同里的探针 SN 传给脚本；工具不支持指定 SN 时，脚本枚举适配器，只接一个且与合同一致才执行。`protection_check` 的证据字段（fault 标志、日志、电流/采样）写进脚本输出，不靠猜。
- **脚本协议**（唯一出处是 `<插件根>/scripts/run_tool.py` 的 `build_action_env` / `build_action_payload` / `run_read_uid`；写脚本前照着核对）：`run_tool` 通过 **stdin** 传一个 JSON 对象（`action_id`、`params`、`probe_sn`、`target`、`target_kind`、`project_root`、`verify_dir`、`slug`、`session_id`、`uid`、`bench`、`identity_level`；单次不可逆授权执行时另有 `irreversible_grant`），同时设环境变量 `EMBSTACK_ACTION_ID`、`EMBSTACK_TARGET`、`EMBSTACK_PROJECT_ROOT`、`EMBSTACK_SLUG`、`EMBSTACK_SESSION_ID`，有探针 SN 时设 `EMBSTACK_PROBE_SN`，有合同时设 `EMBSTACK_UID`、`EMBSTACK_BENCH_POWER`、`EMBSTACK_BENCH_ACTUATORS`。脚本从 stdin 读 JSON（允许为空，回退用环境变量），退出码 0 表示成功；`read_uid` 按上面的三态在 stdout 输出 JSON（`result`、可选 `uid`、`evidence` 至少含 `idcode`/`chip`/`chip_model`/`bootloader` 之一）。`protection_check` 的脚本同样从 stdin 收 `{action_id, params, phase, probe_sn, target, project_root}`，环境变量加 `EMBSTACK_PROTECTION_PHASE`，非零退出或输出命中条件即触发。
- **规范 `SKILL.md`**：YAML frontmatter（`name: verify-<target>`、说明用途和触发时机的 `description`、`disable-model-invocation: true`），正文写八段，每段都来自本仓库的真实命令与路径，不留占位符：
  1. **Launch**：让目标进入可验证状态的命令与就绪判据（hardware：台架前提、用哪个 `run_tool` 动作烧录/启动；software：构建、启动、数据目录隔离）。启动从空状态可用，含迁移和种子数据；就绪指能用，不只是进程活着。
  2. **Doctor**：一条只读检查回答“这个实例值得驱动吗”。hardware 检查探针枚举、UID 状态（见下）、台架状态、锁与 `tool_sha256`；software 检查进程、版本/构建、端口、数据目录。任何异常先跑 Doctor。
  3. **Drive**：用真实命令驱动每个 feature 的配方。hardware 的碰板动作只能经 `run_tool.py` 登记动作；只读查询可用只读 MCP 白名单或只读命令。software 用真实 CLI/HTTP/界面入口。
  4. **Evidence**：证据抓什么、放哪。默认放 `.agents/evidence/<slug>/<feature>/`（不提交），写清动作与结果状态、副作用（文件写入、寄存器回读、输出跳变），不能只看最终画面或只看日志。mock 只能用在已有的生产边界上。保护证据（fault 标志、电流/采样、日志）按 `plan.md` 验证计划抓取。
  5. **Cleanup**：只清理本次运行启动的实例和临时状态，不按进程名杀；不删证据。失败重试也要清理，别留下占用探针锁或串口的旧进程。
  6. **Helpers**：本技能自带的脚本（含 `run_tool.py`）的用途与完整调用示例。读者不用反推脚本用法。
  7. **Isolate**：并发与共享隔离。同一 target 同一时刻只跑一个板级动作（探针锁 `.agents/local/locks/<target>.lock`）；同型号多块板共用本技能，身份靠 UID/探针 SN + 台架状态区分；software 用独立端口、数据目录、配置目录，不能并跑就在正文写明拒绝双开。
  8. **Golden smoke**：无硬件也能跑的最小自检（见下）。
- **标准动作（`hardware`）**：`read_uid` 与 `safe_stop` 必须登记进 `actions` 并在 `safety.high_risk_whitelist`/`safety.safe_stop` 字段对应。`read_uid` 输出结构化结果，三态之一加连接证据（IDCODE、芯片型号或 bootloader 应答）：
  - `ok`：读到 UID。`target.uid_quality=unique` 时绑定 UID 为 `bound`；`weak` 记下值后按降级办。
  - `unavailable`：脚本明确返回该结果且连接证据与 target 一致（芯片没有 UID、接口读不出、读回全 0/全 F）。探针 SN 已确认且台架状态已登记时，`run_tool --bind-identity` 自动降级为 `probe-only`，用“探针 SN + 台架状态”作身份依据继续合同内已批准的动作；AI 告知用户一次并记日志，`acceptance.md` 写明降级执行。
  - `link_fail`：连不上目标。不降级，硬件暂停、软件继续。超时、非零退出、输出无法解析、没有连接证据或证据不符，一律按 `link_fail`。
  - 换板或解除 `identity_hold` 时，用户口头确认后用 `run_tool --rebind` 重新判定并重新确认台架状态，不用重新批准方案。
  - UID 读取只在功率级/执行器断电、逻辑上电、不 halt/不复位目标时做；halt 不能当安全停机。
- **features 卡片**：`features/README.md` 加每功能一文件（先做最前面的 3-5 个，从路由、命令、菜单、验收标准里找）。四个 H2 固定为 `Sub-features`、`How to get to it (user POV)`、`Driving it with <harness>`、`Gotchas`。种子数据缺前置条件时，配方报告失败并把原因写进 `Gotchas`，不削弱配方。卡片是项目维护的验证真源。
- **`.claude/skills/verify-<target>/SKILL.md`**：一个指针，frontmatter 写 `name: verify-<target>`、`description`，正文写“Read `<项目根>/.agents/skills/verify-<target>/SKILL.md` 并遵循；规范目录是它”。不复制正文，避免漂移。
- **低危动作新增**：只改 `verify.json.actions`，记入合同低危变更日志（`software` 记 `.agents/local/<slug>.json`），下次汇报告知用户。有意新增/修改高危动作或安全包络，回设计评审重新批准；执行中途才发现的 `irreversible` 动作可登记进 `actions`（标 `irreversible: true` 与合法 `irreversible_kind`），未获单次授权前不能执行，不改 `verify.json.safety` 和 `plan.md`。

### Golden smoke（无硬件 headless 自测）

生成后必须跑一遍无硬件自测，证明脚本、登记与协议逻辑可以工作；跑不过就修到过，不交付草稿。

- **共同部分**：`python <插件根>/scripts/static_check.py --verify .agents/skills/verify-<target>` 通过（schema、sha256、hazard 分类、白名单差集、标准动作、UID 字段）。`run_tool.py --version` 或 `--help` 能跑。
- **协议类**（适用即做）：协议单一可编译源 + ≥3 帧黄金字节向量，编到宿主上跑 headless 自测，比对解析与打包结果；不碰板。自测脚本放 `scripts/` 并登记，或作为 feature 卡片的配方。
- **`software` target**：经 `run_tool.py` 真实执行至少一条 headless 动作（构建、启动、驱动一个 feature、抓证据、清理），确认输出与证据落到约定路径。
- **`hardware` target**：headless 阶段不执行任何会改板子状态的动作。用宿主侧黄金向量、脚本参数解析自检（不传真实探针）和 `verify.json` 静态校验替代；确需探针的检查只做不 attach 的枚举。板上的 golden smoke 留给带授权的闭环执行，并在 `SKILL.md` 的 Golden smoke 段和 `acceptance.md` 里标为待人工/待上台架项，不声称已通过。
- 在替身环境（容器代替新板、本机栈代替远端）里验证的，逐条列出替身做过而真实目标不会做的步骤，这些步骤在真实目标上跑过之前都算未验证。

## 交付

在对话里汇报：生成的目录与文件、`verify.json` 的 `schema_version`/`target_kind`/`tool_sha256`、safety 校验结果（是否与 `plan.md` 一致、是否生成）、白名单与 `actions` 差集（分缺口/漂移/未预授权 `irreversible` 合法差集）、标准动作、headless 自测命令与真实输出、未验证项（待上台架、待人工）。后续维护指向 **maintain-verification-skill**。
