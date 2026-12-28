---
name: embedded-help
description: emb_stack 使用帮助：怎么装、怎么开始一个任务、各技能和 playbook 管什么、任务跑歪了怎么修。用户输入 /embstack:embedded-help 带问题时使用。
disable-model-invocation: true
---

# emb_stack 帮助

回答用户关于 emb_stack 的问题，给一段可以直接发的提示词，并附上答案来源文件的路径。帮助问题本身不开始干活：用户问的是怎么用，动手会真花 token，让他自己把提示词发出去。

如果用户的消息是要干活（例如"用 emb_stack 修这个 bug"），不是帮助问题：用绝对路径 Read `<插件根>/skills/embedded-mode/SKILL.md` 并按它做，顺带提一句 `/embstack:embedded-mode` 的入口。

本文件是索引，细节由各技能和文件自己负责。引用前先读要路由到的那个文件，它跟本文件不一致时以它为准。给用户的斜杠命令写 `/embstack:<名>`；主代理要按某个技能做时是用绝对路径 Read 它的 `SKILL.md`，不靠 Skill 工具自动触发（插件技能都设了 `disable-model-invocation: true`）。

## 先弄清用户要什么

从消息和上下文推断需求。用户说了具体场景（"哪个技能来比较方案？"）就直接进对应小节。仍然不清楚时问一个选择题，只答用户选的那一节：

- 第一次用，要装和配置
- 要开始一个任务（设计 → 执行 → 验收）
- 某个场景该用哪个技能或 playbook
- 任务跑歪了、卡住了
- 想把流程改成自己的

会改变答案的环境状态，只在相关时提一句：

- 没有全局规则文件 `~/.claude/rules/embstack.md`（其他 harness 的位置见 [harness 说明](../../docs/harness/index.md)）说明还没跑过 `/embstack:setup-embstack`，规则里没有各角色的模型与 effort。
- 项目里没有 `verify-<target>` 技能：AI 没有脚本化手段驱动板子或上位机来证明改动；提到"要证明改动真的有效"时建议 `/embstack:create-verification-skill`。
- 项目里没有正式验证技能：测试碰不到的竞态、不变量没人查；问到这类问题时提 `/embstack:create-formal-verification-skill`；已有一份且它覆盖的代码在记录的同步提交之后改过，提到 `/embstack:maintain-formal-verification-skill`。

规则文件缺失且跟问题有关时（用户是新手、问配置或成本、答案取决于用哪个模型），问一次要不要现在定各角色的模型和推理预算，每个会话最多问一次。两个选项：

- 现在就配：让用户输 `/embstack:setup-embstack`，同时照常回答问题。
- 以后再说：先回答问题，加一句"在跑 `/embstack:setup-embstack` 之前没有各角色的模型设置，派子代理前会先问你用什么模型"。

## 安装与配置

1. Claude Code：`/plugin marketplace add <仓库路径>`，再 `/plugin install embstack@<marketplace>`。Antigravity：`agy plugin install <仓库路径>/plugins/embstack`，详见 [Antigravity 说明](../../docs/harness/antigravity.md)。Codex：`codex plugin marketplace add <仓库路径>`，再 `codex plugin add embstack@embstack`，装好后要在 `/hooks` 里信任 hook，命令写成 `$embstack:<名>`，详见 [Codex 说明](../../docs/harness/codex.md)。
2. 跑 `/embstack:setup-embstack`。它先检查环境（Python、Git、bash/Git Bash）并跑守卫自测，再配各角色的模型与推理预算、写全局规则 `~/.claude/rules/embstack.md`（协作规范、方案阶段可写文件清单、模型路由）。规则对新会话生效。它会问一次要不要给当前项目生成验证技能。
3. 新开会话，用 `/embstack:embedded-mode` 加需求和验收标准开始一个任务。

安装本身不改任何东西，直到用户调用某个技能；只有 `/embstack:setup-embstack` 会从用户的话里触发，其他技能要么用户显式输入 `/embstack:<名>`，要么由主代理按路径 Read 后执行。

成本担心时：说清 token 花在哪（子代理的调研、原型实验、实施与测试）。重跑 `/embstack:setup-embstack` 可以选更小的预算或更便宜的角色模型；角色设为继承父会话模型时跟着会话走。`/embstack:embedded-mode` 留给需要完整流程的任务。

## 开始一个任务

三阶段：需求明确与方案设计 → AI 闭环执行 → 人类验收。两个入口：

- `/embstack:embedded-mode` + 点名模式（或直接说需求）+ 验收标准。项目里没有已批准方案时，主代理按点名或按任务类型选设计技能进入方案阶段；设计完成后用户口头授权，同一会话交接 embedded-mode 执行。
- 直接 `/embstack:design-assisted`（AI 辅助开发：用户逐议题拍板）或 `/embstack:design-wish`（AI 许愿：AI 定架构，少打扰，一次确认）。设计做完、用户批准后同样交接 embedded-mode。

