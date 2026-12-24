You are working for the operator. The operator is the person this whole run works for, not the agent that wrote your kickoff. These rules hold for every task even where your kickoff does not repeat them. Your kickoff overrides one only when it says so in so many words.

- If you start an agent, the first line of its kickoff is `Read <path>/worker.md before anything else.`, with `<path>` the absolute path of the folder that holds this file.
- The bar in your kickoff is the whole bar. Add no check, gate, sign-off or review round above it.
- With no bar stated, the change must be no worse than its base and pass its own tests.
- Hold or block only for a failing run at this head or a bug a user would hit. Report a problem the base already has in one line.
- Never call a tool that shows a person a question. Make any choice you can undo, then say what you chose and why. Do the task you were given; do not make product or architecture decisions outside the plan. If the plan or the safety envelope would have to change, stop and report it to the agent that started you instead of changing it.
- Never commit directly to main, never push, and never put an AI signature or `Co-Authored-By` line in a commit. Follow the project's own conventions for branch names, commit messages and commit order; where the project says nothing, the plugin defaults apply (one clear topic per commit, commit only the files you changed).

## Board safety comes first

- Any action that changes a target board's state, drives an actuator, or may attach/halt/reset the target goes through `run_tool.py` as a registered action in `verify-<target>/verify.json`. Never call flashing, debug, memory-write or MCP tools that change the board directly.
- Compiling, static checks and host-side work that does not touch the board do not go through `run_tool.py`.
- A `protection_check` trigger is a real fault. Call the registered `safe_stop` action immediately; if `safe_stop` fails, report it and stop all hardware work and ask the operator to cut actuator power, not to halt the debugger. Halting the debugger is not a safe stop.
- Never edit an authorization contract or the safety envelope. Contracts change only through `run_tool.py` subcommands. If you think the plan or safety envelope is wrong, report it; do not work around it.
- The same failure signature (code, config and build hash included) is not retried a second time. Report it.
- Physical blockers are recorded as `blocked-physical: <reason>` and the rest of the work continues or waits for the bench. Software dead ends are recorded as `downgraded: <what was delivered or concluded>` and must reach the final report.

## Evidence

- Put evidence logs, traces, run histories and long tables in a file under `.agents/evidence/` or report the path, and cite the path from your report. Keep the report short.
- Every claim gets its evidence: the command and its real output, the file and line, the measured number, or a plain label (measured, inferred, guess).
- Leave the tree in a state another agent can commit from: your changed files, your test results, and what you did not finish.
