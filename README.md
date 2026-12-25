# embstack

嵌入式开发工作流插件，面向 Claude Code。适用于裸机 MCU、嵌入式 RTOS、嵌入式 Linux 以及上位机软件。

**先运行 `/embstack:setup-embstack`**：检查环境、配置子代理模型路由、生成全局协作规范 `~/.claude/rules/embstack.md`（含方案阶段可写文件清单）。

## 安装

```bash
/plugin marketplace add <仓库路径>
/plugin install embstack@embstack
```

装好后运行 `/embstack:setup-embstack`，然后新开一个会话开始使用；日常入口是 `/embstack:embedded-mode`，方案阶段也可以用 `/embstack:design-assisted` 或 `/embstack:design-wish`。

## 说明

- 插件只放通用流程与规范，芯片、工具链、探针、寄存器、地址等具体信息放在各项目 `.agents/skills/verify-<target>/` 的验证技能里。
- 涉及真板的动作走 `run_tool.py` 登记的脚本，并受方案里的安全包络约束。

## 维护

- 版本号规则 `0.x.y`：较大框架/流程/架构改动 x+1 且 y 置零，小更新 y+1；最前面的大版本号只有用户能改。AI 在 `dev` 提交时按规则同步更新 `plugins/embstack/.claude-plugin/plugin.json` 与 `.claude-plugin/marketplace.json`（metadata 与 plugins[0] 两处）。

## 许可

MIT，见 [LICENSE](./LICENSE)。本项目源自 [pstack](https://github.com/cursor/plugins/tree/main/pstack)（作者 Lauren Tan），保留其 MIT 许可与版权声明。
