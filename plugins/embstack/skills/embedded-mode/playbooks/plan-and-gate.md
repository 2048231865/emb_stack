### 闭环实施与闸门

**你统筹，不亲手写全部代码。方案是清单，子代理按可验证单元去做，你按证据验收。** 先读 `../references/execution.md`。

1. 开工门禁。确认 `state.json` 是 `approved` 或 `executing` 且 `plan.md` 哈希匹配；`approved` 先写 `executing` 并提交。`hardware` 目标确认 `.agents/contracts/active/<slug>.json` 存在、未 revoked、safety 哈希一致、链路标识已确认（`link_confirm_mode` 为 `id` 或 `single`；`uid_quality=none` 时还要台架已登记为执行器/输出已关闭进入 `link-only`）；检查方式是用 `run_tool.py` 的只读校验或看日志，不手改合同。`software` 目标没有合同，直接继续。缺 `verify-<target>` 就在首个登记动作前调 `create-verification-skill`（见 SKILL.md 启动检查）。
2. 把 `plan.md` 的任务拆分抄进待办清单，每条对应一个可验证单元（编译通过、测试通过、板测证据、验收标准条目）。标出每条依赖、能并行还是必须串行、哪些要碰板。
3. 每个单元派一个全新实施子代理：`subagent_type: "embstack:embedded-agent"`，brief 第一行是 `Read <本技能目录绝对路径>/worker.md before anything else.`，再给目标、文件路径、该单元对应的 `plan.md` 条目和验收标准、`verify-<target>` 路径、相关 `run_tool.py` 动作。向用户回报子代理的 model 和 effort。块间没有写冲突就并行派；有共享文件或共享板子就串行。
4. 子代理返回后由你验收，不只看它自报：读改动、跑能独立跑的检查（编译、静态检查、headless 自测）、看 `run_tool.py` 日志与证据文件。不达标就带着原 brief 和这次证据派新的子代理返工，不把旧子代理续着聊。
5. 板级动作的纪律：只通过 `run_tool.py` 执行已登记动作；每次动作前确认它满足 base-gate（如编译通过 + 基础自检通过），确认 T 依赖已确认、身份级别允许（`unbound` 只放行链路标识确认、`read_uid`（`uid_quality≠none` 时）和探针枚举）。`protection_check` 触发就是真实故障，停下查清再继续。`safe_stop` 失败就停掉全部硬件动作并要求用户立即断电。
6. 执行中产出写进 `.agents/local/<slug>.json`（进度、消息）和 `.agents/evidence/`；低危动作新增、`mcp_readonly` 增删记进合同日志并在汇报时告知用户。用 `show-me-your-work` 的 `log.py` 记审计行（`done:` / `blocked-physical:` / `downgraded:`）。
7. 遇到与方案不符：细节差异写 `changes.md` 后继续；影响安全包络、验收标准、架构或接口，立刻停下按 `../references/execution.md` 的 re-plan 办（回 `drafting`/`awaiting-user`、撤销归档旧合同、重新自检批准），不自己改 plan.md 或 safety。
8. 中途用户决定放弃：写 `abandoned`，`hardware` 合同 `--revoke` 并 `--archive`。
9. 导出不可逆动作：预授权范围内的按 `action_id` + 精确参数值走 `run_tool.py` 执行；未预授权的停在动手前单独问用户（做什么、为什么、不可逆后果），同意后 `--authorize-irreversible` 再执行，不同意记 `blocked-physical:` 继续做别的。
10. 全部单元完成、自动验收项跑完后，走 [`deliver-for-acceptance.md`](deliver-for-acceptance.md)。

**回复：** 完成了哪些单元及证据路径、被阻塞或降级的项、剩余待验收项、下一步。
