---
name: setup-embstack
description: 配置 embstack：检查环境、设置子代理模型路由、生成全局协作规范与方案阶段可写文件清单，写入全局规则文件 embstack.md（Claude Code 与 Antigravity 各有落点）。只由用户通过 /embstack:setup-embstack 显式触发。
disable-model-invocation: true
---

# 配置 embstack

这个技能只由用户显式 `/embstack:setup-embstack` 调用。它把协作规范、子代理模型路由和方案阶段可写文件清单写进独立的全局规则文件 `~/.claude/rules/embstack.md`（如果设置了 `CLAUDE_CONFIG_DIR`，规则目录、插件清单和会话记录都跟随该目录）。**setup 自己的内容只写这个文件，不往 `CLAUDE.md` 写入，也不做块替换**；只有“冲突处理”得到用户单次授权时，才改用户授权的那几处差异。

**先确认 harness。** 按 [harness 说明](../../docs/harness/index.md) 判断你在哪个 harness 里。在 Antigravity 里有四处不同，其余照本文件做：

- 规则写到 `~/.gemini/config/rules/embstack.md`，备份在 `~/.gemini/config/embstack-backup/`。`setup_rules.py` 的每个子命令都加 `--harness antigravity`，`rules_content` 照常不带头部，脚本会自动加上让规则始终生效的头部。
- 冲突检查的对象换成 `~/.gemini/config/rules/` 下的其他规则、`~/.gemini/GEMINI.md`、项目 `AGENTS.md`。
- 没有 `settings.json` 放行项，跳过“可选设置”，不写 `settings_allow`。
- 角色行的值写 `inherit` 或 `<后端>:<模型> / effort=<档位>`。后一种只在用户装了 `cli-dispatch` 技能时提供；用户已有的规则里写了各角色用什么模型，就拿来预填。

参数从 `$ARGUMENTS` 读取：

- 为空：正常配置流程（可重复运行，每次整体覆盖 `embstack.md`）。
- `--remove`：删除规则文件，单独执行，不进配置流程。
- `--config-dir <路径>`：指定配置目录（等同 `CLAUDE_CONFIG_DIR`，透传给脚本）。

## 0. 先读模板

`embstack.md` 的文本骨架、各占位填写规则和冲突处理口径都在 `references/collaboration-spec.md`。动手前先按绝对路径 Read 它：`<插件根>/skills/setup-embstack/references/collaboration-spec.md`。插件根用 `<插件根>/scripts/resolve_plugin_root.py` 解析（读 `installed_plugins.json` 的 installPath，找不到按缓存目录查找）。

本技能要用到的脚本是 `<插件根>/scripts/setup_rules.py`，它负责差异计算、备份、原子写入和 `settings.json` 的 JSON 合并。技能本身不手写这些文件，统一交给脚本。

## 1. `--remove` 分支

`$ARGUMENTS` 含 `--remove` 时：

1. 运行 `python <插件根>/scripts/setup_rules.py remove`（需要时带 `--config-dir`）。
2. 把结果告诉用户：`embstack.md` 是否已删除；`~/.claude/embstack-backup/` 下有哪些备份，哪些当时经授权改过的文件可以按备份回退。
3. 到此结束，不做其他步骤。

## 2. 环境检查

依次确认三项，并把结果口头告诉用户：

- **Python**：`python3`、`py -3`、`python` 至少一个可用。守护脚本和 `run_tool` 都依赖 Python，找不到时明确要求用户先安装，然后停止配置。在 Antigravity 里没有 Python 时守卫会放行所有命令，这一项不能跳过。
- **Git**：`git --version` 可用；缺失时提示，由用户决定是否继续。
- **bash / Git Bash**（只有 Claude Code 需要）：Windows 上需要有可用的 bash（`bash --version`）；缺失时提示安装 Git for Windows，由用户决定是否继续。

再用 `python <插件根>/scripts/setup_rules.py status` 查当前配置目录、`embstack.md` 是否存在及其版本，以及脚本扫到的冲突候选。

## 3. 冲突检查与差异说明

先读 `status` 返回的冲突候选文件（`~/.claude/rules/` 下其他规则、`CLAUDE.md`、`settings.json` 等），确认哪些真的与本次要写的内容或文件清单冲突，按 `references/collaboration-spec.md` 的“冲突处理”逐项向用户说明：

- 哪份文件、哪一行原文、冲突在哪里（例如 `CLAUDE.md` 里“未同意前不允许修改文件”与方案阶段可写清单冲突）；
- 建议怎么改，具体差异是什么；
- 用编号问题询问：用户自行修改，还是单次授权 AI 修改这几处差异。

**未获授权前不改动这些文件。** 单次授权只对这次展示过的那份差异、那几个文件有效，用一次就失效。用户选择自行修改的，等用户改完后重新 `preview` 一次；用户授权 AI 修改的，把每处改动写成 `conflict_edits` 条目（`path`、`find`、`replace`、`reason`）。

## 4. 逐项确认配置

直接在对话正文用编号问题清单提问（背景一句 + 选项 + 推荐 + 理由）；默认不用 `AskUserQuestion` 弹窗，只有用户明确要求时才用。一次问一组，别一口气堆二十个问题。

**子代理模型路由**：

