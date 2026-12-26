# embstack 在 Claude Code 里的安装与运行

适用于 Claude Code 桌面端和命令行，Windows 与 Linux。其他 harness 见 [index.md](index.md)。下文的 `<插件根>` 指同时含有 `skills/`、`scripts/`、`hooks/`、`references/` 和 `docs/` 的目录。

## 安装

需要 Python 3（`python3`、`py -3`、`python` 任意一个能运行）、Git 和 bash（Windows 上用 Git Bash）。守卫和 `run_tool.py` 都依赖 Python，脚本只用标准库。

```
/plugin marketplace add <仓库路径>
/plugin install embstack@embstack
```

安装后运行 `/embstack:setup-embstack`，再新开一个会话，全局规则 `~/.claude/rules/embstack.md` 才会加载。设置了 `CLAUDE_CONFIG_DIR` 时，本文所有 `~/.claude` 都换成该目录。

更新插件后，项目里 `verify-<target>/scripts/run_tool.py` 仍是旧副本。它和 `verify.json.tool_sha256` 一致时可以继续用；想换成新版，用 **maintain-verification-skill** 重绑，不要手工覆盖。

## 入口

| 用户输入 | 作用 |
| --- | --- |
| `/embstack:embedded-mode` | 日常入口。按 `.agents/plans/*/state.json` 续做；没有方案时进入设计 |
| `/embstack:design-assisted` | 直接进入 AI 辅助设计，用户逐项拍板 |
| `/embstack:design-wish` | 直接进入 AI 许愿设计，AI 定架构，一次确认 |
| `/embstack:setup-embstack` | 配置全局规则；加 `--remove` 移除 |

## 加载技能

- 所有技能都设了 `disable-model-invocation: true`。`/embstack:<名>` 只给用户输入，`Skill` 工具会拒绝它们。
- 主代理要执行某个技能时，用绝对路径 Read `<插件根>/skills/<名>/SKILL.md` 并照做。技能正文写“the **name** skill”或“某某技能”时，也是这个意思。
- 插件根从正在读的 SKILL.md 往上推两级；不确定时运行 `python <插件根>/scripts/resolve_plugin_root.py`。
- 经 Read 加载的正文不会做变量替换，也不会应用 frontmatter 里的工具授权，所以插件技能不使用 skill 变量，也不依赖工具授权字段。唯一例外是 `setup-embstack`，它只由用户用 slash 命令调用。
- 经 Read 加载的正文在上下文压缩后不会自动回来，要重新 Read。压缩提醒 hook 会提示读哪几份。

## 子代理

| 用途 | `subagent_type` |
| --- | --- |
| 实施、测试 | `embstack:embedded-agent` |
| 只读评审（`arena` 交叉裁判、`interrogate` 对抗者、日志自查） | `general-purpose` 加只读 brief（brief 写明不改文件，`Bash` 只做只读命令） |
| 只读搜索 | `Explore` |
| 其他 | `general-purpose` |

- 模型和 effort 读 `~/.claude/rules/embstack.md` 的角色行（实施子代理、调研子代理、方案与判断）。值是 `inherit`、角色行缺失或文件不存在时，省略 `model`。
- 只传 `Agent` 工具 schema 里有的字段和允许的值。schema 没有 `effort` 就不传。
- 每次派出时告诉用户 model 和 effort。只有同一家供应商的模型可用时，评审结论标注“同模型自查”。
- 子代理默认在后台运行，结束后会通知。每个任务派一个全新的子代理。
- 所有子代理共用同一个工作目录。并行任务不改同一批文件，同一个 target 同一时刻只跑一个板级动作。

## hook

插件自带 `hooks/hooks.json`，安装后自动生效，不需要改 `settings.json`。

| 事件 | 作用 |
| --- | --- |
| `PreToolUse`，`Bash`、`PowerShell` | `guard.sh` 调 `guard_debug_tools.py`，拦截绕开 `run_tool.py` 的烧录、擦除、调试命令 |
| `PreToolUse`，`mcp__.*` | 同一个守卫，拦截会改变板子或探针状态的 MCP 工具 |
| `SessionStart`，`compact` | `compact_reminder.py` 提示重读当前方案和正在用的技能 |

