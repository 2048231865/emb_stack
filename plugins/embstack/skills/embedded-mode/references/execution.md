# 执行机制：合同、run_tool、身份与不可逆动作、re-plan、验收

本文件是 embedded-mode 执行阶段的细则。所有判断以 `plan.md` 的 `embstack-safety` 块和 `verify-<target>/verify.json` 为准。

## 方案状态与门禁点

- 状态：`drafting` → `awaiting-user` → `approved` → `executing` → `acceptance-pending` → `accepted` / `abandoned`。
- `approved` / `executing` 才开始实施；`acceptance-pending` 时 `hardware` 目标只放行 `safe_stop`、只读动作和身份复读；其余状态拒绝硬件动作。
- `state.json` 只在门禁点写并提交：开始执行（`executing`）、待验收（`acceptance-pending`，与 `acceptance.md` 一起提交）、验收完成/放弃、验收返工（→ `executing`）、re-plan 回 `drafting`/`awaiting-user`、中途放弃（→ `abandoned`）。执行期进度写 `.agents/local/<slug>.json`，不提交。
- `drafting`/`awaiting-user` 中途用户说不做了 → `abandoned`（没有合同，从未提交过的方案不必为此提交）。
- `accepted`/`abandoned` 写入时才把合同从 active 归档到 archive；`acceptance-pending` 期间 `hardware` 目标的合同保持 active。
- 哈希：`plan.md` 与 safety 按 UTF-8 无 BOM、换行归一 LF 后算 SHA-256；JSON 用规范化 JSON（`sort_keys=True, separators=(',', ':'), ensure_ascii=False`）；动作参数比较用同一套规范化 JSON，先补 schema 默认值再比。

## 授权合同

- 口头授权一次，自方案批准起在整个执行期间有效，人离开电脑也有效；无 TTL、无 renew-auth、无逐动作的 human_present 矩阵。
- 四段式闸门卡：目标与门禁、需用户准备的硬件条件、一次性预授权范围与数值限值、未覆盖项与分支。`hardware` 目标加一句"读不到 UID 时会自动降级继续"。方案阶段已确定要做的 OTP、熔丝、读保护等不可逆动作列进预授权范围（写清烧哪一项、值是什么、为什么），用户说"开始闭环实施"即一并授权，闭环里不再单独问。
- 合同路径 `.agents/contracts/active/<slug>.json`，仅 `hardware` target 需要。字段：slug、target、target_kind、授权范围、用户口头授权原话摘要、时间、链路标识 `link_id`（字符串或 null：调试探针 SN、USB/adb 序列号、适配器的 USB 序列号或 VID:PID、串口名、网络目标的主机地址等）与 `link_confirm_mode`（`id` = 用具体 `link_id` 确认；`single` = 无稳定标识，用户确认只接了一个，此时 `link_id` 为 null；`null` = 未确认）；`link_confirmed` 为派生布尔（`link_confirm_mode != null`），不单独维护；未确认前为 unbound；目标板 UID（`uid_quality=none` 时不适用）；`identity_level`（`unbound` → `bound`，或 `link-only` 降级/无 UID 时，附原因与时间）；`identity_hold`；`uid_checked_session`；台架状态（用户口头认定：功率级是否上电、执行器/输出是否关闭等）；safety 规范化哈希；plan 引用；`revoked`；低危动作变更日志；`irreversible_grants`（单次不可逆授权：`action_id`、精确参数值、用户原话摘要、时间、是否已消费；不属于 `safety`，不参与 safety 哈希）。
- **合同只能由 `run_tool.py` 子命令创建和修改**：`--create`、`--confirm-link`（确认链路标识：规范命令为 `--confirm-link --link-id <id>`，无稳定标识时省略 `--link-id` 记 `link_confirm_mode=single`；`--confirm-probe`/`--probe-sn` 保留为兼容别名）、`--bind-identity`、`--rebind`、`--set-bench`、`--log-low-hazard`、`--authorize-irreversible`、`--revoke`、`--archive`、`--status`、`--clear-halt`，全部留痕。项目里有 `verify-<target>` 时用项目里的 `.agents/skills/verify-<target>/scripts/run_tool.py`；还没有时（刚批准、生成前就放弃或 re-plan）用插件目录的 `<插件根>/scripts/run_tool.py`，插件这份只处理不碰板的合同子命令（`--create`、`--confirm-link`（同样接受兼容别名 `--confirm-probe`）、`--set-bench`、`--revoke`、`--archive`）。AI 不得直接 Edit 合同。
- CLI 形态（在仓库根运行，默认项目根为当前目录，可用 `--project-root DIR` 指定；退出码 0 成功、1 被拒绝/失败、2 absent、3 用法错误）：
  - `run_tool.py run <action_id> [--params JSON] [--slug SLUG] [--timeout N] [--wait N]`
  - `--create --slug SLUG [--target T] [--target-kind hardware|software] [--approval-words TEXT]`（`target`/`target-kind`/`approval-words` 省略时取 `state.json`；`create` 需要 `plan.md` 已有 `embstack-safety` 块）
  - `--confirm-link --slug SLUG [--link-id ID] [--note TEXT]`（省略 `--link-id` 表示单连接确认；兼容别名 `--confirm-probe [--probe-sn ID]`）
  - `--bind-identity --slug SLUG`；`--rebind --slug SLUG [--power off|on] [--actuators off|on]`
  - `--set-bench --slug SLUG --power off|on [--actuators off|on] [--note TEXT]`
  - `--log-low-hazard --slug SLUG --action-id A [--params JSON]`
  - `--authorize-irreversible --slug SLUG --action-id A --params JSON --user-words TEXT`
  - `--revoke --slug SLUG [--reason TEXT]`；`--archive --slug SLUG [--reason TEXT]`
  - `--status [--slug SLUG]`（输出 JSON）；`--clear-halt --user-words TEXT`
