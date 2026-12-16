import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HOOK_ENTRY = REPO / "src" / "aiwm" / "collector" / "hook_entry.py"
SIM_AGENT = REPO / "tests" / "sim" / "sim_agent.py"
# On Windows a venv python.exe is a launcher that spawns the real interpreter as a CHILD, so
# its pid is not the pid that runs the script. Simulated agents must use the base interpreter.
BASE_PY = getattr(sys, "_base_executable", sys.executable)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated manager home + Claude config dir. Never touches the real ~/.claude."""
    home = tmp_path / "aiwm_home"
    cfg = tmp_path / "claude_cfg"
    (cfg / "projects").mkdir(parents=True)
    monkeypatch.setenv("AIWM_HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    return {"home": home, "cfg": cfg, "tmp": tmp_path}


@pytest.fixture
def conn(env):
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    c = open_db(db_path())
    yield c
    c.close()


def new_sid() -> str:
    return str(uuid.uuid4())


def make_project(tmp: Path, name: str) -> Path:
    d = tmp / "projects" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def make_transcript(cfg: Path, sid: str, cwd: Path) -> Path:
    d = cfg / "projects" / ("enc-" + cwd.name)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{sid}.jsonl"
    p.write_text('{"type":"user"}\n', encoding="utf-8")
    return p


def payload(event: str, sid: str, cwd: Path, cfg: Path | None = None, **extra) -> dict:
    """Real-shaped hook payload (field names as captured from Claude Code 2.1.346)."""
    p = {"session_id": sid, "transcript_path": str((cfg or cwd) / "projects" / "x" / f"{sid}.jsonl"),
         "cwd": str(cwd), "hook_event_name": event, "permission_mode": "default"}
    p.update(extra)
    return p


class SimAgent:
    """A real process standing in for claude.exe; runs the real collector as its child."""

    def __init__(self, tmp: Path, payloads: list[dict], stay_alive: bool = True):
        self.file = tmp / f"sim-{uuid.uuid4().hex[:8]}.json"
        self.file.write_text(json.dumps(payloads), encoding="utf-8")
        self.proc = subprocess.Popen([BASE_PY, str(SIM_AGENT), str(self.file), "stay" if stay_alive else "exit", str(HOOK_ENTRY)])
        deadline = time.time() + 60
        done = Path(str(self.file) + ".done")
        while not done.exists():
            if time.time() > deadline:
                raise TimeoutError("sim agent did not finish emitting events")
            time.sleep(0.05)

    @property
    def pid(self) -> int:
        return self.proc.pid

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait(10)
