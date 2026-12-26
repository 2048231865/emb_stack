# 先确认你在哪个 harness 里

harness 指运行本插件的宿主工具。技能正文统一用 Claude Code 的叫法，到别的 harness 里按对照表换成那边的工具、路径和环境变量。每个会话读一次对应的说明就够。

| 你有的工具 | harness | 读这份 |
| --- | --- | --- |
| `Bash`、`Read`、`Agent` | Claude Code | [claude-code.md](claude-code.md) |
| `run_command`、`read_file`、`invoke_subagent` | Antigravity | [antigravity.md](antigravity.md) |
| `exec` 或 `exec_command`、`apply_patch`、`spawn_agent` | Codex | [codex.md](codex.md) |

按你手里的工具判断，不要按环境变量判断：从一个 harness 里启动另一个时，两边的变量会同时存在。

都对不上时，告诉用户这个 harness 还没有适配，烧录守卫不会生效，并且不要做板级动作。