- 合同摘要存 `.agents/local/contracts/<slug>.sha256`，`run_tool` 每次校验并同步重算；不一致则整份合同失效并记日志。
- 同一 `hardware` target 只允许一个 active 合同；新合同批准时旧合同撤销/归档。`software` target 不占名额、不建合同。
- 用户随时可口头撤销：`run_tool --revoke` 把合同标 `revoked: true`，阻止后续 `run_tool` 动作，只保留 `safe_stop`（在途动作等当前步骤结束，或在步骤间检查撤销标志；不承诺物理瞬间停止）。AI 记录并通知用户。
- 台架状态变更（如用户说"现在断电了"）：AI 运行 `run_tool --set-bench` 更新并记日志。
- 链路标识确认：用户口头确认后 `run_tool --confirm-link --slug <slug>`（有稳定标识时带 `--link-id <id>`，无稳定标识时省略，记为"用户确认只接了一个"；兼容别名 `--confirm-probe --probe-sn <id>`）。普通动作 `link_mode=probe` 且 `supports_probe_sn` 为假时，运行前先枚举，只接了一个探针且与合同一致才执行；`link_mode=direct` 的动作不枚举，直接传合同 `link_id`（可为空）给脚本，脚本用默认端口/地址。
- 链路变更：再次 `--confirm-link` 得到的 (`link_id`, `link_confirm_mode`) 与合同不同即视为换链路。换链路前台架必须已登记为执行器/输出已关闭（否则拒绝）；已有 `link_id` 时省略 `--link-id` 等于改成单连接确认，同样按变更处理。变更后清空 `uid_checked_session`：`unique/weak` 下重置为 `unbound`、清空 `target_uid`，需重新 `--bind-identity`（已 `bound` 的板换链路按换板处理，记日志）；`none` 下台架为安全状态则保持/置为 `link-only`，否则 `unbound`。
- 硬件停止标记 `.agents/local/hardware_halt.json`：`protection_check` 触发但没有可执行的 `safe_stop`（如未登记、脚本缺失/哈希不符、链路标识无法确定、锁被占用或 `safe_stop` 自身失败）时，`run_tool` 写入该文件并停止全部硬件动作；之后除 `safe_stop` 外的硬件动作一律被拒绝，直到用户确认已人工断电/排除故障，AI 运行 `--clear-halt --user-words "<用户原话摘要>"` 解除（没有 `--user-words` 拒绝解除）。解除后需重新确认台架状态，再继续执行。

