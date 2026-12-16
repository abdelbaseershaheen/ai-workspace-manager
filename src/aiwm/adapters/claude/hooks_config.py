"""Install / preview / uninstall the manager's hooks in Claude Code user settings.

Safety properties:
  * only the ``hooks`` key is touched; every other setting and every foreign hook is preserved
  * our handlers are identified by their script path (inside the manager's runtime dir)
  * a timestamped backup is written before any change; writes are atomic; result re-validated
  * the collector runs from a *copied* runtime (``<AIWM_HOME>/runtime``), so editing the repo
    can never break hooks in the user's running sessions
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path

from ...launcher import COLLECTOR_FLAG, EXECUTABLE_NAME

from ...paths import aiwm_home, backups_dir, claude_config_dir
from ...persistence.db import utc_now

EVENTS = (
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
    "PermissionRequest", "Notification", "Stop", "StopFailure", "Interrupt",
    "PreCompact", "PostCompact", "TaskCreated", "TaskCompleted", "SessionEnd",
)
HOOK_TIMEOUT_S = 10
_PKG_SUBDIRS = ("", "adapters", "adapters/claude", "collector", "domain", "persistence", "persistence/migrations", "platform")


class HookConfigError(Exception):
    """settings.json unreadable/invalid, or the result failed validation."""


def settings_path(config_dir: Path | None = None) -> Path:
    return (config_dir or claude_config_dir()) / "settings.json"


def runtime_dir() -> Path:
    return aiwm_home() / "runtime"


def hook_script() -> Path:
    return runtime_dir() / "aiwm" / "collector" / "hook_entry.py"


def interpreter() -> str:
    """A stable interpreter: the base Python behind the venv (the collector is stdlib-only)."""
    base = getattr(sys, "_base_executable", None) or sys.executable
    return str(Path(base).resolve())


def bootstrap_code(script: Path | None = None) -> str:
    """Inline ``-c`` program that runs the collector and ALWAYS exits 0.

    Running ``python -I <missing script>`` exits 2, which Claude Code treats as a BLOCKING hook
    error (PreToolUse/UserPromptSubmit/Stop). The script can be missing during a runtime
    redeploy or after the data folder is deleted while hooks remain, so the handler never
    names the script as python's argument directly.
    """
    script = script or hook_script()
    return ("import os\ntry:\n import runpy\n runpy.run_path(" + repr(str(script)) + ", run_name='__main__')\n"
            "except BaseException:\n pass\nos._exit(0)")


def is_frozen() -> bool:
    """True inside the PyInstaller executable: there is no Python to call, so the exe runs the collector itself."""
    return bool(getattr(sys, "frozen", False))


def handler() -> dict:
    if is_frozen():
        return {"type": "command", "command": sys.executable, "args": [COLLECTOR_FLAG], "timeout": HOOK_TIMEOUT_S}
    return {"type": "command", "command": interpreter(), "args": ["-I", "-c", bootstrap_code()], "timeout": HOOK_TIMEOUT_S}


def _is_ours(h: dict) -> bool:
    args = h.get("args") or []
    if list(args) == [COLLECTOR_FLAG] and Path(str(h.get("command", ""))).name.lower() == EXECUTABLE_NAME.lower():
        return True  # handler installed by the packaged executable
    blob = " ".join([str(h.get("command", ""))] + [str(a) for a in args]).replace("\\\\", "\\").lower()
    return str(runtime_dir()).lower() in blob and "hook_entry.py" in blob


def load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise HookConfigError(f"cannot parse {path}: {e} — refusing to modify") from e
    if not isinstance(data, dict):
        raise HookConfigError(f"{path} is not a JSON object — refusing to modify")
    return data


def without_ours(settings: dict) -> dict:
    """Copy of settings with every manager handler removed (foreign hooks untouched)."""
    s = copy.deepcopy(settings)
    hooks = s.get("hooks")
    if not isinstance(hooks, dict):
        return s
    for ev in list(hooks):
        groups = hooks[ev] if isinstance(hooks[ev], list) else []
        new_groups = []
        for g in groups:
            if not isinstance(g, dict):
                new_groups.append(g)
                continue
            hs = [h for h in g.get("hooks", []) if not (isinstance(h, dict) and _is_ours(h))]
            if hs:
                new_groups.append({**g, "hooks": hs})
            elif not g.get("hooks"):
                new_groups.append(g)
        if new_groups:
            hooks[ev] = new_groups
        else:
            del hooks[ev]
    if not hooks:
        del s["hooks"]
    return s


def with_ours(settings: dict) -> dict:
    """Copy of settings with exactly one manager handler per event (idempotent)."""
    s = without_ours(settings)
    hooks = s.setdefault("hooks", {})
    for ev in EVENTS:
        hooks.setdefault(ev, []).append({"hooks": [handler()]})
    return s


def preview(config_dir: Path | None = None) -> tuple[dict, dict]:
    """(current hooks section, proposed hooks section) — nothing is written."""
    cur = load_settings(settings_path(config_dir))
    return cur.get("hooks", {}), with_ours(cur).get("hooks", {})


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    dest = backups_dir() / f"claude-settings-{utc_now().replace(':', '').replace('.', '')}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    return dest


def _atomic_write(path: Path, data: dict) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    json.loads(text)  # validate
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".aiwm-tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def source_fingerprint(pkg: Path | None = None) -> str:
    """sha256 over the collector runtime's files (relative path + bytes), first 12 hex chars."""
    import hashlib
    pkg = pkg or Path(__file__).resolve().parents[2]
    h = hashlib.sha256()
    for sub in _PKG_SUBDIRS:
        d = pkg / sub
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.is_file() and f.suffix in (".py", ".sql"):
                h.update(f"{sub}/{f.name}".encode())
                h.update(f.read_bytes())
    return h.hexdigest()[:12]


