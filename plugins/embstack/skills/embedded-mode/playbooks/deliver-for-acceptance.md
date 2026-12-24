### 交付验收

**你负责把交付物交到人手里。验收分两半：能自动跑的先跑完，跑不了的列成人工项。** 只在 `executing` 状态做这一步；做完才写 `acceptance-pending`。

1. 对照 `plan.md` 的验收标准逐条过：`[硬门禁]` 必须有出处和证据（测试输出、编译结果、日志、测量数据、`file:line` 或手册页码），缺证据的不能算过；`[观测]` 写清观测到的现象。逐条记进 `acceptance.md`。
2. 跑能自动跑的项：编译、单元测试、headless 自测、协议黄金字节向量、`software` target 的本机命令、`hardware` target 的只读查询（在 `run_tool.py` 允许的范围内）。结果连同命令和输出路径写进 `acceptance.md`。
3. 需要人做的硬件项单列一节：上电顺序、要观测的信号/波形/仪表读数、要操作的拨码或跳线、预期现象与判据、失败时该记什么。写清哪些是安全相关（如 `safe_stop` 是否有效、保护是否触发）。
4. 写未覆盖项与已知缺陷：没验证的边界、降级交付（`downgraded:`）、`blocked-physical:` 项、仍处于 T 的待实测阈值、`link-only` 执行记录（含 `uid_quality=none` 与 UID 读不到/weak 的降级）、`verify.json` 里未预授权的不可逆动作。不拿"应该没问题"糊过去。
5. 把 `acceptance.md` 写到 `.agents/plans/<slug>/acceptance.md`，然后写 `state.json` `status: acceptance-pending`（`next_step` 写清等谁验收什么）。
6. 该门禁点提交 `state.json` 与 `acceptance.md`（按项目 Git 规范，不加 AI 署名，不推送到远端）。`hardware` 合同保持 active，但此后 `run_tool` 只允许 `safe_stop`、只读动作和身份复读。
7. 口头向用户汇报：自动项结果、待人工项清单、未覆盖项、已知缺陷、验收路径。用户随后通过/返工/放弃，按 `../references/execution.md` 的验收小节写状态、归档合同。
8. 合入 dev、推送、打标签都由用户决定，你不做。

**回复：** `acceptance.md` 路径、自动项通过情况、待人工硬件项条数、未覆盖项与已知缺陷、下一步等用户做什么。