## verify.json 与安全包络

- `plan.md` 的 `embstack-safety` 块是批准时安全包络的唯一真源；合同只存它的规范化哈希。
- `verify.json` 拆两块：
  - `safety`：与 plan.md 一致的高危动作白名单 `high_risk_whitelist`（`action_id` 列表）、数值限值（`limits`）、禁做项（`forbidden`）、授权范围（`authorization_scope`，预授权不可逆动作在 `authorization_scope.irreversible`）、`safe_stop` 动作、`target.block_device`、`target.uid_quality`（`unique | weak | none`，`hardware` 必填）、`target.link_kind`（可选：`debug_probe | adapter | endpoint | none`，描述链路类型，不存实际标识值）。`unique/weak` 时 `verify.json.read_uid_evidence` 必须非空，按所选 UID 读取渠道列出连接证据字段名（如 `idcode`/`chip_model`、`bootloader`/`query_ack`、`can_ack`/`fw_version`），`run_tool` 只认这份声明、不写死 SWD 字段；`none` 时不生成 `read_uid`、不要求该字段。预授权的不可逆动作在授权范围里以结构化条目列出（`action_id`、精确参数值 `params`、原因 `reason`；参数值不得为 T 或依赖未确认 T），`run_tool` 同时校验动作和参数值。
  - `protocol_sha256`：协议文件路径与哈希，独立字段，不参与授权哈希；不一致时只警告并记录。
  - `actions`：以 `action_id` 为键的对象映射 `{action_id: action}`，每个动作登记 name、脚本路径、sha256、`hazard: none|high`、`touches: none|probe|target`、`effects`：read/attach/write/erase/reset/halt/flash/program/actuate、`link_mode: probe|direct`（普通动作可省略：顶层有 `probe_enum` 则默认 `probe`，否则 `direct`；`safe_stop` 必填，走 CAN 等非探针链路写 `direct`）、参数 schema、`depends_on`、`protection_check`、`irreversible_kind`（`otp | fuse | read_protection | bootloader_no_recovery`；`irreversible: true` 必须带其中之一，没有则拒绝）。
  - 顶层可选 `probe_enum`（仅调试探针类链路）与 `supports_probe_sn`（工具是否支持指定链路标识，动作级可覆盖）。
  - `mcp_readonly`：允许直接用的只读 MCP 工具白名单及确认依据（不 attach/halt/reset 的才可列入）。增删记入合同低危变更日志（`software` target 记 `.agents/local/<slug>.json`），下次汇报告知用户；变更类工具名拦截优先于白名单。
- 高危/低危分类强制按 `touches` + `effects`：只有不改 target/probe 状态、`effects` 仅为 `read` 的才能 `hazard: none`；含 attach/write/erase/reset/halt/flash/program/actuate 的必须 `hazard: high` 且在白名单（常规烧录/擦除/写入/复位动作和 `uid_quality≠none` 时的 `read_uid` 在批准时预先登记进白名单；低危新增仅限只读类动作；`irreversible` 动作的单次授权例外见下）。`software` target 不做白名单/合同强制，仅保留 schema 校验（本机命令默认 `hazard: none`、`touches: none`）。
- 三条变更路径：
  - `verify.json` safety 意外漂移 → 从 `plan.md` 恢复并重新生成合同（口头重新授权）。
  - 有意新增/修改高危动作或安全包络 → 更新 `plan.md` 安全包络 → 回设计自检 + 重新批准 → 新合同。唯一例外：执行中途才发现必须做的 `irreversible` 动作，可先登记进 `verify.json.actions`（标 `irreversible: true` 和合法 `irreversible_kind`），登记后仍不能执行；不改 `verify.json.safety` 和 `plan.md`，不触发 safety 哈希失效。
  - 低危动作新增/修改 → 只改 `verify.json` 的 `actions`，记入合同变更日志，合同继续有效，下次汇报时告知用户。
