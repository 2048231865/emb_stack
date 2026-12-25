---
name: show-me-your-work
description: "给长时间或无人值守的工作留一份可复查的决策日志：六列 TSV，每个决定一行（做了什么、为什么、证据、结果），交付前对照会话记录自查。用户输入 /embstack:show-me-your-work，或执行已批准方案、无人值守运行、需要事后复查时使用。"
disable-model-invocation: true
---

# 决策日志

本技能靠 Read 加载。插件根 = 本文件所在目录上推两级（`skills/show-me-your-work/` → 插件根）；不确定时运行 `python <插件根>/scripts/resolve_plugin_root.py`。

一次运行只留一份日志。用户离开后回来，读这份日志加代码改动，就能判断活干得对不对。

## 格式

一个 TSV 文件，六列，每个决定一行，单元格不换行。表头见 `references/decision-log-template.tsv`。

| 列 | 写什么 |
| --- | --- |
| `ts` | ISO 8601 时间（UTC），由 `log.py` 自动写 |
| `phase` | 合同项：已批准方案（授权合同）里的任务项或验收项名称，和 `plan.md` 写法一致；方案外的临时工作写 `adhoc` |
| `decision` | 选了什么或做了什么，一句话 |
| `why` | 原因，用大白话 |
| `evidence` | 能打开的指针：提交号、`文件:行号`、`.agents/evidence/` 下的日志或波形路径。不写成段文字 |
| `result` | 结果，前缀见下 |

`result` 的三种收尾前缀：

- `done:` 这一项做完并且验证过，后面写验证结论。
- `blocked-physical:` 缺板、缺探针、断连、要人到台架操作，或用户不同意某个不可逆动作。写清缺什么，然后继续做别的。
- `downgraded:` 软件侧做不到原定目标，改成降级交付或降级结论。写清降了什么。每条都要进汇报和 `acceptance.md`。

还没收尾的行直接写状态，例如 `open`、`已回退`、`无法判定`。`无法判定` 不算通过。

示例：

```
ts	phase	decision	why	evidence	result
2026-05-24T09:02:00Z	协议帧解析	先写 3 帧黄金字节向量再写解析	先有对照，改错能立刻看出来	tests/golden_frames.h:12	done: 3 帧解析结果和手册一致
2026-05-24T09:40:00Z	电流环上板	读不到 UID，按规则降级为 link-only 继续	芯片没有可读 UID，链路标识和台架状态已确认	.agents/evidence/demo/bind-identity.log	done: 已告知用户
2026-05-24T11:15:00Z	电流环上板	撤掉第一次的滤波改动	前后两次采样没有差别	.agents/evidence/demo/iq-step.csv	已回退
2026-05-24T12:30:00Z	过流保护实测	先跳过，攒到下次上台架	功率级没有上电，需要人操作	acceptance.md「待人工硬件项」	blocked-physical: 等人给功率级上电
```

## 记一行

```
python <插件根>/scripts/log.py tsv --logfile <decisions.tsv 路径> --phase <phase> --decision <选了/做了什么> --why <原因> --evidence <证据指针> --result <结果>
```

`log.py` 写时间戳，首次使用时写表头，去掉单元格里的制表符和换行，并给 `=`、`+`、`-`、`@` 开头的单元格加单引号，避免表格软件把它当公式执行。参数以 `python <插件根>/scripts/log.py --help` 为准（另见 `log.py event <event> ...` 追加 JSONL 执行日志到 `.agents/local/log.jsonl`、`log.py show --project-root <项目根>` 查看）。

- 只记决定和检查点：选了哪条路、一个单元做完并验证、回退及其原因、遇到阻塞、修了一道门禁。循环类工作每轮一行。琐碎动作不记。
- 像跟同事说话那样写，不用套话和生造词。
- 只追加。写错了就加一行新的说明更正，不改也不删旧行。
- 证据优先用脚本产出的文件，少用手工截取的片段。
- 接手别人的日志、或在新会话继续时，先读最后几行，再写一行 `adhoc`，说明从哪一行（写 `ts`）之后是本次运行写的。

## 放在哪里

- 有方案时放 `.agents/evidence/<slug>/decisions.tsv`，没有方案时放 `.agents/evidence/adhoc/decisions.tsv`。`.agents/evidence/` 不提交。
- 用户要求随代码保留时，才复制一份到用户指定的位置提交。
- 合同里的日志由 `run_tool.py` 自己写。这份日志不替代它，也不去改合同。

## 交付前自查

交付前做两步。

**对照会话记录。** 会话记录在 `~/.claude/projects/<slug>/<session>.jsonl`（设置了 `CLAUDE_CONFIG_DIR` 时从该目录找），这里的 `<slug>` 是项目绝对路径把非字母数字字符换成 `-` 的结果，不是方案 slug。只读本项目目录下、本次运行的记录，不翻别的项目。逐行核对本次运行写的部分：

- 每一行都对应真实发生过的决定或动作。
- 每个证据指针打得开，内容能支持这一行的说法。
- 影响了结果却没记的分叉、回退、放弃的做法，补一行。
- 每个降级执行（`link-only`，含 `uid_quality=none`）、单次授权的不可逆动作、低危动作新增，都能在日志里找到。
- 行里的说法不对时，追加更正行。自查只改日志，不改结论去迁就日志。

**换一双眼睛看。** 派一个全新的 `general-purpose` 只读子代理（brief 写明不改文件，`Bash` 只做只读命令），把日志路径、会话记录路径和 `plan.md` 路径给它，请它只挑问题，不重做工作：

- 证据弱或没有证据的决定；
- 跳过的验证，或声称通过但记录里找不到依据的验证；
- 事后看有风险的选择，例如动手太早、超出方案范围、只压住了症状；
- 用户粗看容易漏掉的缺口。

模型和 effort 按 `~/.claude/rules/embstack.md` 的“方案与判断”选，并告诉用户。能用别家供应商的模型就用别家的；只有同一家的模型时照样要做，结果标注“同模型自查”。

## 汇报

留了日志的运行，最后一次回复末尾加“需要你留意”一节：

- 第一行写 `评审：<model> / <effort>`，同一家的模型再加“同模型自查”。
- 逐条列出问题，指明是哪一行（写 `ts`）。没有问题就写“没有发现问题”。
- 单独列出所有 `blocked-physical:` 和 `downgraded:`。
- 给出日志路径。

## 被其他技能引用

其他技能需要留痕时引用本技能，不另造格式，也不重复列说明。
