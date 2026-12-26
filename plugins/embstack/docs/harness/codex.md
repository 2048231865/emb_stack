# embstack 在 Codex 里的安装与运行

面向 Codex CLI 和桌面端；IDE 扩展不支持插件。下文的 `<插件根>` 指同时含有 `skills/`、`scripts/`、`hooks/`、`references/` 和 `docs/` 的目录，`~/.codex` 在设置了 `CODEX_HOME` 时换成该目录。

## 安装

需要 Python 3 和 Git。

```
codex plugin marketplace add 2048231865/emb_stack
codex plugin add embstack@embstack
```

用本地仓库时，第一条的参数换成仓库绝对路径。装好后还有两步，缺一不可：

1. **信任 hook。** CLI 里输入 `/hooks`，桌面端打开 Settings > Hooks，审核并信任 embstack 的条目。**没信任时守卫会被静默跳过，烧录命令照常执行。** 每次更新插件后都要重新信任。
2. 输入 `$embstack:setup-embstack`，完成后新开一个会话。

更新：仓库是远程的先运行 `codex plugin marketplace upgrade embstack`，再重跑 `codex plugin add embstack@embstack`，然后重新信任 hook，并重跑 setup 更新角色文件。

## 名称对照

技能正文用的是 Claude Code 的叫法，按下表换。

| 技能里的写法 | 在 Codex 里 |
| --- | --- |
| 用户输入 `/embstack:<名>` | `$embstack:<名>`。给用户写命令时也用这个写法 |
| `$ARGUMENTS` | 不会替换。参数就是用户写在 `$embstack:<名>` 后面的文字 |
| `Read` | 用命令读文件。Windows 上必须写 `Get-Content -Encoding utf8`，否则中文是乱码。输出被截断时分段续读，不要跳过 |
| `Write`、`Edit` | `apply_patch` |
| `Bash` | 命令工具（`exec_command`）。Windows 上是 PowerShell，不是 Bash，命令按 PowerShell 写 |
| `Glob`、`Grep` | 命令里用 `rg` |
| `Agent`、`Task` | `spawn_agent`，见“子代理” |
| `subagent_type` | `agent_type` |
| `embstack:embedded-agent` | `agent_type: "embstack_embedded"` |
| `general-purpose`、`generalPurpose` | `agent_type: "worker"` |
| `Explore`、`readonly: true` | `agent_type: "explorer"`，brief 里写明不改文件 |
| `AskUserQuestion`、`AskQuestion` | 用正文里的编号问题 |
| `WebSearch`、`WebFetch` | 网页搜索工具 |
| `Skill` 工具 | 没有。同样用绝对路径读 `SKILL.md` |
| `mcp__<服务>__<工具>` | 同样的写法，但服务名前缀可能和 Claude Code 里不同。`verify.json` 的 `mcp_readonly` 只比对工具名 |
| `CLAUDE_CODE_SESSION_ID` | `CODEX_SESSION_ID`，见“会话标记” |
| `~/.claude/rules/embstack.md` | `~/.codex/AGENTS.md` 里 `embstack:begin` 到 `embstack:end` 之间的一段 |
| `~/.claude/CLAUDE.md`、项目 `CLAUDE.md` | `~/.codex/AGENTS.md`、项目 `AGENTS.md`。`CLAUDE.md` 不会被加载 |
| `~/.claude/skills/`、`.claude/skills/` | `~/.agents/skills/`、`.agents/skills/` |
| `~/.claude/projects/<slug>/<session>.jsonl` | `~/.codex/sessions/<年>/<月>/<日>/rollout-*.jsonl`。目录不按项目分，只读能确认属于本项目的会话 |
| `settings.json` 的 `permissions.allow` | 没有对应项，见“沙箱与批准” |
| `CLAUDE_CONFIG_DIR` | `CODEX_HOME` |
| `installed_plugins.json` | 没有对应项，插件在 `~/.codex/plugins/cache/embstack/embstack/<版本>/` |
| 开 todolist | `update_plan` |

表里没有的字段直接省略，并说明一句。没有对应功能的步骤跳过，在回复里写明跳过了什么和原因。

## 沙箱与批准

Codex 默认的沙箱把项目里的 `.agents/` 设为只读，而 embstack 的方案、会话标记和证据都在那里。