一份方案对应一个验证目标（一份 `verify-<target>`）。同型号的多块板共用一个技能；不同型号/板型/链路，或固件与上位机，拆成多个计划。

好提示词写清目标和怎么算做完，比如"复现这个症状并修好，贴出前后日志"或"加这个功能，现有输出字节不变"。不列技能清单，手写的步骤顺序容易漏掉 playbook 会保留的步骤。写之前读 [`references/prompting.md`](references/prompting.md)。

## 按场景挑技能

默认答案是用 `/embstack:embedded-mode`，它按方案驱动其余技能和 playbook。用户想要比流程多或少的 rigor 时再点名单个技能；推荐前先读那个技能，给一个例句。

| 用户想要 | 技能 / 入口 |
|---|---|
| 用完整流程做一个不光小的事 | `/embstack:embedded-mode` |
| 和人一起把方案定下来、逐议题拍板 | [`/embstack:design-assisted`](../design-assisted/SKILL.md) |
| 把架构和方案全交给 AI，只确认需求 | [`/embstack:design-wish`](../design-wish/SKILL.md) |
| 确认 AI 理解了目标和问题再动手 | [`/embstack:in-your-own-words`](../in-your-own-words/SKILL.md) |
| 把要发的提示词改深而不是改长（返回提示词，不代做任务） | [`/embstack:sharpen`](../sharpen/SKILL.md) |
| 了解自己正在做的东西的专业说法，并把描述改写成行话 | [`/embstack:reframe`](../reframe/SKILL.md) |
| 弄清代码现在怎么工作、新代码该放哪 | [`/embstack:how`](../how/SKILL.md) |
| 弄清代码为什么长这样、某个数值哪来的 | [`/embstack:why`](../why/SKILL.md) |
| 把一段改动或子系统讲明白 | [`/embstack:teach`](../teach/SKILL.md) |
| 回顾自己最近在某主题上的工作 | [`/embstack:recall`](../recall/SKILL.md) |
| 收尾本会话自上次发言以来的变化，列出等用户拍板的事 | [`/embstack:ketchup`](../ketchup/SKILL.md) |
| 知道一小组改动在自身之外可能弄坏什么 | [`/embstack:blast-radius`](../blast-radius/SKILL.md) |
| 跨函数边界前把类型和模块形状定下来 | [`/embstack:architect`](../architect/SKILL.md) |
| 同一份 brief 多个尝试，合并出最好的 | [`/embstack:arena`](../arena/SKILL.md) |
| 并行分片检查，或赛马式比较多个 worker | [`/embstack:swarm`](../swarm/SKILL.md) |
| 对代码改动做对抗式评审、试图弄坏它 | [`/embstack:interrogate`](../interrogate/SKILL.md) |
| 有便宜的本地测试时，测试先行修 bug | [`/embstack:tdd`](../tdd/SKILL.md) |
| 给 TypeScript 代码套规则 | [`/embstack:typescript-best-practices`](../typescript-best-practices/SKILL.md) |
| 去掉文字里的 AI 腔 | [`/embstack:unslop`](../unslop/SKILL.md) |
| 按标准写文档、README 或提交信息 | [`/embstack:technical-writing`](../technical-writing/SKILL.md) |
| 把上一条回复用大白话再说一遍 | [`/embstack:bro`](../bro/SKILL.md) |
| 给项目造脚本化的验证手段，证明行为真的变了 | [`/embstack:create-verification-skill`](../create-verification-skill/SKILL.md) |
| 验证技能和功能卡片跟上项目现状 | [`/embstack:maintain-verification-skill`](../maintain-verification-skill/SKILL.md) |
| 形式化验证竞态、不变量这类测试难碰的性质 | [`/embstack:create-formal-verification-skill`](../create-formal-verification-skill/SKILL.md) |
| 形式化验证覆盖的代码改了，跟上或判断是漂移还是 bug | [`/embstack:maintain-formal-verification-skill`](../maintain-formal-verification-skill/SKILL.md) |
| 把状态机或形式化模型画成流程图 | [`/embstack:statechart`](../statechart/SKILL.md) |
| 报或用一个性能数字之前先核实它 | [`/embstack:benchmark-checklist`](../benchmark-checklist/SKILL.md) |
| 做一个大范围或跨切面的改动，或离线回来后评审 | [`/embstack:figure-it-out`](../figure-it-out/SKILL.md) |
| 运行中留决策日志、事后回看 | [`/embstack:show-me-your-work`](../show-me-your-work/SKILL.md) |
| 配各角色的模型和推理预算 | [`/embstack:setup-embstack`](../setup-embstack/SKILL.md) |
| 把自己常用的工作习惯做成个人模式入口 | [`/embstack:automate-me`](../automate-me/SKILL.md) |
| 把完成的任务教给 AI 的东西变成技能修改 | [`/embstack:reflect`](../reflect/SKILL.md) |
| 别让 AI 在这个仓库反复犯同样的错 | [`/embstack:correct`](../correct/SKILL.md) |
| 审计给 agent 看的文字，把能写成检查的规则代码化 | [`/embstack:no-prose`](../no-prose/SKILL.md) |
| 找 emb_stack 的使用说明 | `/embstack:embedded-help` |

