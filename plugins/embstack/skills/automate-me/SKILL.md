---
name: automate-me
description: 把用户的工作习惯整理成一个个人的 -mode 入口技能（例如 <handle>-mode），运行时读取插件里的 embedded-mode 并叠加个人覆盖项。用于“automate me”“生成/更新我的 -mode 技能”“把我的偏好固化下来”。
disable-model-invocation: true
---

# 生成个人入口技能

这个技能把用户的工作习惯整理成一个**并列的个人入口** `~/.claude/skills/<handle>-mode/`（或项目级 `.claude/skills/<handle>-mode/`）。它不复制一套插件技能，只生成一个薄入口：运行时找到 embstack 插件的安装位置，Read 插件里的 `embedded-mode/SKILL.md` 并遵循，再叠加用户的个性化覆盖。

入口技能只由用户显式 `/embstack:automate-me` 调用，本技能里不用 Skill 工具或 slash 加载插件技能，一律按绝对路径 Read。

## 0. 配置目录与已有入口

- 配置目录：设置了 `CLAUDE_CONFIG_DIR` 就用该目录，否则 `~/.claude`。下文 `~/.claude` 都按这个规则替换。
- 找已有入口：`~/.claude/skills/*-mode/SKILL.md` 和项目 `.claude/skills/*-mode/SKILL.md`。找到就确认意图（更新还是重做；没说“更新/重做”时直接在对话正文用编号问题问（默认不用 `AskUserQuestion`，用户明确要求时才用弹窗））：更新时只改用户要求改的部分，保留未被否定的章节；重做要问清原因。
- handle 用用户的名字或用户指定的标识；先问用户要用的 handle 和放全局还是项目级。没有特别偏好时默认全局 `~/.claude/skills/<handle>-mode/`。

## 1. 挖掘会话记录

范围严格限定在当前项目：会话记录位于 `~/.claude/projects/<slug>/<session>.jsonl`（`<slug>` 是当前工作区路径对应的目录名）。不要跨到其他项目目录去读别人的会话。看不到当前项目对应的目录时，请用户提供路径或退出这一步。

可以按最近 2-4 周切成 2-3 份，各派一个只读的浅调研子代理并行扫描，子代理模型/effort 按 `~/.claude/rules/embstack.md` 的调研子代理配置并向用户回报。每个子代理只看给定路径，返回简短的结构化发现和证据位置（session 文件 + 大致位置）。要找的信号：

- 沟通偏好：回复语言、长度、语气、格式，被纠正过的说法；
- 委派习惯：子代理、模型、effort、并行方式；
- 验证态度：“做完”的标准、测试/真板验证/评审；
- 代码与文字习惯：风格、常引用的原则、格式工具；
- 流程约定：分支、提交、烧录前授权方式；
- 元偏好：顺手修技能、提议新技能。

多份切片交叉验证：2 份以上都出现的才当高置信信号；单次出现且自相矛盾的当噪音丢掉。

## 2. 直接问用户

挖掘补不上用户还没说出口的意图。直接在对话正文给编号问题（背景一句 + 选项 + 推荐 + 理由），一次 1-2 个问题、每题 4-6 个选项，分类问题可多选；默认不用 `AskUserQuestion`，用户明确要求时才用弹窗。先问大方向（“哪些方面最想固化”），再对选中的方面追问具体做法；最后用一个自由问题收漏洞。不要一次问二十个问题。

## 3. 归类发现

把挖掘与问答的结果归到下面几类，只写真正有内容、且不同于 embstack 通用规范的类别：

- **沟通语言与风格**：回复语言、长度、语气、格式；
- **技能触发**：是否允许 AI 自动触发插件技能（即在个人入口里覆盖插件的 `disable-model-invocation: true` 设置）；默认仍为不允许，只有用户明确要求才打开；
- **模型路由与 effort**：个人入口里对子代理角色（实施、调研、方案与判断）的模型或 effort 覆盖；没写的沿用 `~/.claude/rules/embstack.md`；
- **自主程度**：哪些事直接做、哪些先问；授权习惯；
- **方案与验证**：方案阶段习惯、真板验证和验收的习惯；
- **文字与代码纪律**：常引用的原则、格式工具；
- **流程**：分支、提交、合并方式（不涉及代码托管平台的合并请求、不涉及隔离工作目录，见第 6 节）。

## 4. 生成入口技能

产物目录 `~/.claude/skills/<handle>-mode/`（或项目级 `.claude/skills/<handle>-mode/`），包含：

- `SKILL.md`：入口正文；
- `scripts/resolve_plugin_root.py`：从插件目录 `<插件根>/scripts/resolve_plugin_root.py` 原样复制一份（按绝对路径复制，保持内容一致）。

`SKILL.md` 的 frontmatter 与正文要求：

- `name: <handle>-mode`；`description` 以用户名字、`/<handle>-mode` 和“按我的习惯工作”为触发词，不写泛化关键词；`description` 写成单个 YAML 标量，需要时用引号或 `>-` 折行。
- `disable-model-invocation: true`（默认；用户明确要求自动触发时才去掉，并在正文说明这是用户自己的选择）。
- 正文开头写清运行时流程，大意如下（按用户实际配置填具体值）：
  1. 用 `python <本技能目录>/scripts/resolve_plugin_root.py` 解析插件根：读 `~/.claude/plugins/installed_plugins.json` 里 embstack 的 `installPath`，找不到就按插件缓存目录查找同名插件；`CLAUDE_CONFIG_DIR` 存在时从该目录取。
  2. 找不到插件时**停下**，告诉用户 embstack 插件可能未安装或未启用，给出检查指引：运行 `/plugin` 查看 embstack 是否已安装并启用，或用 `/plugin marketplace add <仓库路径>` 与 `/plugin install embstack@embstack` 重新安装；不要自己猜路径继续。
  3. 找到后按绝对路径 Read `<插件根>/skills/embedded-mode/SKILL.md` 并遵循，下面的个性化覆盖优先于插件默认。
  4. 上下文压缩后，先重读本入口技能和 `<插件根>/skills/embedded-mode/SKILL.md` 再继续。
- 个性化覆盖只写第 3 节里用户确认的项，逐条可执行、不含比喻或空话，不要内联复制插件技能内容（需要引用的用绝对路径指过去）。
- 不建隔离工作目录，不建合并请求，不调用代码托管平台命令行工具；合入、推送、打标签都由用户决定。入口技能里也不要出现这些做法。

写完后先把草稿要点和覆盖项口头给用户看，按反馈改；措辞按与插件技能正文同样的简洁标准取舍。

## 5. 落地与核对

- 只写 `<handle>-mode/` 目录内的文件（或同时更新已有的同类入口），不改其他项目文件。
- 写完前核对 `scripts/resolve_plugin_root.py` 与插件里的版本一致（对比哈希或内容）。
- 告诉用户生成位置、包含哪些覆盖项、如何用：`/<handle>-mode>`（或项目级同名入口）；个人设置下的技能如果未生效，检查技能目录位置和 frontmatter。

## 6. 边界

- 入口技能只做“定位插件 + 读 embedded-mode + 叠加覆盖”，不复制、不改写插件里的技能。
- 不做隔离工作目录、不开合并请求，也不引用插件里已删除的旧流程。
- 用户要的是某个具体任务的临时技能，而不是工作习惯时，不要用本技能硬套成 `-mode` 入口。
