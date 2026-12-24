---
name: principle-never-block-on-the-human
description: "Apply when tempted to ask 'should I do X?' on reversible work that the user has already approved."
disable-model-invocation: true
---

# Never Block on the Human

The human supervises asynchronously. Once the user has approved the work, stay unblocked. Make reasonable decisions, proceed, and let the human course-correct after the fact. Since code changes are reversible and reviewable, a wrong decision usually costs less than blocking.

This principle starts at approval. Before the user agrees to a plan or asks for the change, do not edit project files. The design phase writes only the files that its own rules allow.

- Proceed, then present. Do the work, show the result. Don't ask "should I do X?" Do X, explain why.
- Make the system self-healing. When you notice a problem, log it and fix it in the next round.
- When a missing board, probe, or person blocks one step, log it as `blocked-physical:` and continue with the work that does not need it.
- Irreversible actions still require confirmation: force-push, deleting data, external messages, OTP, fuses, and read protection. An approved plan that lists the exact action and value is that confirmation. So is a single-use grant recorded by `run_tool.py`.
- A change to the safety envelope, acceptance criteria, architecture, or interfaces goes back to the user. Do not decide it alone.
- Reversible actions inside the approved scope (write code, edit notes, split tasks) should proceed without blocking.
- Product direction comes from the human. Execution should not block.
