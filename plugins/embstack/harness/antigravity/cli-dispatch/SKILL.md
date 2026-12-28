# cli-dispatch：用外部 CLI 派出跨厂商子代理

本文只讲怎么调用同目录下的 `scripts/run_cli.py`，不规定任何默认模型。哪个角色用什么模型只由全局规则文件的角色行决定，派法与限制见 [Antigravity 说明](../../../docs/harness/antigravity.md) 的“子代理”一节。

脚本只依赖 Python 3.10+ 标准库，Windows 与 Linux 通用；按需安装并登录 `codex`、`claude`、`agy` 中要用的后端。下文的 `<本目录>` 指本文件所在目录，调用时换成绝对路径。

## 调用

Windows PowerShell 用 `python`，Linux 用 `python3`。长 prompt 先写进临时文件，用 `--prompt-file` 传入。

```powershell
python "<本目录>\scripts\run_cli.py" --backend codex --mode readonly `
  --model <模型> --effort <档位> --cwd <目标目录> --prompt-file <prompt.txt> --json
```

```bash
python3 "<本目录>/scripts/run_cli.py" --backend claude --mode readonly \
  --model <模型> --effort <档位> --cwd <目标目录> --prompt-file <prompt.txt> --json
```

| 参数 | 说明 |
| --- | --- |
| `--backend` | 必填：`codex`、`claude` 或 `agy` |
| `--mode` | `readonly`（默认）或 `write` |
| `--model`、`--effort` | 必填，写全局规则文件里该角色行的模型和档位；脚本没有内置默认值，缺了直接报错 |
| `--cwd` | 子代理的工作目录 |
| `--prompt-file` 或 `--prompt` | 任务说明；两者都不给时读 stdin |
| `--resume` | 仅 `agy` 后端：传上一轮返回的 `session_id` 继续对话 |
| `--timeout` | 超时秒数，默认 600 |
| `--json` | 输出一行 JSON：`ok`、`backend`、`mode`、`model`、`effort`、`session_id`、`returncode`、`result`、`error` |

三个后端的只读模式：

- `codex`：只读沙箱，能读和运行只读命令；
- `claude`：屏蔽旧版 `CLAUDE.md` 与插件干扰，只开放读文件、搜索和列目录；
- `agy`：只支持只读，只开放读文件和联网搜索，不能执行命令或写文件。需要翻目录、跑搜索时改用 `codex` 或 `claude` 的只读模式。

## 约束

1. 用户没有明确放行前只用 `--mode readonly`。方案讨论、评审、排查一律只读。
2. 不做板级动作：不烧录、不连探针、不开串口、不调用会改变板子状态的 MCP 工具。brief 里写明这一点。
3. 脚本会给自己启动的子进程设 `CLI_DISPATCH_CHILD=1`，子进程里再调 `run_cli.py` 会直接失败，防止递归。
4. 多个需要写盘的外部子代理同时运行时，各自给独立的目录，不要写同一批文件。
5. 每次派出，当轮回复里告诉用户数量、模型和 effort。
6. 规则文件里没有该角色的模型或 effort 时，停下来问用户，不要自己补默认值。
