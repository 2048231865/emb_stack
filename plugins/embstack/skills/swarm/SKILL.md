---
name: swarm
description: "Fan out N parallel workers, drain them, and return one report. Use for /embstack:swarm, 'swarm this', or parallel coverage, races, gauntlets, and exploration."
disable-model-invocation: true
---

# Swarm

To run another skill that this one names, read its `SKILL.md` under the plugin's `skills/` folder and follow it. Do not use the `Skill` tool. [The harness notes](../../docs/harness/index.md) map tools, models, and paths to the harness you run in.

## Start

Open a todolist with one entry per phase before launching anything.

1. Frame
2. Fan out
3. Aggregate
4. Report

## Phase A: Frame

1. State the done predicate and the artifact or report the swarm must return.
2. Choose the shape. Partition into slices, race N workers on identical briefs, or mix both. For a race or mixed shape, declare `first pass`, `rank all`, or `best-of` before spawning.
3. Pick the worker model from `~/.claude/rules/embstack.md`: the `实施子代理` line for workers that write or run code, and the `调研子代理` line for workers that only read. If the file or the line is missing, or its value is `inherit`, omit `model` so the workers run on the session model. If the `Agent` tool rejects a model, omit it and say so. Pass `effort` only when the tool schema has that field. For a model race, name each arm's model up front. Tell the user the worker count, scope, cost, model, and effort before you spawn more than two workers.
4. Give each worker its own writable output when it writes, and keep two workers out of the same source files. Workers do not share a board: one target runs one board action at a time, through `run_tool.py`, so give board work to a single worker or keep it in the main thread. When workers verify or measure commits, each brief names the exact SHAs. A measurement brief also names the method (sample count, what one sample is, order). The worker records both in its result.

## Phase B: Fan out

Spawn all N workers in one message as fresh agents with the step 3 model. Use `embstack:embedded-agent` for workers that write code and `general-purpose` for the rest.

All workers see the same working tree. When a worker must look at another commit, name the SHA in its brief and have it read that commit with `git show` or `git diff`. It must not switch branches under the other workers.

Every brief stands alone. Include the goal, scope, exact slice or race arm, how to verify, and what to report. Reports use `PASS`, `ISSUES`, or `BLOCKED` with evidence. A worker that can prove a defect reports `ISSUES` and lists every issue it can prove, not only the first.

If a worker drops out, proceed with N-1 and note it.

## Phase C: Aggregate

Read the terminal results. Drop a result that does not record the SHAs and method its brief names, and respawn that worker once. After a second miss, record a gap. A gap does not count as a pass. For coverage, every required slice needs a result. For a race, apply the selection rule declared up front. Use first pass, rank all, or best-of. Do not paste raw worker dumps.

## Phase D: Report

Return one consolidated in-chat report with a result table, issue one-liners, gaps or dropouts, and the race rule when used.