- 授权失效语义：safety 哈希与合同不一致 → 整个合同失效，`run_tool` 拒绝除 `safe_stop` 外的所有动作；软件工作继续，按上面三条路径处理。
- 低危动作登记约束：脚本必须放在 `verify-<target>/scripts/` 内，登记时记路径与 sha256，参数受 safety 限值约束。

## run_tool.py

- 只执行 `verify.json` 登记且哈希匹配的动作；动作必须是 CLI/SDK 脚本；只有 MCP 暴露的硬件操作必须提供 CLI wrapper 或明确报错"不支持"。
- 链路类别（按动作的 `link_mode`）：`probe` 走可枚举的调试探针链路；`direct` 不做探针枚举，直接把合同 `link_id`（或空值）交给脚本（CAN FD、串口、OTA、网络链路）。`probe` 动作把链路标识通过 stdin `link_id`/`probe_sn`（同值）与环境变量 `EMBSTACK_LINK_ID`/`EMBSTACK_PROBE_SN` 传给脚本；`direct` 只传合同 `link_id`（可为空，空表示用户确认单连接），脚本自己用默认端口/地址。
- 选链路：`link_mode=probe` 的动作，`supports_probe_sn`（动作级可覆盖）为真时传合同 `link_id`（为空则传空）；为假时运行前用 `probe_enum` 枚举：只枚举到一个就用它（与合同 `link_id` 有值且不一致则拒绝），零个或多个则拒绝并提示人工确认。`direct` 动作不枚举。
- 其他校验：方案状态、合同存在且未 revoked、不在 `identity_hold`、合同摘要一致、safety 哈希一致、target 动作锁（原探针 SN 锁，按 target 互斥，不依赖探针存在）、`verify.json.tool_sha256` 与当前 `run_tool.py` 一致（不一致硬阻断，提示运行 maintain-verification-skill 重绑）、`protocol_sha256`（不一致警告并记录）、会话来源、动作登记与脚本 sha256、`depends_on` 与参数限值、`protection_check`。
- `software` target 跳过方案状态、合同、safety 哈希、动作锁与 UID/链路标识校验，仍做 `tool_sha256`、会话来源、动作登记、脚本 sha256、`depends_on` 与参数限值校验；`protocol_sha256` 若存在仍按警告处理。
- 会话来源：hook 用 stdin JSON 里的会话 ID；主代理/子代理执行 `run_tool` 时取环境 `CLAUDE_CODE_SESSION_ID`（其他 harness 的变量名见 harness 说明），同时有几个时用本项目有会话标记的那个；环境有 `CLAUDE_CODE_CHILD_SESSION`（或 stdin 标明子会话）则视为父会话的一部分；环境无会话 id 时取 `.agents/local/sessions/` 下最近更新的一份并记日志，一份都没有则拒绝硬件动作。
- target 动作锁：`.agents/local/locks/<target>.lock`，owner + 时间戳 + 心跳；TTL 大于单动作最大超时（默认 30 分钟，可在 `verify.json` 配置）；每次调用续期；过期且无心跳可接管并记日志。
- 未设置即 absent：没有 `verify.json` 或没登记该动作时，`run_tool` 明确报 absent，不执行替代操作。
- 动作前后声明了 `protection_check` 的由 `run_tool` 检查；触发则立即调用已登记的 `safe_stop`；`safe_stop` 失败则停止全部硬件动作并要求人工立即断电。
- 信任模型：防误操作和防篡改留痕，不是对抗性安全边界。

### safe_stop 始终可用

