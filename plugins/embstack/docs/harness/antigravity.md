# embstack 在 Antigravity 里的安装与运行

面向 Antigravity App，CLI（`agy`）通用。下文的 `<插件根>` 指同时含有 `skills/`、`scripts/`、`hooks/`、`references/` 和 `docs/` 的目录。

## 安装

需要 Python 3 和 Git。**没有 Python 时守卫不会拦截任何命令**，因为 Antigravity 会放行启动失败的 hook。

```
git clone https://github.com/2048231865/emb_stack.git
agy plugin install <仓库路径>/plugins/embstack
```

也可以把 `plugins/embstack` 整个目录复制到 `~/.gemini/config/plugins/embstack`。装好后运行 `/embstack:setup-embstack`，再新开一个对话。

放在仓库 `.agents/plugins/` 里的插件，要先信任该工作区，hook 和子代理才会加载；装在全局目录的不受影响。

## 名称对照

技能正文用的是 Claude Code 的叫法，按下表换。

| 技能里的写法 | 在 Antigravity 里 |
| --- | --- |
| `Read` | `read_file` |
| `Write`、`Edit` | `write_file`、`edit_file` |
| `Bash` | `run_command`。Windows 上是 PowerShell，不是 Bash，命令按 PowerShell 写 |
| `Glob`、`Grep` | `run_command` 里用 `rg`，或派 `research` 子代理 |
| `Agent`、`Task` | `invoke_subagent`，见“子代理” |
| `subagent_type` | `TypeName` |
| `embstack:embedded-agent` | `TypeName: "embedded-agent"` |
| `general-purpose`、`generalPurpose` | 能写：`TypeName: "self"`；只读：`TypeName: "research"` |
| `Explore`、`readonly: true` | `TypeName: "research"` |
| `AskUserQuestion`、`AskQuestion` | `ask_question`。默认用正文里的编号问题，用户明确要求时才用弹窗 |
| `WebSearch`、`WebFetch` | `search_web` |
| `Skill` 工具 | 没有。同样用绝对路径读 `SKILL.md` |
| `mcp__<服务>__<工具>` | `call_mcp_tool`，参数 `ServerName`、`ToolName` |
| `CLAUDE_CODE_SESSION_ID` | `ANTIGRAVITY_ROOT_CONVERSATION_ID`，见“会话标记” |
| `~/.claude/rules/embstack.md` | `~/.gemini/config/rules/embstack.md` |
| `~/.claude/CLAUDE.md`、项目 `CLAUDE.md` | `~/.gemini/GEMINI.md`、`~/.gemini/config/rules/*.md`、项目 `AGENTS.md`。`CLAUDE.md` 不会被加载 |
| `~/.claude/skills/`、`.claude/skills/` | `~/.gemini/config/skills/`、`.agents/skills/` |
| `~/.claude/projects/<slug>/<session>.jsonl` | `~/.gemini/antigravity/brain/<对话 ID>/.system_generated/logs/transcript.jsonl`（CLI 是 `~/.gemini/antigravity-cli/`）。目录不按项目分，只读能确认属于本项目的对话 |
| `settings.json` 的 `permissions.allow` | 没有对应项，在 App 的权限设置里调 |
| `CLAUDE_CONFIG_DIR`、`installed_plugins.json` | 没有对应项，插件固定在 `~/.gemini/config/plugins/embstack` |
| 开 todolist | 有任务清单工具就用，否则在回复里维护清单 |
| 计划模式（plan） | `plan` 模式。同样要先切到能写文件的模式，方案才能落盘 |

表里没有的字段直接省略，并说明一句。没有对应功能的步骤跳过，在回复里写明跳过了什么和原因。

## 会话标记

由 `preflight.py start --harness antigravity` 写入 `.agents/local/sessions/<session_id>.json`，输出里的 `session.id` 是它用的会话 ID，拿不到时会写进 `problems`。沙箱里写 `.agents/` 可能被拒，按输出的提示请求批准后在沙箱外重跑。守卫和 `run_tool.py` 都按这个会话 ID 匹配，标记写错守卫就不会生效。

手动取会话 ID 时用 `ANTIGRAVITY_ROOT_CONVERSATION_ID`（PowerShell 是 `$env:ANTIGRAVITY_ROOT_CONVERSATION_ID`）。必须取带 `ROOT` 的那个：子代理有自己的对话 ID，`ROOT` 始终指向主对话。

