"""Apply the golden-rules starter kit to a project folder.

Copies the kit's files into the project, adding only the ones that are missing. It never
overwrites: a file the project already has (its own CLAUDE.md, continuity file...) is kept.
Templates lose their ``.template`` suffix (``SESSION_CONTINUITY.template.md`` becomes
``SESSION_CONTINUITY.md``). The kit's own README and SETUP are not copied.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

KIT_DOCS_ONLY = frozenset({"README.md", "SETUP.md"})  # documentation for the kit itself, not project files
TEMPLATE_SUFFIX = ".template"


class StarterKitError(Exception):
    """The kit or the project folder is not usable."""


@dataclass(frozen=True)
class KitFile:
    """One file the kit provides: where it comes from, and where it lands in the project (relative)."""
    source: Path
    target: str


@dataclass
class ApplyReport:
    """What :func:`apply` did: files copied, and files left alone because the project already had them."""
    created: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def is_kit(kit_dir: Path) -> bool:
    """Whether ``kit_dir`` looks like a starter kit (it has the kit's CLAUDE.md)."""
    return (kit_dir / "CLAUDE.md").is_file()


def plan(kit_dir: Path) -> list[KitFile]:
    """List the kit's project files with their target names.

    Args:
        kit_dir: the starter kit folder.
    Returns:
        Files in a stable order, excluding the kit's own docs and anything under ``.git``.
    Raises:
        StarterKitError: the kit folder does not exist.
    """
    if not kit_dir.is_dir():
        raise StarterKitError(f"starter kit not found: {kit_dir}")
    files: list[KitFile] = []
    for src in sorted(kit_dir.rglob("*")):
        if not src.is_file() or ".git" in src.relative_to(kit_dir).parts:
            continue
        rel = src.relative_to(kit_dir)
        if rel.as_posix() in KIT_DOCS_ONLY:
            continue
        target = rel.with_name(rel.name.replace(TEMPLATE_SUFFIX, "")) if TEMPLATE_SUFFIX in rel.name else rel
        files.append(KitFile(source=src, target=target.as_posix()))
    return files


def missing(project_dir: Path, kit_dir: Path) -> list[str]:
    """Target paths (relative to the project) the project does not have yet."""
    return [f.target for f in plan(kit_dir) if not (project_dir / f.target).exists()]


def apply(project_dir: Path, kit_dir: Path) -> ApplyReport:
    """Copy every missing kit file into ``project_dir``. Existing files are never touched.

    Args:
        project_dir: the project's root folder.
        kit_dir: the starter kit folder.
    Returns:
        An :class:`ApplyReport` listing created and skipped targets.
    Raises:
        StarterKitError: the project folder or the kit is missing, or a copy fails.
    """
    if not project_dir.is_dir():
        raise StarterKitError(f"project folder not found: {project_dir}")
    report = ApplyReport()
    for f in plan(kit_dir):
        dest = project_dir / f.target
        if dest.exists():
            report.skipped.append(f.target)
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f.source, dest)
        except OSError as exc:
            raise StarterKitError(f"could not copy {f.target}: {exc}") from exc
        report.created.append(f.target)
    return report