- 只要求动作已登记、脚本 sha256 匹配。合同缺失、归档、撤销或失效，身份 unbound，台架状态未登记，`identity_hold`，会话不匹配，方案状态，都不阻止它，只记日志。
- 用哪个链路标识（细则以 `run_tool.py` 为准）：看当前 active 合同——`link_confirm_mode=single` 且无 `link_id` 时直接传空、不枚举、不取归档旧标识；有 `link_id` 时记为记录标识（`direct` 直接传它；`probe` 且 `supports_probe_sn=true` 传它，不支持指定时进入枚举）。active 合同缺失（不存在/已归档/被替换）时才回退取同 target 最近一份有 `link_id` 的归档合同的 `link_id`。`direct` 传记录标识（可为空）不枚举；`probe` 且 `supports_probe_sn=true` 记录标识非空就传它，为空时枚举，恰好一个就用它，零个或多个报错并要求人立即断电；`probe` 且 `supports_probe_sn=false` 运行前枚举，恰好一个时即使与记录标识不一致仍用它停机并提示人确认是否真停住（没停住就断电），零个或多个报错并要求人立即断电。
- target 动作锁无心跳时直接接管；被仍在运行的动作占用时，先终止那个动作再停机。占用者是 `irreversible` 动作时不强行终止，立即要求人断开功率级电源，等它结束后马上停机；占用者是另一个 `safe_stop` 时等它完成。
- 唯一例外是 `run_tool.py` 自身哈希不匹配（执行的代码不可信），此时要求人立即断电。

## 身份：unbound、link-only 降级、uid_quality=none、identity_hold

- unbound 指合同 `identity_level=unbound`：链路标识还没确认；或 `uid_quality=unique/weak` 时 UID 既没绑定也没降级；或 `uid_quality=none` 时链路已确认但台架还没登记为执行器/输出已关闭。unbound 时除 `safe_stop` 外只允许链路标识确认、`read_uid`（`uid_quality≠none` 时）和探针枚举，且台架状态必须是已登记且执行器/输出已关闭（功率级可上电）、不 halt/不复位目标。其余改变板子状态、驱动执行器、烧录、reset/halt 的动作必须 `identity_level` 为 `bound` 或 `link-only`，且链路标识已确认（`--confirm-link --link-id <id>`，无稳定标识时 `--confirm-link`；兼容别名 `--confirm-probe`/`--probe-sn`）。
- **`uid_quality=unique | weak`**：`verify.json.read_uid_evidence` 必须非空，列出所选渠道的连接证据字段名，`run_tool` 只认这份声明、不写死 SWD 字段。`run_tool --bind-identity` 自己执行已登记的 `read_uid`，不接受调用方传结果；结果和连接证据写合同：
  - `ok`（读到 UID）：`unique` 绑定为 `bound`；`weak` 记下值后按降级办。
  - `unavailable`（脚本明确返回，且连接证据与 target 一致；适用芯片没有 UID、读不出、读回全 0/全 F）：链路标识已确认且台架状态已登记时自动降级 `link-only`，用"链路标识 + 台架状态"作身份依据，继续执行合同内全部已批准动作（数值限值、`safe_stop`、`protection_check` 照旧）。AI 在对话里告知一次并记日志，不等用户回复；`acceptance.md` 列明本次是降级执行。
  - `link_fail`（连不上目标）：连接故障，不降级；硬件暂停、软件继续。超时、非零退出、输出无法解析、没有连接证据或证据不符，一律按 `link_fail`。
