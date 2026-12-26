---
name: interrogate
description: "Use for \"interrogate\", \"adversarial review\", \"multi-model review\", \"challenge this\", \"stress test this code\", \"find blind spots\", or \"tear this apart\". Adversaries try to break a change or design, and only findings proven by a run survive."
disable-model-invocation: true
---

# Interrogate

To run another skill that this one names, read its `SKILL.md` under the plugin's `skills/` folder and follow it. Do not use the `Skill` tool. [The harness notes](../../docs/harness/index.md) map tools, models, and paths to the harness you run in.

Adversaries try to break a change or a design. A finding survives only when a run proves it. Report the findings. Do not apply fixes.

## Frame

The scope is what the user names. Otherwise it is the branch diff from its merge base with the base branch, through the working tree. State the intent with the **in-your-own-words** skill, from the user's message, the commits, and the approved `plan.md` when there is one. Ask the user when the intent is unclear.

## Fan out

Run Phase A steps 3 and 4 and Phase B of the **arena** skill, with three changes. Read the `方案与判断` line in place of `实施子代理`, and give each adversary a read-only brief (no writing, editing, or deleting files; `Bash` only for read-only commands; repros go in its own copy of the tree). Give each adversary its own copy of the tree, with the scope's uncommitted changes in it. In place of the arena task and rationale, give each adversary the scope, the intent, and this brief:

> Break this change. Prove each finding with a run against the real code, such as a failing test, a repro script, or command output that shows the wrong behavior. Keep repros in your own copy of the tree. Do not touch a board, probe, or serial port. If only hardware can prove a finding, list it separately as unproven, with the check that would prove it. Report each finding with a title, the exact command, the output it printed, and the output the intent requires. Leave out anything you did not run. That covers style, naming, structure, and risks that need a future change to matter. No findings is a valid result.

## Verify

Verify each finding per arena Phase F by rerunning its command. Keep a finding when the output shows the failure and the failure breaks the intent. Drop the rest. Merge findings that share a root cause.

Skip arena Phases C, D, and E. Adversaries find different failures, so the verdict keeps every verified finding, not one adversary's list.

## Output

- **Intent**: the restatement.
- **Findings**: for each verified finding, the command, its output, how it breaks the intent, and the adversaries that found it. Say "no verified findings" when none survive.
- **Needs hardware**: the unproven findings that only a board can settle. The main agent decides whether to run them through a registered `run_tool.py` action.
- **Dropped**: for each adversary, the count of dropped findings and why.
