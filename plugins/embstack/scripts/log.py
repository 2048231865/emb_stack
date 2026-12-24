#!/usr/bin/env python3
"""embstack log.py — 执行日志（JSONL）与 show-me-your-work 六列 TSV 决策日志。

用法：
  log.py event <event> [--message TEXT] [--slug SLUG] [--action ACTION_ID]
                       [--session SID] [--data JSON] [--project-root DIR]
  log.py tsv --logfile PATH --phase P --decision TEXT --why TEXT --evidence TEXT --result TEXT
  log.py show --project-root DIR [--limit N] [--json]

JSONL 日志写入 <project>/.agents/local/log.jsonl，每行一条对象：
  {"ts": ISO8601Z, "event": ..., "pid": ..., ...}
TSV 与 show-me-your-work 的六列格式一致：ts, phase, decision, why, evidence, result。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_path(project_root) -> Path:
    return Path(project_root) / ".agents" / "local" / "log.jsonl"


def log_event(project_root, event: str, **fields) -> dict:
    """追加一条 JSONL 日志；失败抛出 OSError 由调用方处理。"""
    rec = {"ts": now_iso(), "event": str(event), "pid": os.getpid()}
    for k, v in fields.items():
        if v is not None:
            rec[k] = v
    path = log_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


def read_events(project_root, limit: int | None = None):
    path = log_path(project_root)
    if not path.is_file():
        return []
    events = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    if limit is not None and limit >= 0:
        events = events[-limit:]
    return events


def _tsv_cell(value) -> str:
    """TSV 单元格清理：去 tab/CR/LF；防公式注入，与 show-me-your-work/log.sh 一致。"""
    s = str(value if value is not None else "")
    for ch in ("\t", "\r", "\n"):
        s = s.replace(ch, " ")
    if s[:1] in ("=", "+", "-", "@"):
        s = "'" + s
    return s


def append_tsv(logfile, phase, decision, why, evidence, result, ts: str | None = None) -> None:
    path = Path(logfile)
    if path.parent and str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    header = "ts\tphase\tdecision\twhy\tevidence\tresult\n"
    try:
        need_header = not path.is_file() or path.stat().st_size == 0
    except OSError:
        need_header = True
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        if need_header:
            fh.write(header)
        row = "\t".join([
            _tsv_cell(ts or now_iso()), _tsv_cell(phase), _tsv_cell(decision),
            _tsv_cell(why), _tsv_cell(evidence), _tsv_cell(result),
        ])
        fh.write(row + "\n")


def cmd_event(args) -> int:
    data = None
    if args.data:
        try:
            data = json.loads(args.data)
        except ValueError as exc:
            print(f"log.py: --data 不是合法 JSON：{exc}", file=sys.stderr)
            return 2
    fields = {
        "message": args.message, "slug": args.slug, "action_id": args.action,
        "session": args.session, "level": args.level, "data": data,
    }
    try:
        rec = log_event(args.project_root or os.getcwd(), args.event, **fields)
    except OSError as exc:
        print(f"log.py: 无法写入日志：{exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_tsv(args) -> int:
    try:
        append_tsv(args.logfile, args.phase, args.decision, args.why, args.evidence, args.result)
    except OSError as exc:
        print(f"log.py: 无法写入 {args.logfile}：{exc}", file=sys.stderr)
        return 1
    return 0


def cmd_show(args) -> int:
    events = read_events(args.project_root or os.getcwd(), args.limit)
    if args.json:
        print(json.dumps(events, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    for ev in events:
        ts = ev.get("ts", "")
        name = ev.get("event", "")
        extra = " ".join(
            f"{k}={ev[k]}" for k in sorted(ev)
            if k not in ("ts", "event", "pid") and ev[k] is not None
        )
        print(f"{ts} {name} {extra}".rstrip())
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="log.py", description="embstack 日志工具")
    sub = p.add_subparsers(dest="cmd")

    pe = sub.add_parser("event", help="追加一条 JSONL 日志")
    pe.add_argument("event")
    pe.add_argument("--message")
    pe.add_argument("--slug")
    pe.add_argument("--action")
    pe.add_argument("--session")
    pe.add_argument("--level", default="info")
    pe.add_argument("--data")
    pe.add_argument("--project-root")
    pe.add_argument("--json", action="store_true")
    pe.set_defaults(func=cmd_event)

    pt = sub.add_parser("tsv", help="追加一行六列决策日志（TSV）")
    pt.add_argument("--logfile", required=True)
    pt.add_argument("--phase", required=True)
    pt.add_argument("--decision", required=True)
    pt.add_argument("--why", required=True)
    pt.add_argument("--evidence", required=True)
    pt.add_argument("--result", required=True)
    pt.set_defaults(func=cmd_tsv)

    ps = sub.add_parser("show", help="打印 JSONL 日志")
    ps.add_argument("--project-root")
    ps.add_argument("--limit", type=int, default=None)
    ps.add_argument("--json", action="store_true")
    ps.set_defaults(func=cmd_show)
    return p


def _force_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None) -> int:
    _force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_usage(sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