- 预算：`large`（最高档 effort，默认）、`medium`（降一档）、`small`（降两档）。
- 从本会话子代理工具 schema 或用户处确认实际可用的模型名；检测不到就让用户给出，不写没确认过的模型。`inherit` 总是合法。
- 角色：实施子代理、调研子代理、方案与判断，逐项给出默认值与 effort，允许用户改；工具 schema 不支持 effort 时不写 effort。
- 提醒中转站用户：模型名以本机实际可用名称为准。

**协作规范**：展示 `collaboration-spec.md` 里的通用规范（回复语言跟随用户、中文说人话、术语对照、链路标识定义、编号问题格式、不用裸序号、草稿先给用户看、`downgraded:`/weak/`link-only` 定义等），再把现有 `~/.claude/CLAUDE.md` 里与协作方式相关的偏好摘出来预填成个性化章节（不抄敏感信息，重复的合并）。让用户确认或增删，只写用户确认的内容。

**方案阶段可自动写入的文件清单**：默认按 `collaboration-spec.md` 第 4 节模板展示，让用户增删。用户追加路径时明确告知：规则文件是全局的，追加路径对所有项目生效；追加路径里原有、并非本方案创建的文件，改前先问用户。没有追加就写“（暂无）”。

**可选设置（默认不加）**：问用户是否在 `settings.json` 放行方案目录写入，说明写用户设置用 `Edit(.agents/plans/**)`（只在从项目根启动会话时生效）、项目设置用 `Edit(/.agents/plans/**)`；这条放行是常驻的、不限方案阶段，且不放行 `.agents/local/`；自动接受编辑模式下不需要。同意才加，写进 `settings_allow`，由脚本做 JSON 合并。不同意的，规则文件对应处写“未启用”。

## 5. 预览（dry-run diff + 备份）

按 `references/collaboration-spec.md` 的骨架生成完整 `rules_content`（带版本标记 `<!-- embstack:rules version=1 ... -->`，不带 frontmatter），写成一个临时 spec 文件，内容结构：

```json
{
  "rules_content": "完整的 embstack.md 文本",
  "conflict_edits": [{"path": "被授权的文件绝对路径", "find": "原文片段", "replace": "新片段", "reason": "改的原因"}],
  "settings_allow": ["Edit(.agents/plans/**)"]
}
```

`conflict_edits` 只放用户明确单次授权的那几处；`settings_allow` 只在用户同意可选设置时出现。然后运行：

```
python <插件根>/scripts/setup_rules.py preview --spec <临时 spec 文件>
```

脚本不修改任何目标文件，只做三件事：算 diff、把将被修改的文件复制到 `~/.claude/embstack-backup/<plan_id>/`（`plan_id` 形如 `<时间戳>-<随机后缀>`）、写一份带 `plan_id` 的待执行记录（同目录 `pending.json`），返回 JSON（规则文件差异、每处冲突改动的差异、settings 将新增的条目、`plan_id`、备份目录）。`preview` 返回的完整 diff 必须完整展示（贴出或写入草稿文件并给路径），不得只给摘要。

## 6. 写草稿给用户看，拿授权后写入

`preview` 返回后，先把草稿完整写到当前项目根下的 `.agents/local/drafts/setup/`（不在 git 仓库时直接写当前目录；在 git 仓库里先确认 `.agents/.gitignore` 有 `/local/`，没有就创建或补齐）：

- `rules-content.md`：将被写入 `embstack.md` 的规则全文；
- `preview-diff.md`：`preview` 返回的完整 diff 与逐项冲突差异（原文，不只摘要）。

写完后在对话里给出这两个文件的绝对路径、改动摘要和需要用户重点看的部分（如协作规范新增条、可写清单变化、冲突改动），再按编号问题请求授权写入（同意按上述差异写入 / 我要先改一些内容 / 取消）。`.agents/local/drafts/` 是跨技能、跨阶段的固定辅助目录，setup 可直接写，不受方案阶段可写清单限制，草稿确认后保留。用户确认前不得在提问（含用户要求使用 `AskUserQuestion` 时）里引用用户没看到的内容。

只有用户明确同意后才运行（`apply` 是规范子命令名，`commit` 是兼容别名，行为一致；文档与提示一律用 `apply`，以免被误认为 git commit）：

```
python <插件根>/scripts/setup_rules.py apply --plan-id <plan_id>
```

脚本会先校验目标文件在预览后没有被改动，再原子覆盖写 `embstack.md`，按预览里的差异改授权过的冲突文件，并把 `settings_allow` 合并进 `settings.json`（保留原有条目）；待执行记录用一次即失效，任何校验不通过都会拒绝并提示重新 `preview`。用户没授权或校验失败时，不修改任何文件。退出码：0 成功；2 用法/环境错误；3 校验失败需重新 `preview`（此时不修改任何文件，`pending.json` 一并失效）。

## 7. 收尾

- 告诉用户规则写在哪个路径、改了什么、备份在哪；提醒**新开一个会话**后规则才会自动加载。
- 询问是否要在当前项目生成验证技能 `verify-<target>`。用户同意时，按绝对路径 Read `<插件根>/skills/create-verification-skill/SKILL.md` 并遵循（不要用 slash 或 Skill 工具加载）；不同意就不追问。