- **`uid_quality=none`**：不生成 `read_uid`（登记了直接报错），不走 `--bind-identity`、不复读。`--create` 后为 `unbound`；`--confirm-link` 或 `--set-bench` 任一条执行后，若同时满足“`link_confirmed`（`link_confirm_mode` 为 `id` 或 `single`）+ 台架已登记且执行器/输出已关闭（功率级可上电）”，立即置 `identity_level=link-only`（记 `identity_reason=uid_quality_none`），重复调用幂等；台架登记为 actuators on（执行器/输出未关闭）时不迁移，提示先关闭执行器/输出并登记。`--bind-identity`、`--rebind` 在 `none` 下明确拒绝。`link-only` 后放行台架动作，无 UID 复读。之后若想改用 UID，必须回设计改 `safety.target.uid_quality` 并重新批准。
- 身份异常暂停（仅 `unique/weak`）：读到的 UID 与合同不符（含 weak UID 值变了），或合同原本 `bound` 后来返回 `unavailable` → `run_tool` 写 `identity_hold`，软件继续，请用户确认；复读一致自动解除。
- 解除暂停或换板（仅 `unique/weak`）：用户口头确认后 `--rebind` 重新判定并重新确认台架状态，不用重新批准方案。`ok` 重新绑定；`unavailable` 降 `link-only`；`link_fail` 保持暂停。
- 身份复读（仅 `unique/weak`）：本会话第一次执行改变板子状态的动作前自动复读一次，一致则记入 `uid_checked_session`；`--set-bench` 清掉该记录；复读 `link_fail` 拒绝这次动作，下次再试；功率级上电且执行器/输出未关闭时不能复读，放行并记日志；功率级上电但输出已关闭时可以复读。`acceptance-pending` 期间身份复读同样放行。
- 链路变更按上文“链路变更”规则：清 `uid_checked_session`、重置身份（`unique/weak` 回 `unbound`；`none` 保持/转 `link-only` 或 `unbound`）、要求台架已登记为执行器/输出已关闭。
- `link-only` 之后又读到 UID（`unique`）→ 升级为 `bound` 并记日志。链路标识未确认时不降级，保持 `unbound`。
- 已知局限：`link-only` 分不出同一链路下被换过的同型号板子，换板由用户告知。
- UID 读取只在执行器/输出已关闭（功率级断电，或拉低 EN 等关闭输出、逻辑保持上电）、不 halt/不复位目标时做；调试器 halt 时 PWM 仍保持占空比，halt 不能当安全停机。

## 不可逆动作（OTP、熔丝、读保护、bootloader 无恢复）

- 方案阶段已预授权的（`safety` 授权范围里按 `action_id` + 精确参数值列出）直接执行，不再单独问。
- 未预授权的（用户拒绝在方案期预授权，或执行中途才发现）：
  - 中途新发现的，先写脚本并登记进 `verify.json.actions`（`hazard: high` + 合法 `irreversible_kind`），登记后仍不能执行；没有合法 `irreversible_kind` 的动作不算不可逆，一律回设计自检。
  - `run_tool` 发现动作不在预授权范围、也没有有效单次授权时，在动手前那一刻拒绝执行。AI 停下单独问用户：说清烧什么、为什么、不可逆后果是什么。
  - 用户明确同意后运行 `run_tool --authorize-irreversible`（带 `action_id` 和精确参数值）：`run_tool` 校验该 `action_id` 已登记、带合法 `irreversible_kind`，把这次授权写进合同 `irreversible_grants` 并重算合同摘要；记录含当时动作脚本的 sha256，脚本变了该授权作废、重新询问。它不属于 `safety`，不改 `verify.json.safety` 和 `plan.md`，不触发 safety 哈希失效。
  - 单次授权只对应这一个 `action_id` 和这一组精确参数值，用一次就失效；动作开始执行即标已消费，失败或超时后重试要重新询问；参数值或 `action_id` 不符一律拒绝。
  - 用户不同意就记 `blocked-physical:` 并继续做别的。
  - 单次授权只解除"未预授权"这一道拦截，不绕过合同有效性、身份（`unbound`/`identity_hold`）、链路标识、台架、方案状态、safety 数值限值、禁做项、未确认 T 依赖和 `protection_check`；`link-only` 下同样按这条规则办。

## 碰板动作范围与安全