`<项目根>/.agents/skills/verify-<target>/` 会被 Antigravity 直接识别成技能，不需要 `.claude/skills/` 下的指针。项目同时给 Claude Code 用时，指针照样保留。

## 子代理

- 实施子代理用原生 `invoke_subagent`：`TypeName: "embedded-agent"`、`Model: "inherit"`。它在后台运行，完成后用消息返回结果；等结果回来再继续，不要当它没派出去。
- 自己写子代理定义时必须列出 `tools`。不写就没有执行命令和写文件的工具。不要把 `call_mcp_tool` 写进去：写了子代理无法启动，MCP 工具会自动提供。
- 原生子代理只能选 `inherit`、`flash`、`pro` 这类档位，不能指定厂商、型号或 effort。规则文件的角色行因此有两种值：
  - `inherit`：用原生子代理，跟随当前对话的模型；
  - `<后端>:<模型> / effort=<档位>`，后端是 `codex`、`claude` 或 `agy`：先 Read `<插件根>/harness/antigravity/cli-dispatch/SKILL.md`，照它调 `<插件根>/harness/antigravity/cli-dispatch/scripts/run_cli.py`。脚本随插件自带，对应后端的 CLI 没装或没登录时改用 `inherit`，并告诉用户。
- **经外部 CLI 派出的子代理不做板级动作。** 它们不经过本插件的守卫。只派它们写代码、编译、调研和评审，brief 里写明“不烧录、不连探针、不开串口、不调用会改变板子的 MCP 工具”。
- 板级动作由主代理或原生子代理执行，只走 `run_tool.py`。原生子代理的命令如果因沙箱碰不到探针或串口，改由主代理执行，不要关沙箱。
- 每次派出时告诉用户数量、模型和 effort。评审只有同一家供应商的模型可用时，结论标注“同模型自查”。

## hook

插件根的 `hooks.json` 自动生效，在 `run_command` 和 MCP 调用前运行 `hooks/guard_antigravity.py`，拦截绕开 `run_tool.py` 的烧录、擦除、调试命令。子代理里的调用同样会拦。

- 生效条件和放行范围与 Claude Code 相同，见 [claude-code.md](claude-code.md) 的“hook”一节。
- 被拦时不要换写法绕过。把动作登记进 `verify.json`，再用 `run_tool.py` 执行。
- 拦不住的情况：没有 Python、`run_workflow` 脚本里启动的程序、向已经打开的终端写输入。守卫只防误操作，不是安全边界。
- 没有上下文压缩提醒。上下文被压缩后，先重读当前方案的 `plan.md`、`state.json` 和正在用的技能文件，再继续。

## setup 差异

- 规则写到 `~/.gemini/config/rules/embstack.md`，备份在 `~/.gemini/config/embstack-backup/`。`setup_rules.py` 的每个子命令都加 `--harness antigravity`，`rules_content` 照常不带头部，脚本会自动加上让规则始终生效的头部。
- 冲突检查的对象是 `~/.gemini/config/rules/` 下的其他规则、`~/.gemini/GEMINI.md`、项目 `AGENTS.md`。
- 没有 `settings.json` 放行项，跳过“可选设置”，不写 `settings_allow`。
- 角色行的值写 `inherit` 或 `<后端>:<模型> / effort=<档位>`，派法见“子代理”。规则第 3 节开头补一句：“`<后端>:<模型>` 经外部 CLI 派出，后端是 `codex`、`claude`、`agy`；这类子代理不做板级动作。”用户已有的规则里写了各角色用什么模型，就拿来预填。

## 自检

```
agy plugin validate <插件根>
python <插件根>/scripts/static_check.py
```

守卫自测：单独运行 `embstack-guard-selftest`。

- 被拒绝，并写明“本会话在保护范围内”：通过。
- 被拒绝，但写着不在保护范围内：hook 正常，会话标记没写或没被认到。在项目根目录跑 `preflight.py start --harness antigravity` 再重测。
- 命令真的执行了（提示找不到命令）：hook 没有加载。确认插件装在 `~/.gemini/config/plugins/embstack`、Python 可用，重启 App 后再测。