**什么时候生效。** 要同时满足两个条件，否则一律放行：

- 项目里有 `.agents/plans/`、`.agents/skills/verify-*` 或 `.agents/contracts/` 之一；
- `.agents/local/sessions/<session_id>.json` 匹配当前会话或它的子会话。hook 拿不到会话 id 时，只看上一条。

**放行哪些命令。**

- 项目里 `.agents/skills/verify-*/scripts/run_tool.py`，且哈希等于 `verify.json.tool_sha256`；
- 插件目录里 `run_tool.py` 的合同子命令（`--create`、`--confirm-probe`、`--set-bench`、`--revoke`、`--archive`）；
- `--version`、`--help` 和真正只读的命令，例如 `adb devices`、`fastboot getvar`；
- `verify.json.mcp_readonly` 里的 MCP 工具。会改变状态的工具名即使误列进去也照样拦。

**被拦时怎么办。** 不要换写法绕过。把动作登记进 `verify.json`，再用 `run_tool.py` 执行。登记和授权规则见 `<插件根>/skills/embedded-mode/references/execution.md`。

**缺 Python 或守卫出错时。** 原始命令像烧录或调试工具就拒绝，其他命令放行并警告。

守卫用来防误操作，不是安全边界。它只解析直接命令、常见包装器和脚本的浅层内容，拦不住任意间接调用。

## 权限模式

- 计划模式（plan）不允许写文件，方案落盘会失败。开始设计前先切到允许写文件的模式。
- 提问默认直接在对话正文给纯文本编号问题，不主动调用 `AskUserQuestion`；只有用户明确要求用弹窗时才用（`-p` 模式没有该工具，自然走纯文本）。

## 路径

| 内容 | 位置 |
| --- | --- |
| 方案与状态 | `.agents/plans/<slug>/` |
| 授权合同（本机，不提交） | `.agents/contracts/active/`、`.agents/contracts/archive/` |
| 证据（本机，不提交） | `.agents/evidence/` |
| 会话标记、合同摘要、探针锁（本机，不提交） | `.agents/local/` |
| 项目验证技能 | `.agents/skills/verify-<target>/`，指针在 `.claude/skills/verify-<target>/SKILL.md` |
| 全局规则 | `~/.claude/rules/embstack.md` |
| 会话记录 | `~/.claude/projects/<项目目录名>/<session>.jsonl`，目录名是项目绝对路径把非字母数字字符换成 `-`。子代理的记录在 `<session>/subagents/`。只读本项目的目录 |

## 名称对照

部分通用技能沿用了别的工具的叫法，按下表换成 Claude Code 的。

| 技能里的写法 | 在 Claude Code 里 |
| --- | --- |
| `Task` | `Agent` |
| `AskQuestion` | `AskUserQuestion`；默认用纯文本编号问题，仅用户明确要求时用弹窗 |
| 开 todolist | 会话提供待办工具就用它，否则在回复里维护清单 |
| `generalPurpose` | `general-purpose` |
| `readonly: true` | `Explore`。它仍有 `Bash`，brief 里写明不改文件，事后看 `git status` |
| `environment`、`run_in_background` | 省略 |
| `resume` | 派新子代理，把需要的结论写进 brief |
| 不在 `Agent` schema 里的模型名 | 按上文角色行选；没有角色行就省略 `model` |

表里没有的字段直接省略，并说明一句。Claude Code 没有对应功能的步骤跳过，在回复里写明跳过了什么和原因，然后继续。

## 自检

```
python <插件根>/scripts/static_check.py
```

检查插件结构、技能清单、frontmatter、残留字符串、链接和 schema。加 `--project <项目根>` 检查某个项目的 `.agents/` 目录，加 `--verify <verify-<target> 目录>` 检查一份验证技能并列出白名单与动作登记的差集。

守卫自测：单独运行 `embstack-guard-selftest`。

- 被拒绝，并写明“本会话在保护范围内”：通过。
- 被拒绝，但写着不在保护范围内：hook 正常，会话标记没写或没被认到。在项目根目录跑 `preflight.py start --harness claude-code` 再重测。
- 命令真的执行了（提示找不到命令）：hook 没有加载。确认插件已启用，装完或更新后要新开会话；Windows 上还要有可用的 bash。