- 写 `.agents/` 被拒时，对这次写入请求批准，不要改写到别的目录，也不要跳过。
- **`preflight.py start` 没跑通、会话标记没写成功，就不要往下做。** 守卫靠它生效。请求批准后仍写不进去时停下告诉用户。
- `run_tool.py` 要写 `.agents/` 并访问探针和串口，在沙箱外执行：按 Codex 的提示请求批准，说明要跑哪个动作。不要因为沙箱报错改用别的命令直接操作板子。
- 不要替用户改 `config.toml`。用户嫌批准太多时，告诉他可以自己加下面这段：它让补丁能直接写 `.agents/`，命令写入在部分 Windows 沙箱模式下仍需批准。

```toml
default_permissions = "embstack"

[permissions.embstack]
extends = ":workspace"

[permissions.embstack.filesystem.":workspace_roots"]
".agents" = "write"
```

## 会话标记

由 `preflight.py start --harness codex` 写入 `.agents/local/sessions/<session_id>.json`，输出里的 `session.id` 是它用的会话 ID，拿不到时会写进 `problems`。这个脚本要写 `.agents/`，默认沙箱里会被拒，运行时直接请求批准，在沙箱外执行。

它读的是 `CODEX_SESSION_ID`。手动核对时也看这个，不要用 `CODEX_THREAD_ID`：子代理里它是子代理自己的 ID，`CODEX_SESSION_ID` 始终指向主会话，守卫和 `run_tool.py` 都按它匹配。

## 子代理

- 实施子代理用 `spawn_agent`，`agent_type: "embstack_embedded"`。这个角色由 setup 写到 `~/.codex/agents/embstack-embedded-agent.toml`；列表里没有它时，改用 `worker`，在 brief 首行照常要求先读 `worker.md`，并提醒用户重跑 setup。
- 角色行写了模型或强度时，传 `model`、`reasoning_effort`，并且必须同时传 `fork_turns: "none"`。值是 `inherit` 时两个都省略。
- 派出后用等待工具取回结果再继续。每次派出时告诉用户数量、模型和强度。
- 子代理里的命令同样过守卫。板级动作照样只走 `run_tool.py`。
- 只有同一家供应商的模型可用时，评审结论标注“同模型自查”。

## hook

`.codex-plugin/plugin.json` 指向 `harness/codex/hooks.json`，两处都由 `hooks/guard_codex.py` 处理：

| 事件 | 作用 |
| --- | --- |
| `PreToolUse`，命令和 MCP 工具 | 拦截绕开 `run_tool.py` 的烧录、擦除、调试命令，以及会改变板子或探针状态的 MCP 工具 |
| `SessionStart`，`compact` | 上下文压缩后提示重读当前方案和正在用的技能 |

- 生效条件和放行范围与 Claude Code 相同，见 [claude-code.md](claude-code.md) 的“hook”一节。
- 被拦时不要换写法绕过。把动作登记进 `verify.json`，再用 `run_tool.py` 执行。
- 拦不住的情况：hook 没有信任、没有 Python、向已经在运行的命令写输入。守卫只防误操作，不是安全边界。

## setup 差异

- `setup_rules.py` 的每个子命令都加 `--harness codex`。规则写进 `~/.codex/AGENTS.md` 里 embstack 自己的一段，不动其余内容；`rules_content` 照常写，标记由脚本加。备份在 `~/.codex/embstack-backup/`。
- `preview` 还会返回 `extra_files`，里面是实施子代理的角色文件，和规则的差异一起给用户看。
- 规则全文里的 `/embstack:<名>` 写成 `$embstack:<名>`，规则文件的位置写成上面这个。
- 冲突检查的对象是 `~/.codex/AGENTS.md` 里 embstack 段以外的内容，以及项目 `AGENTS.md`。用户授权修改前者时照常写进 `conflict_edits`，差异会并进 `rules_diff`。
- 没有 `settings.json` 放行项，跳过“可选设置”，不写 `settings_allow`。
- 角色行的值写 `inherit` 或 `<模型> / effort=<档位>`，模型名以本机 Codex 能用的为准。
- 收尾时跑一次守卫自测（见“自检”），没通过就写明配置没有完成，并按下面说明让用户重新信任 hook。

## 自检

```
python <插件根>/scripts/static_check.py
```

守卫自测：单独运行 `embstack-guard-selftest`。

- 被拒绝，并写明“本会话在保护范围内”：通过。
- 被拒绝，但写着不在保护范围内：hook 正常，会话标记没写或没被认到。在项目根目录跑 `preflight.py start --harness codex` 再重测。
- 命令真的执行了（提示找不到命令）：hook 没有生效。最常见的原因是没有信任，或插件更新后脚本变了、原来的信任失效。让用户重新信任（CLI 里 `/hooks`，桌面端 Settings > Hooks）后再测；仍不行就检查 Python 是否可用。
