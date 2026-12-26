# embstack

嵌入式开发工作流插件，支持 Claude Code、Antigravity 和 Codex。适用于裸机 MCU、嵌入式 RTOS、嵌入式 Linux 以及上位机软件。

**先运行 `/embstack:setup-embstack`**：检查环境、配置子代理模型路由、生成全局协作规范（含方案阶段可写文件清单）。规范文件在 Claude Code 里是 `~/.claude/rules/embstack.md`，在 Antigravity 里是 `~/.gemini/config/rules/embstack.md`，在 Codex 里是 `~/.codex/AGENTS.md` 中的一段。

## 安装

```bash
/plugin marketplace add <仓库路径>
/plugin install embstack@embstack
```

装好后运行 `/embstack:setup-embstack`，然后新开一个会话开始使用；日常入口是 `/embstack:embedded-mode`，方案阶段也可以用 `/embstack:design-assisted` 或 `/embstack:design-wish`。

## 使用方法

**准备**：Claude Code（桌面端或命令行）、Python 3、Git；Windows 需要 Git Bash。

**安装**：在 Claude Code 里执行：

```
/plugin marketplace add https://github.com/2048231865/emb_stack.git
/plugin install embstack@embstack
```

**在 Antigravity 里安装**（App 和 `agy` 命令行通用）：需要 Python 3 和 Git，不需要 Git Bash。没有 Python 时烧录守卫不会拦截任何命令。在终端里执行：

```
git clone https://github.com/2048231865/emb_stack.git
agy plugin install <仓库路径>/plugins/embstack
```

命令和用法与 Claude Code 相同，差异与守卫自检见 [Antigravity 说明](plugins/embstack/docs/harness/antigravity.md)。

**在 Codex 里安装**（CLI 和桌面端通用）：需要 Python 3 和 Git。在终端里执行：

```
codex plugin marketplace add 2048231865/emb_stack
codex plugin add embstack@embstack
```

装好后**必须信任 hook**（CLI 输入 `/hooks`，桌面端在 Settings > Hooks），否则烧录守卫不会生效；每次更新插件后都要重新信任。setup 和 embedded-mode 会运行一次守卫自测，发现没生效会告诉你。Codex 里的命令用 `$` 开头，例如 `$embstack:setup-embstack`。沙箱、批准和守卫自检见 [Codex 说明](plugins/embstack/docs/harness/codex.md)。

**首次配置**：新开会话运行 `/embstack:setup-embstack`。它会检查环境、配置各角色子代理的模型与推理预算、生成全局规则 `~/.claude/rules/embstack.md`（协作规范、方案阶段可写文件清单、模型路由），并对当前项目询问是否生成验证技能 `verify-<target>`。

验证技能 `verify-<target>`的作用是建立项目的验收手段与验收标准，建议在完整使用embedded-mode开发完成一个任务后再生成验证技能。

如果不知道该如何使用插件，使用`/embstack:embedded-help`来获取帮助。

**如何开始一个任务**：

```
/embstack:embedded-mode 使用模式：AI辅助开发/AI许愿
（然后正常提需求就好了，例如：）
我要给 <板子/项目> 加 <需求>，验收标准是 <怎么算做完>
```

项目里还没有已批准方案时，会先进入方案阶段：AI 复述需求、给出编号问题，先查资料、做一次性原型、比较候选方案，再写方案并自检，最后口头汇报请你批准。除了口头说明模式，也可以直接显式调用skill：想让 AI 主导方案就用 `/embstack:design-wish`；想逐项拍板就用 `/embstack:design-assisted`。

**批准后**：AI 在同一会话交接执行，按方案拆分任务、派实施子代理、跑测试和板测（涉及真板的动作受方案安全包络和授权合同约束），完成后写验收报告交你确认。验收通过、返工或放弃由你决定；合并、推送、打标签由你自己做。

**其他常用命令**：

| 命令 | 用途 |
| --- | --- |
| `/embstack:embedded-help` | 使用帮助、场景选技能、出错怎么修 |
| `/embstack:create-verification-skill` | 为板子/目标创建 `verify-<target>` 验证技能 |
| `/embstack:setup-embstack` | 重新配置全局规则（覆盖 `~/.claude/rules/embstack.md`） |

## 说明

- 插件只放通用流程与规范，芯片、工具链、探针、寄存器、地址等具体信息放在各项目 `.agents/skills/verify-<target>/` 的验证技能里。
- 涉及真板的动作走 `run_tool.py` 登记的脚本，并受方案里的安全包络约束。
- 验证技能需要勤加维护，建议至少每天运行一次 `/maintain-verification-skill`

## 维护

- 版本号规则 `0.x.y`：较大框架/流程/架构改动 x+1 且 y 置零，小更新 y+1；最前面的大版本号只有用户能改。AI 在 `dev` 提交时按规则同步更新 `plugins/embstack/.claude-plugin/plugin.json`、`plugins/embstack/.antigravity-plugin/plugin.json`、`plugins/embstack/.codex-plugin/plugin.json` 与 `.claude-plugin/marketplace.json`（metadata 与 plugins[0] 两处），漏改时 `static_check.py` 会报错。
- 技能正文只有一份，各 harness（宿主工具）的差异放在清单、hook 入口、子代理定义和 `plugins/embstack/docs/harness/`。新增 harness 的步骤见 [方案第 12.6 节](docs/plan.md)。

## 许可

MIT，见 [LICENSE](./LICENSE)。本项目源自 [pstack](https://github.com/cursor/plugins/tree/main/pstack)（作者 Lauren Tan），保留其 MIT 许可与版权声明。
