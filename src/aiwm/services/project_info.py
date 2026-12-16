"""Facts about a project folder for the Projects tab: declared ports, how to run it, Docker details.

Read-only. Parses the top-level files of the folder; for Docker it takes the resolved compose
configuration from the docker CLI (injected, so tests need no Docker). Nothing is started here.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

COMPOSE_FILE_NAMES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
UI_HOST = "localhost"
SCAN_DEPTH = 2  # folder levels below the project root that are searched for config files
SKIP_DIRS = frozenset({"node_modules", ".venv", "venv", ".git", "__pycache__", "dist", "build", ".next", "target"})

_PORT_IN_SCRIPT = re.compile(r"(?:--port[= ]|-p[= ]|PORT=)(\d{2,5})")
_ENV_PORT = re.compile(r"^\s*([A-Z0-9_]*PORT)\s*=\s*(\d{2,5})\s*$", re.MULTILINE)
_EXPOSE = re.compile(r"^\s*EXPOSE\s+(.+)$", re.IGNORECASE | re.MULTILINE)
_FROM = re.compile(r"^\s*FROM\s+(\S+)", re.IGNORECASE | re.MULTILINE)
_CMD = re.compile(r"^\s*(?:CMD|ENTRYPOINT)\s+(.+)$", re.IGNORECASE | re.MULTILINE)
_RUN_SCRIPTS = ("dev", "start")

# Returns (resolved compose config, None) or (None, reason docker could not resolve it).
ComposeConfigReader = Callable[[str], "tuple[dict | None, str | None]"]


@dataclass(frozen=True)
class PortInfo:
    """A port the project declares, and where it was found."""
    port: int
    source: str


@dataclass(frozen=True)
class RunPlan:
    """How the project is started: a label for the button, the argv, and the folder to run it in."""
    label: str
    argv: list[str]
    cwd: str


@dataclass(frozen=True)
class ServiceInfo:
    """One compose service as the resolved configuration describes it."""
    name: str
    image: str | None
    build_context: str | None
    ports: list[str]  # "host:container/proto" or "container/proto" when unpublished


@dataclass(frozen=True)
class DockerfileInfo:
    """What a Dockerfile says: its base image, exposed ports and start command."""
    path: str
    base_image: str | None
    exposed: list[int]
    command: str | None


@dataclass(frozen=True)
class DockerInfo:
    """Docker facts for a project folder; compose_file is None when only Dockerfiles exist."""
    compose_file: str | None  # path relative to the project root, e.g. "infra/docker-compose.yml"
    services: list[ServiceInfo]
    dockerfiles: list[DockerfileInfo]


@dataclass
class ProjectInfo:
    """Everything the Projects detail pane shows for one folder."""
    path: str
    run: RunPlan | None = None
    ports: list[PortInfo] = field(default_factory=list)
    docker: DockerInfo | None = None
    notes: list[str] = field(default_factory=list)  # things the user should know, e.g. why compose could not be read

    @property
    def urls(self) -> list[str]:
        """Browser URLs for the declared host ports, without duplicates, in discovery order."""
        seen: list[str] = []
        for p in self.ports:
            url = f"http://{UI_HOST}:{p.port}"
            if url not in seen:
                seen.append(url)
        return seen


def parse_dockerfile(text: str, path: str) -> DockerfileInfo:
    """Extract the base image, EXPOSE ports and last CMD/ENTRYPOINT from Dockerfile text."""
    froms = _FROM.findall(text)
    exposed: list[int] = []
    for group in _EXPOSE.findall(text):
        for token in group.split():
            digits = token.split("/")[0]
            if digits.isdigit():
                exposed.append(int(digits))
    cmds = _CMD.findall(text)
    return DockerfileInfo(path=path, base_image=froms[-1] if froms else None, exposed=exposed,
                          command=cmds[-1].strip() if cmds else None)


def parse_env_ports(text: str) -> list[PortInfo]:
    """Ports declared in a .env file as NAME_PORT=number lines (PORT included)."""
    return [PortInfo(int(port), f".env {name}") for name, port in _ENV_PORT.findall(text)]


def parse_package_scripts(text: str) -> dict[str, str]:
    """The ``scripts`` map of a package.json, or an empty dict if it is missing or invalid."""
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return {k: v for k, v in scripts.items() if isinstance(v, str)} if isinstance(scripts, dict) else {}


def parse_compose_services(data: dict) -> list[ServiceInfo]:
    """Services from ``docker compose config --format json`` output."""
    services = []
    for name, svc in (data.get("services") or {}).items():
        build = svc.get("build")
        context = build.get("context") if isinstance(build, dict) else (build if isinstance(build, str) else None)
        ports = []
        for p in svc.get("ports") or []:
            target = p.get("target")
            proto = p.get("protocol", "tcp")
            published = p.get("published")
            ports.append(f"{published}:{target}/{proto}" if published else f"{target}/{proto}")
        services.append(ServiceInfo(name=name, image=svc.get("image"), build_context=context, ports=ports))
    return services


def _published_ports(services: list[ServiceInfo]) -> list[PortInfo]:
    out = []
    for svc in services:
        for spec in svc.ports:
            host = spec.split("/")[0].split(":")
            if len(host) == 2 and host[0].isdigit():
                out.append(PortInfo(int(host[0]), f"compose: {svc.name}"))
    return out


def _script_ports(scripts: dict[str, str]) -> list[PortInfo]:
    out = []
    for name, cmd in scripts.items():
        for m in _PORT_IN_SCRIPT.findall(cmd):
            out.append(PortInfo(int(m), f"package.json {name}"))
    return out


def _run_plan(root: Path, compose_dir: Path | None, package_scripts: dict[str, str]) -> RunPlan | None:
    if compose_dir is not None:
        return RunPlan("docker compose up --build", ["docker", "compose", "up", "--build"], str(compose_dir))
    for name in _RUN_SCRIPTS:
        if name in package_scripts:
            return RunPlan(f"npm run {name}", ["npm", "run", name], str(root))
    return None


def _walk(root: Path, depth: int = SCAN_DEPTH):
    """Yield files under ``root`` up to ``depth`` folder levels down, skipping dependency and build folders."""
    try:
        entries = sorted(root.iterdir(), key=lambda e: e.name.lower())
    except OSError:
        return
    subdirs = []
    for e in entries:
        if e.is_file():
            yield e  # this folder's files first, so the shallowest match wins
        elif e.is_dir() and depth > 0 and e.name not in SKIP_DIRS and not e.name.startswith("."):
            subdirs.append(e)
    for d in subdirs:
        yield from _walk(d, depth - 1)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def collect_project_info(path: str, compose_reader: ComposeConfigReader) -> ProjectInfo:
    """Gather everything about the project folder at ``path``.

    Searches the root and up to SCAN_DEPTH levels below it, so a compose file in ``infra/`` or
    Dockerfiles in ``backend/`` are found. Run plans use the folder that holds the file they need.

    Args:
        path: Project folder.
        compose_reader: Returns (resolved compose config, None) or (None, reason) for a folder.

    Returns:
        A ProjectInfo; empty fields when nothing recognised is found. Never raises on bad files.
    """
    root = Path(path)
    info = ProjectInfo(path=path)
    if not root.is_dir():
        return info

    files = list(_walk(root))
    compose_path = next((f for f in files if f.name in COMPOSE_FILE_NAMES), None)
    services: list[ServiceInfo] = []
    if compose_path is not None:
        data, reason = compose_reader(str(compose_path.parent))
        if data:
            services = parse_compose_services(data)
        elif reason:
            info.notes.append(f"Compose config not resolved: {reason}")

    dockerfiles = [parse_dockerfile(_read(f), str(f.relative_to(root)).replace("\\", "/"))
                   for f in files if f.name.startswith("Dockerfile")]
    if compose_path is not None or dockerfiles:
        rel_compose = str(compose_path.relative_to(root)).replace("\\", "/") if compose_path else None
        info.docker = DockerInfo(compose_file=rel_compose, services=services, dockerfiles=dockerfiles)

    ports: list[PortInfo] = list(_published_ports(services))
    for df in dockerfiles:
        ports += [PortInfo(port, f"{df.path} EXPOSE") for port in df.exposed]
    root_scripts: dict[str, str] = {}
    for f in files:
        if f.name == ".env":
            ports += parse_env_ports(_read(f))
        elif f.name == "package.json":
            scripts = parse_package_scripts(_read(f))
            ports += _script_ports(scripts)
            if f.parent == root:
                root_scripts = scripts
    info.ports = ports
    info.run = _run_plan(root, compose_path.parent if compose_path is not None else None, root_scripts)
    return info
