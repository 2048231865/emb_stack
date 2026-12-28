#!/usr/bin/env python3
"""Lightweight cross-vendor CLI runner for Codex CLI, Claude Code CLI, and Antigravity CLI (Windows & Linux)."""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

IS_WINDOWS = os.name == "nt"


def parse_semver(path_str: str) -> tuple[int, ...]:
    parts = Path(path_str).parts
    for part in reversed(parts):
        if re.fullmatch(r"\d+(?:\.\d+)+", part):
            return tuple(int(x) for x in part.split("."))
    return (0,)


def resolve_codex_cmd() -> list[str]:
    which_codex = shutil.which("codex")
    if IS_WINDOWS:
        node = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
        appdata = os.environ.get("APPDATA", "")
        candidates: list[Path] = []
        if appdata:
            candidates.append(
                Path(appdata) / "npm" / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
            )
        if which_codex:
            p = Path(which_codex).resolve()
            candidates.append(p.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js")

        for js in candidates:
            if js.is_file() and Path(node).is_file():
                return [node, str(js)]

        if which_codex:
            return [which_codex]
        raise FileNotFoundError(
            "Codex CLI not found. Expected codex.js under %APPDATA%\\npm\\node_modules\\@openai\\codex\\bin\\codex.js or `codex` on PATH."
        )

    if which_codex:
        return [which_codex]

    home = Path.home()
    for candidate in (
        home / ".local" / "bin" / "codex",
        home / ".npm-global" / "bin" / "codex",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]

    raise FileNotFoundError(
        "Codex CLI not found on PATH or in ~/.local/bin/codex, ~/.npm-global/bin/codex."
    )


def resolve_claude_cmd() -> list[str]:
    which_claude = shutil.which("claude")
    if which_claude:
        return [which_claude]

    if IS_WINDOWS:
        local_appdata = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        pattern = str(Path(local_appdata) / "Claude-3p" / "claude-code" / "*" / "*" / "claude.exe")
        matches = glob.glob(pattern)
        if matches:
            matches.sort(key=lambda p: (parse_semver(p), os.path.getmtime(p)), reverse=True)
            return [matches[0]]
        raise FileNotFoundError(
            f"Claude Code CLI not found on PATH or matching {pattern}."
        )

    home = Path.home()
    for candidate in (
        home / ".local" / "bin" / "claude",
        home / ".claude" / "local" / "claude",
        home / ".npm-global" / "bin" / "claude",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]

    raise FileNotFoundError(
        "Claude Code CLI not found on PATH or in ~/.local/bin/claude, ~/.claude/local/claude, ~/.npm-global/bin/claude."
    )


def resolve_agy_cmd() -> list[str]:
    if IS_WINDOWS:
        which_exe = shutil.which("agy.exe")
        if which_exe:
            return [which_exe]

        local_appdata = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        candidate = Path(local_appdata) / "agy" / "bin" / "agy.exe"
        if candidate.is_file():
            return [str(candidate)]

        which_agy = shutil.which("agy")
        if which_agy:
            return [which_agy]

        raise FileNotFoundError(
            f"Antigravity CLI (`agy`) not found on PATH or at {candidate}."
        )

    which_agy = shutil.which("agy")
    if which_agy:
        return [which_agy]

    home = Path.home()
    for candidate in (
        home / ".local" / "bin" / "agy",
        home / ".gemini" / "antigravity-cli" / "bin" / "agy",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]

    raise FileNotFoundError(
        "Antigravity CLI (`agy`) not found on PATH or in ~/.local/bin/agy, ~/.gemini/antigravity-cli/bin/agy."
    )


def parse_json_payload(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                continue
    return None


def kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def run_process(
    cmd: list[str],
    prompt: str | None,
    cwd: str,
    timeout: int,
) -> tuple[int, str, str, bool]:
    env = os.environ.copy()
    env["CLI_DISPATCH_CHILD"] = "1"
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE if prompt is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "cwd": cwd,
        "env": env,
    }
    if not IS_WINDOWS:
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **popen_kwargs)
    timed_out = False
    try:
        stdin_bytes = prompt.encode("utf-8") if prompt is not None else None
        stdout_b, stderr_b = proc.communicate(input=stdin_bytes, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_process_tree(proc)
        stdout_b, stderr_b = proc.communicate()
    stdout = (stdout_b or b"").decode("utf-8", errors="replace")
    stderr = (stderr_b or b"").decode("utf-8", errors="replace")
    return proc.returncode if not timed_out else 124, stdout, stderr, timed_out


def run_codex(prompt: str, mode: str, model: str, effort: str, cwd: str, timeout: int) -> dict[str, Any]:
    base_cmd = resolve_codex_cmd()
    sandbox = "read-only" if mode == "readonly" else "workspace-write"
    fd, out_path = tempfile.mkstemp(prefix="codex_out_", suffix=".txt")
    os.close(fd)
    try:
        cmd = [
            *base_cmd,
            "exec",
            "-m",
            model,
            "-c",
            f'model_reasoning_effort="{effort}"',
            "-c",
            'approval_policy="never"',
            "-s",
            sandbox,
            "-C",
            cwd,
            "--ephemeral",
            "--skip-git-repo-check",
            "-o",
            out_path,
            "-",
        ]
        rc, stdout, stderr, timed_out = run_process(cmd, prompt, cwd, timeout)
        result_text = ""
        if Path(out_path).is_file():
            result_text = Path(out_path).read_text(encoding="utf-8", errors="replace").strip()
        if not result_text and stdout.strip():
            result_text = stdout.strip()
        ok = (rc == 0) and (not timed_out) and bool(result_text)
        err_msg = ""
        if timed_out:
            err_msg = f"Codex CLI timed out after {timeout}s"
        elif rc != 0:
            err_msg = stderr.strip() or f"Codex CLI exited with code {rc}"
        return {
            "ok": ok,
            "backend": "codex",
            "mode": mode,
            "model": model,
            "effort": effort,
            "session_id": "",
            "returncode": rc,
            "result": result_text,
            "error": err_msg,
        }
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass


def run_claude(prompt: str, mode: str, model: str, effort: str, cwd: str, timeout: int) -> dict[str, Any]:
    base_cmd = resolve_claude_cmd()
    cmd = [
        *base_cmd,
        "-p",
        "--model",
        model,
        "--effort",
        effort,
        "--safe-mode",
    ]
    if mode == "readonly":
        cmd.extend(["--tools", "Read,Glob,Grep"])
    else:
        write_tools = (
            "Read,Glob,Grep,Edit,Write,Bash,PowerShell"
            if IS_WINDOWS
            else "Read,Glob,Grep,Edit,Write,Bash"
        )
        cmd.extend([
            "--tools",
            write_tools,
            "--permission-mode",
            "auto",
        ])
    cmd.extend([
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--output-format",
        "json",
    ])
    rc, stdout, stderr, timed_out = run_process(cmd, prompt, cwd, timeout)
    result_text = ""
    err_msg = ""
    is_error = False

    if timed_out:
        err_msg = f"Claude CLI timed out after {timeout}s"
        is_error = True
    else:
        parsed = parse_json_payload(stdout)
        if parsed is not None:
            is_error = bool(parsed.get("is_error"))
            result_text = str(parsed.get("result") or "").strip()
            if is_error:
                err_msg = result_text or stderr.strip() or "Claude CLI returned is_error=true"
        else:
            result_text = stdout.strip()
            if rc != 0:
                err_msg = stderr.strip() or result_text or f"Claude CLI exited with code {rc}"

    ok = (rc == 0) and (not timed_out) and (not is_error) and bool(result_text)
    if not ok and not err_msg:
        err_msg = stderr.strip() or f"Claude CLI failed with code {rc}"

    return {
        "ok": ok,
        "backend": "claude",
        "mode": mode,
        "model": model,
        "effort": effort,
        "session_id": "",
        "returncode": rc,
        "result": result_text,
        "error": err_msg,
    }


def require_model_effort(raw_model: str, raw_effort: str) -> tuple[str, str]:
    if not raw_model:
        raise ValueError("--model is required (use the model from the role line in the rules file).")
    if not raw_effort:
        raise ValueError("--effort is required (use the effort from the role line in the rules file).")
    return raw_model, raw_effort


def normalize_agy_model_effort(raw_model: str, raw_effort: str) -> tuple[str, str, str, str]:
    """Return (cli_model, cli_effort, report_model, report_effort) avoiding suffix/--effort conflicts.

    No built-in default: the model and effort come only from the role line in the rules file.
    """
    if not raw_model:
        raise ValueError("--model is required (use the model from the role line in the rules file).")
    model = raw_model
    match = re.fullmatch(r"(.+?)-(none|low|medium|high|xhigh|max)", model)
    if raw_effort:
        base_model = match.group(1) if match else model
        return base_model, raw_effort, base_model, raw_effort
    if match:
        return model, "", match.group(1), match.group(2)
    raise ValueError("--effort is required (use the effort from the role line, or a model name with a suffix).")


def run_agy(
    prompt: str,
    mode: str,
    raw_model: str,
    raw_effort: str,
    cwd: str,
    timeout: int,
    resume: str = "",
) -> dict[str, Any]:
    if mode != "readonly":
        raise ValueError(
            "Agy backend only supports --mode readonly (use codex for code edits or claude for UI edits)."
        )

    base_cmd = resolve_agy_cmd()
    cli_model, cli_effort, report_model, report_effort = normalize_agy_model_effort(raw_model, raw_effort)

    readonly_settings = {
        "permissions": {
            "deny": [
                "command(*)",
                "run_command(*)",
                "write_file(*)",
                "edit_file(*)",
                "invoke_subagent(*)",
                "define_subagent(*)",
                "manage_subagents(*)",
                "send_message(*)",
                "swarm(*)",
                "run_workflow(*)",
                "ask_question(*)",
                "schedule(*)",
            ]
        }
    }

    temp_files: list[str] = []
    try:
        sfd, settings_path = tempfile.mkstemp(prefix="agy_ro_settings_", suffix=".json")
        os.close(sfd)
        Path(settings_path).write_text(json.dumps(readonly_settings, ensure_ascii=False), encoding="utf-8")
        temp_files.append(settings_path)

        full_prompt = prompt
        if not resume:
            preamble = (
                "[Subagent Mode] 你是主代理通过 CLI 派出的无交互只读子代理，请直接向主代理输出精炼结论；"
                "不要再派评审或子代理，不要向用户提问，不要在结尾附加“需要你参与的事项”。\n\n"
            )
            full_prompt = preamble + prompt

        prompt_arg = full_prompt
        if len(full_prompt) > 8000:
            pfd, prompt_path = tempfile.mkstemp(prefix="agy_prompt_", suffix=".txt")
            os.close(pfd)
            Path(prompt_path).write_text(full_prompt, encoding="utf-8")
            temp_files.append(prompt_path)
            prompt_arg = (
                f"Read the complete task instructions from `{prompt_path}` using read_file and "
                "complete the task strictly in read-only mode (only read_file and search_web are permitted)."
            )

        cmd = [
            *base_cmd,
            "--no-server",
            "--disable-slash-commands",
            "--add-dir",
            cwd,
            "--settings",
            settings_path,
            "--output-format",
            "json",
            "--print-timeout",
            f"{timeout}s",
        ]
        if resume:
            cmd.extend(["--resume", resume])
        cmd.extend(["--model", cli_model])
        if cli_effort:
            cmd.extend(["--effort", cli_effort])
        cmd.extend(["-p", prompt_arg])

        rc, stdout, stderr, timed_out = run_process(cmd, None, cwd, timeout + 15)
        result_text = ""
        err_msg = ""
        session_id = ""
        status = ""

        if timed_out:
            err_msg = f"Antigravity CLI timed out after {timeout}s"
        else:
            parsed = parse_json_payload(stdout)
            if parsed is not None:
                session_id = str(parsed.get("conversation_id") or "").strip()
                status = str(parsed.get("status") or "").upper()
                result_text = str(parsed.get("response") or "").strip()
                api_err = str(parsed.get("error") or "").strip()
                denied = parsed.get("denied_actions") or []
                if api_err:
                    err_msg = api_err
                elif not result_text and denied:
                    denied_names = [
                        str(item.get("action") or item.get("display_name") or item)
                        if isinstance(item, dict)
                        else str(item)
                        for item in denied
                    ]
                    err_msg = f"Antigravity CLI blocked action(s): {', '.join(denied_names)}"
                elif status and status != "SUCCESS":
                    err_msg = f"Antigravity CLI returned status={status}"
            else:
                result_text = stdout.strip()
                if rc != 0:
                    err_msg = stderr.strip() or result_text or f"Antigravity CLI exited with code {rc}"

        ok = (rc == 0) and (not timed_out) and (status in ("", "SUCCESS")) and bool(result_text)
        if not ok and not err_msg:
            err_msg = stderr.strip() or f"Antigravity CLI failed with code {rc}"

        return {
            "ok": ok,
            "backend": "agy",
            "mode": mode,
            "model": report_model,
            "effort": report_effort,
            "session_id": session_id,
            "returncode": rc,
            "result": result_text,
            "error": err_msg,
        }
    finally:
        for path in temp_files:
            try:
                os.remove(path)
            except OSError:
                pass


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Run Codex CLI, Claude Code CLI, or Antigravity CLI non-interactively."
    )
    parser.add_argument("--backend", required=True, choices=["codex", "claude", "agy"])
    parser.add_argument("--mode", default="readonly", choices=["readonly", "write"])
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="")
    parser.add_argument("--resume", default="")
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--prompt-file", default="")
    parser.add_argument("--prompt", default="")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    if os.environ.get("CLI_DISPATCH_CHILD") == "1":
        err = "Recursive cli-dispatch invocation blocked (CLI_DISPATCH_CHILD=1)."
        if args.as_json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "backend": args.backend,
                        "mode": args.mode,
                        "model": args.model,
                        "effort": args.effort,
                        "session_id": "",
                        "returncode": 2,
                        "result": "",
                        "error": err,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(f"Error: {err}", file=sys.stderr)
        return 2

    if args.prompt_file:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    elif args.prompt:
        prompt = args.prompt
    else:
        prompt = sys.stdin.read()

    if not prompt.strip():
        print("Error: empty prompt.", file=sys.stderr)
        return 2

    cwd = str(Path(args.cwd).resolve())
    if not Path(cwd).is_dir():
        print(f"Error: cwd does not exist: {cwd}", file=sys.stderr)
        return 2

    try:
        if args.backend == "codex":
            model, effort = require_model_effort(args.model, args.effort)
        elif args.backend == "claude":
            model, effort = require_model_effort(args.model, args.effort)
        else:
            _, _, model, effort = normalize_agy_model_effort(args.model, args.effort)
    except ValueError as exc:
        err = str(exc)
        if args.as_json:
            print(json.dumps({"ok": False, "backend": args.backend, "mode": args.mode,
                              "model": args.model, "effort": args.effort, "session_id": "",
                              "returncode": 2, "result": "", "error": err}, ensure_ascii=False))
        else:
            print(f"Error: {err}", file=sys.stderr)
        return 2

    try:
        if args.resume and args.backend != "agy":
            raise ValueError("--resume is currently only supported for --backend agy.")
        if args.backend == "codex":
            payload = run_codex(prompt, args.mode, model, effort, cwd, args.timeout)
        elif args.backend == "claude":
            payload = run_claude(prompt, args.mode, model, effort, cwd, args.timeout)
        else:
            payload = run_agy(prompt, args.mode, args.model, args.effort, cwd, args.timeout, args.resume)
    except Exception as exc:
        payload = {
            "ok": False,
            "backend": args.backend,
            "mode": args.mode,
            "model": model,
            "effort": effort,
            "session_id": "",
            "returncode": 2,
            "result": "",
            "error": str(exc),
        }

    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        if payload["ok"]:
            print(payload["result"])
        else:
            print(f"Error ({payload['backend']}): {payload['error']}", file=sys.stderr)
            if payload["result"]:
                print(payload["result"])

    return 0 if payload["ok"] else (payload["returncode"] or 1)


if __name__ == "__main__":
    raise SystemExit(main())
