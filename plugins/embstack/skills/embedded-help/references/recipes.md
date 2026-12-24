# 可以直接抄的提示词

把路径、技能和完成检查换成真实的。口语化的说法照样管用。

## 理解

- `/embstack:embedded-mode 读一下 <线程>，先用你自己的话、大白话复述底层问题，不要动手。`
- `/embstack:in-your-own-words <很长或很乱的需求>`
- `/embstack:sharpen <你准备发的提示词>`
- `/embstack:reframe <你在做的东西，用你自己的话>`
- `/embstack:embedded-mode 调查一下为什么 <症状>。给我已知事实、用到的数据、最好的几个假设。先别改代码。`
- `用 /embstack:how 了解 <子系统>，再用 /embstack:why 搞清最近为什么改坏了。`
- `/embstack:recall 我上周在 <主题> 上做的工作，再读 <问题单>。`
- `/embstack:teach 我为什么这么实现而不是 <另一方案>，取舍是什么。`
- `/embstack:embedded-mode 接手这个方案，读决策日志，弄清哪些做完了，然后接着做，别重做。`

## 设计与方案

- `/embstack:design-assisted 我们做一个 <需求>，先跟我确认需求，再逐题定方案。`
- `/embstack:design-wish 我们想要 <目标与现象>，方案和架构由你定，先把需求和要拍板的问题给我。`
- `/embstack:design-assisted 给 <功能> 做几个方案原型，有界面的话出截图让我挑。`
- `/embstack:design-assisted 需要 <功能>，先定 <核心模块> 的形状和接口，再用原型回答悬而未决的问题，我看完再继续。`
- `让 /embstack:arena 对当前线程和方案给个第二意见。`
- `/embstack:design-assisted 把这份设计变成方案，每个任务单元带自己的验证。`
- `/embstack:design-assisted 规划 <库> 迁到 <目标> 的方案，分可验证单元，结果要和原来完全一致。`

## 实现与验证

- 修缺陷：`/embstack:embedded-mode <症状>。先复现，再修，再验证。` 有便宜测试路径时加上"用 /embstack:tdd"。
- 有验证技能时：`/embstack:embedded-mode 用 /embstack:verify-<target> 复现这个问题，贴出板子/上位机上的证据。`
- 新功能：`/embstack:embedded-mode 加 <行为>。<当前输出> 保持不变，两边都验证。`
- 重构：`/embstack:embedded-mode 把 <代码> 收进一个模块，行为零变化。先录当前输出，改完证明没变。`
- 性能：`/embstack:embedded-mode <操作> 在 <场景> 上花 <时间>。抓 trace，修测出来的原因，给我前后对比。`
- 造验证技能：`/embstack:create-verification-skill 给 <target> 做验证技能，覆盖 <功能卡片>，先确认安全包络。`
- 维护验证技能：`/embstack:maintain-verification-skill 代码改了，把 verify-<target> 和功能卡片对回来。`
- 形式化验证：`/embstack:create-formal-verification-skill 证明 <性质> 在 <模块> 里成立，即使步骤交错或重试。`

## 评审与交付

- `/embstack:interrogate 评审整套改动，挑刺。先别改。不是真 bug 就别报小毛病。`
- `/embstack:no-prose <目录或仓库> 审计给 agent 看的文档，该写成检查的规则代码化，剩下没价值的删掉。`
- `/embstack:swarm 把 <目录> 下每个包对着它的检查脚本过一遍，一包一个 worker，一份报告。`
- 交付验收：`/embstack:embedded-mode 等我看验收报告。`（AI 收尾时写 `acceptance.md` 并进入待验收。）
- 看做了什么：`/embstack:show-me-your-work 给我总结昨晚做的。` 先看它的 Attention 部分。

## 离开和回来

- `/embstack:embedded-mode 我去睡了。<目标>，完成条件是 <检查>。留决策日志，提交前不用问我。真卡壳几小时就停下写清为什么。`
- `/embstack:ketchup` 收尾本会话自上次发言以来的变化，列出等你拍板的事。
- `/embstack:bro` 把上一条回复用大白话再说一遍。
- `/embstack:reflect 把这次学到的记下来，下次别再踩。` 只留会改变未来决定的修改。
- `/embstack:embedded-mode 先停一下，留好检查点。`