def deployed_fingerprint() -> str | None:
    p = runtime_dir() / "aiwm" / "VERSION"
    return p.read_text(encoding="utf-8").strip() if p.is_file() else None


def deploy_runtime(src_pkg: Path | None = None) -> Path:
    """Copy the stdlib-only collector packages into the runtime dir (replaced atomically-ish)."""
    src_pkg = src_pkg or Path(__file__).resolve().parents[2]  # .../src/aiwm
    dst = runtime_dir() / "aiwm"
    staging = runtime_dir() / "aiwm.new"
    if staging.exists():
        shutil.rmtree(staging)
    for sub in _PKG_SUBDIRS:
        (staging / sub).mkdir(parents=True, exist_ok=True)
        for f in (src_pkg / sub).iterdir():
            if f.is_file() and f.suffix in (".py", ".sql"):
                shutil.copy2(f, staging / sub / f.name)
    (staging / "VERSION").write_text(source_fingerprint(src_pkg), encoding="utf-8")
    old = runtime_dir() / "aiwm.old"
    if old.exists():
        shutil.rmtree(old)
    if dst.exists():
        os.replace(dst, old)
    os.replace(staging, dst)
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
    return dst


def install(config_dir: Path | None = None) -> Path | None:
    """Deploy runtime + add our handlers. Returns the backup path (None if no prior file)."""
    path = settings_path(config_dir)
    cur = load_settings(path)
    if not is_frozen():  # the packaged exe carries the collector inside itself
        deploy_runtime()
    backup = _backup(path)
    new = with_ours(cur)
    _atomic_write(path, new)
    check = load_settings(path)
    if {k: v for k, v in check.items() if k != "hooks"} != {k: v for k, v in cur.items() if k != "hooks"}:
        raise HookConfigError("post-write validation failed: non-hook settings changed")
    return backup


def uninstall(config_dir: Path | None = None) -> Path | None:
    """Remove only our handlers. Returns backup path."""
    path = settings_path(config_dir)
    cur = load_settings(path)
    new = without_ours(cur)
    if new == cur:
        return None
    backup = _backup(path)
    _atomic_write(path, new)
    return backup


def status(config_dir: Path | None = None) -> dict:
    """Which events currently have our handler; whether the runtime + interpreter exist."""
    cur = load_settings(settings_path(config_dir)).get("hooks", {})
    installed = sorted(ev for ev, groups in cur.items() if isinstance(groups, list)
                       and any(isinstance(g, dict) and any(isinstance(h, dict) and _is_ours(h) for h in g.get("hooks", [])) for g in groups))
    return {"installed_events": installed, "missing_events": [e for e in EVENTS if e not in installed],
            "runtime_ok": is_frozen() or hook_script().is_file(), "runtime_version": deployed_fingerprint(),
            "source_version": source_fingerprint(), "runtime_current": is_frozen() or deployed_fingerprint() == source_fingerprint(), "interpreter": interpreter(), "interpreter_ok": Path(interpreter()).is_file()}
