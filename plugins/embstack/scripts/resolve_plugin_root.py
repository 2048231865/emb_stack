#!/usr/bin/env python3
"""embstack resolve_plugin_root.py — 解析 embstack 插件根目录。

顺序：
  1. 本脚本就在 embstack 插件的 scripts/ 下：返回该插件根。同一台机器可能给多个
     harness 各装了一份，正在运行的这份才是当前版本。指定了 --config-dir 时跳过；
  2. 在 Antigravity 里运行（ANTIGRAVITY_AGENT，且不在 Claude Code 里）：
     ~/.gemini/config/plugins/embstack；在 Codex 里运行（CODEX_THREAD_ID，且不在
     Claude Code 里）：CODEX_HOME（或 ~/.codex）下的 plugins/cache，布局同第 4 步；
  3. CLAUDE_CONFIG_DIR（或 ~/.claude）下的 plugins/installed_plugins.json：
     "plugins" 中键以 embstack@ 开头的插件条目，取其 installPath；
  4. 缓存目录：<config>/plugins/cache/<marketplace>/embstack/<version> 或
     <config>/plugins/cache/embstack/<version>（含 .claude-plugin/plugin.json）；
  5. 环境变量 CLAUDE_PLUGIN_ROOT（若指向有效插件根）；
  6. Antigravity、Codex 的安装目录（未指定 --config-dir 时）；
  7. 本脚本所在位置的上两级。
第 2-6 步给复制到别处的副本用（verify-<target>/scripts/、个人入口技能）。

用法：
  python resolve_plugin_root.py [--config-dir DIR] [--json]
成功：stdout 打印插件根绝对路径，退出码 0；失败：退出码 1。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def default_config_dir(config_dir=None) -> Path:
    if config_dir:
        return Path(config_dir).expanduser().absolute()
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    if env:
        return Path(env).expanduser().absolute()
    return (Path.home() / ".claude").absolute()


def is_plugin_root(path) -> bool:
    try:
        p = Path(path)
        if not p.is_dir():
            return False
        # 插件根特征：含 skills/ 或 .claude-plugin/plugin.json
        return (p / "skills").is_dir() or (p / ".claude-plugin" / "plugin.json").is_file()
    except OSError:
        return False


def is_embstack_root(path: Path) -> bool:
    """清单里写明是 embstack，避免把副本所在的目录误认成插件根。"""
    for rel in (".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json"):
        try:
            if json.loads((path / rel).read_text(encoding="utf-8-sig")).get("name") == "embstack":
                return True
        except (OSError, ValueError, AttributeError):
            continue
    return False


def antigravity_install() -> Path:
    return Path.home() / ".gemini" / "config" / "plugins" / "embstack"


def codex_install():
    return from_cache(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().absolute())


def _plugin_name_matches(key: str) -> bool:
    k = str(key)
    return k == "embstack" or k.startswith("embstack@")


def from_installed_plugins(config_dir: Path):
    path = config_dir / "plugins" / "installed_plugins.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    plugins = data.get("plugins")
    if not isinstance(plugins, dict):
        return None
    matches = [(k, v) for k, v in plugins.items() if _plugin_name_matches(k)]
    # 优先精确 "embstack"，再按 key 排序
    matches.sort(key=lambda kv: (0 if kv[0] == "embstack" else 1, str(kv[0])))
    candidates = []
    for _key, entries in matches:
        if isinstance(entries, dict):
            entries = [entries]
        if not isinstance(entries, list):
            continue
        for e in entries:
            if isinstance(e, dict) and isinstance(e.get("installPath"), str):
                candidates.append(e["installPath"])
    for c in candidates:
        if is_plugin_root(c):
            return str(Path(c).absolute())
    # installPath 存在但不是标准布局时也接受（只要目录存在）
    for c in candidates:
        if Path(c).is_dir():
            return str(Path(c).absolute())
    return None


def _version_key(path: Path):
    """粗略版本排序键：把数字段转成 int。"""
    parts = []
    for token in path.name.replace("-", ".").split("."):
        parts.append((0, int(token)) if token.isdigit() else (1, token))
    return parts


def from_cache(config_dir: Path):
    cache = config_dir / "plugins" / "cache"
    if not cache.is_dir():
        return None
    found = []
    patterns = ("*/embstack/*", "embstack/*", "*/embstack", "embstack")
    seen = set()
    for pat in patterns:
        try:
            matches = list(cache.glob(pat))
        except OSError:
            continue
        for m in matches:
            if not m.is_dir():
                continue
            real = os.path.normcase(os.path.realpath(str(m)))
            if real in seen:
                continue
            seen.add(real)
            if is_plugin_root(m):
                found.append(m)
    if not found:
        return None
    # 若某目录下还有版本子目录，优先更深一层的匹配；按版本名排序取最高
    found.sort(key=_version_key)
    return str(found[-1].absolute())


def resolve(config_dir: Path | None = None):
    here = Path(__file__).resolve().parent.parent
    agy = antigravity_install()
    if not config_dir:
        if is_embstack_root(here):
            return str(here), "script_location"
        if os.environ.get("ANTIGRAVITY_AGENT") and not os.environ.get("CLAUDECODE") and is_embstack_root(agy):
            return str(agy.absolute()), "antigravity"
        if os.environ.get("CODEX_THREAD_ID") and not os.environ.get("CLAUDECODE"):
            found = codex_install()
            if found:
                return found, "codex"
    cfg = default_config_dir(config_dir)
    src = from_installed_plugins(cfg)
    if src:
        return src, "installed_plugins"
    cache = from_cache(cfg)
    if cache:
        return cache, "cache"
    env_root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env_root and is_plugin_root(env_root):
        return str(Path(env_root).absolute()), "env"
    if not config_dir and is_embstack_root(agy):
        return str(agy.absolute()), "antigravity"
    if not config_dir:
        found = codex_install()
        if found:
            return found, "codex"
    if is_plugin_root(here):
        return str(here), "script_location"
    return None, "not_found"


def _force_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None) -> int:
    _force_utf8_stdio()
    p = argparse.ArgumentParser(prog="resolve_plugin_root.py")
    p.add_argument("--config-dir", default=None)
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    root, source = resolve(args.config_dir)
    if args.json:
        print(json.dumps({"plugin_root": root, "source": source}, ensure_ascii=False))
    elif root:
        print(root)
    else:
        print("embstack: 找不到插件根（脚本位置和 Claude Code、Antigravity、Codex 的安装目录均未找到）",
              file=sys.stderr)
    return 0 if root else 1


if __name__ == "__main__":
    sys.exit(main())