- 会改变板子状态、驱动执行器或可能 attach/halt/reset 目标的操作必须走 `run_tool.py` 登记动作。
- 真正只读白名单（列探针、读日志、查询状态等不 attach/halt/reset/不改时钟的操作）可直接用只读 MCP（限 `verify.json.mcp_readonly`）或只读命令，不需登记；读寄存器/内存若需 attach 或 halt，不算只读，必须走 `run_tool`。设计阶段只允许真正只读查询，且仅在用户已说明台架安全时。
- 编译/静态检查/不碰板的构建不属于碰板动作，不登记。
- `safe_stop`：每个带执行器的 target 在安全包络里登记一个（PWM 0、关闭输出、关栅极驱动、复位到输出安全态等）；保护证据来源（fault 标志、日志、电流/采样）写进验证计划。保护触发时调用已登记且验证过的 `safe_stop`；没有 `safe_stop` 就停止一切硬件动作并明确要求人立即断电；禁止用 halt 代替停机；记录证据并通知用户。
- 触发检测最小机制：`verify.json` 每个 action 可声明 `protection_check`；`run_tool` 在动作前后检查，触发即调 `safe_stop`；未声明检查的动作由 AI 在下一步前按验证计划检查。`software` target 若声明 `protection_check` 且触发，停止本机动作并记录。
- base-gate：进入下一步前必须满足的前置基线门（例如编译通过 + 基础自检通过）。
- 同一失败签名（含代码/配置/构建哈希）不重试第二次；用户确认硬件已修复后可手动放行重试一次。
- 物理阻塞记 `blocked-physical:` 后继续或攒批上台架；软件卡死记 `downgraded:`（降级交付/降级结论，写进汇报与验收报告）。
- 协议单一可编译源 + ≥3 帧黄金字节向量 + 上位机无硬件 headless 自测（`software` target 的典型做法）。
- 嵌入式 Linux/Android 的烧录/擦除（dd、adb/fastboot 等）第一阶段通过 `verify-<target>` 的自定义 `run_tool` 动作支持，守卫有最小规则（dd 写设备路径被拦、adb/fastboot 变更子命令被拦）。

## re-plan：实现与方案不符

- 停下 → 写 `changes.md`。
- 低风险实现细节：记录后继续（plan.md 冻结不动）。
- 影响安全包络 / 验收标准 / 架构 / 接口：`state.json` 回到 `drafting` 或 `awaiting-user`（门禁点提交），旧合同 `--revoke` 标 revoked 并归档；回设计流程重新自检、重新批准；批准后生成新合同，再继续执行。提出的 safety 变更或迁移差异先完整写到项目根下 `.agents/local/drafts/` 并给绝对路径与摘要，再按 re-plan/批准流程处理。
- 用户中途决定放弃 `approved`/`executing` 方案 → `abandoned`，`hardware` 合同 revoked 并归档。

## 验收

- 全部任务完成后按顺序收尾（仍在 `executing` 时）：
  - Read `playbooks/deliver-for-acceptance.md`，跑完能自动跑的验收项；
  - 写 `.agents/plans/<slug>/acceptance.md`（列清待人工硬件项、未覆盖项、已知缺陷、降级执行记录）；
  - 写 `state.json` `status: acceptance-pending`，与 `acceptance.md` 一起提交（门禁点）。
- 此后 `hardware` target 的合同保持 active，但 `run_tool` 只允许 `safe_stop`、只读动作和身份复读；`software` target 无合同限制。
- 用户最终验收（新会话进入也走同一流程：先校验 `plan_sha256`，再呈现 `acceptance.md` 并让用户选）：
  - 通过 → 主代理写 `state.json` `status: accepted`，合同从 active 归档到 archive；
  - 要求返工 → `acceptance-pending → executing`（门禁点提交；用户验收意见记进 `changes.md`/`acceptance.md`；safety 未变则合同继续有效，无需重新授权；safety 变了按 re-plan 处理；用户验收时还需要 AI 烧录或驱动，同样按返工回到 `executing`）；
  - 放弃 → `acceptance-pending → abandoned`，合同归档。
- 合入 dev / 推送 / 打标签由用户决定，AI 不执行。