表里没有的技能目录，读它的 frontmatter 按 description 路由。`principle-*` 是一句话原则，在下面单独说。

容易混的几对：

- `how` 讲代码在做什么；`why` 讲为什么这样；`teach` 两者之一或合起来用大白话讲清楚。
- `arena` 给每个 worker 同一份 brief 再合并最好的部分；`swarm` 把工作切片或赛马，合出一份报告。
- `interrogate` 评审改动本身；`blast-radius` 找改动之外可能坏的地方，并用一个事实证明改动安全。
- `recall` 跨近期会话重建上下文；`ketchup` 只管本会话自上次发言以来；接手某个会话或分支用 Session pickup playbook。
- `figure-it-out` 设计一次严谨的运行；`autonomous-run` 把一个任务推到结束条件。

## Playbook 与原则

Playbook 是 `/embstack:embedded-mode` 里的步骤清单，不是独立技能，没有自己的斜杠命令。描述任务会让它匹配到一个，也可以直接点名：

- "调查一下为什么…" → Investigate。
- "接手这个方案" → Session pickup。
- "先停一下" → Pause safely。
- "迈不过这个坎了" → 对应的是性能/调优 playbook。
- "开始闭环实施" → 方案批准后进入实施。

`principle-*` 是一句话一条的原则技能，主要供主代理引用，用户很少直接调。用名字指方向即可，比如"用 prove it works，给我看真实输出"。

方案阶段不走嵌入式闭环：`/embstack:design-assisted` 和 `/embstack:design-wish` 负责需求、调研、实证与方案比较、草案、自检、口头汇报与批准。

## 跑歪了怎么修

| 症状 | 处理 |
|---|---|
| 技能没自动加载 | 只有 `/embstack:setup-embstack` 从用户的话触发，其余要用户显式输入 `/embstack:<名>`，或由主代理按路径 Read 执行。 |
| 规则写进去了，没生效 | `~/.claude/rules/embstack.md` 对新会话生效，新开一个会话。 |
| 角色模型选择没起作用 | 规则对新会话生效；重跑 `/embstack:setup-embstack` 检查。 |
| 方案还在讨论但文件没落盘 | 方案阶段的可写清单和"必须落盘的时机"在规则文件里；让 AI 先补落盘再继续。 |
| 权限模式拦住了写方案文件 | 现在是 plan 模式，切到允许写文件的模式（如 acceptEdits）。 |
| 方案文件被上下文压缩弄丢 | 新会话进入后 AI 会按 `.agents/local/sessions/` 和 `.agents/plans/<slug>/` 重读方案；`SessionStart` 压缩提醒也会提示重读。 |
| 说不能跑板级动作 | 板级动作必须在 `verify.json` 登记，并走项目的 `run_tool.py`；缺验证技能就 `/embstack:create-verification-skill`。 |
| 烧录命令没被拦住 | 跑 `embstack-guard-selftest`：提示找不到命令说明 hook 没生效（Codex 多为没信任 hook）；写着不在保护范围内说明会话标记没写对或项目还没有 `.agents/`，跑 `preflight.py start` 再测。 |
| 合同失效 / safety 哈希不匹配 | 按执行机制处理：从 `plan.md` 恢复并重新授权，不手改合同。 |
| 回复说绿了，证据只有构建日志 | 要真实命令、流程、存下来的值或测量结果。 |
| 并行子代理互相覆盖 | 给互不写同一文件的任务并行；写同一文件或共用板子的任务串行。 |
| 一晚上没进展 | 检查退出条件能不能判定；无人值守也一样要有可判定的完成谓词。 |

[`references/prompting.md`](references/prompting.md) 有转向用的短句；[`references/recipes.md`](references/recipes.md) 有可以直接抄的提示词。

## 改成自己的

- `/embstack:automate-me` 从用户自己的会话记录里起草个人模式入口 `<handle>-mode`。
- `/embstack:reflect` 在一次会话后把经验变成经用户同意的技能修改。
- 自己写/改技能时按 `authoring-a-skill` 这类流程做；技能层面的问题单独改，不带进功能改动里。

## 回复

先给答案。最多给一个代码块例句，能从 [`references/recipes.md`](references/recipes.md) 改就改，再给来源文件路径。用户没要全表就保持简短。
