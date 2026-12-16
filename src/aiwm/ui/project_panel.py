"""HTML for the Projects detail pane. Pure: takes facts and port states, returns markup (no Qt)."""
from __future__ import annotations

import html

from ..services.project_info import ProjectInfo


def render_project_html(name: str, info: ProjectInfo, port_status: dict[int, bool]) -> str:
    """Render one project's facts as HTML.

    Args:
        name: Project name shown as the heading.
        info: Facts from ``collect_project_info``.
        port_status: Port number -> True if something is listening on it now.

    Returns:
        HTML fragment, with all file-derived text escaped.
    """
    e = html.escape
    parts = [f"<h3>{e(name)}</h3>", f"<p>{e(info.path)}</p>"]
    for note in info.notes:
        parts.append(f"<p><b>Note:</b> {e(note)}</p>")
    if info.run:
        parts.append(f"<p><b>Run:</b> <code>{e(' '.join(info.run.argv))}</code> in <code>{e(info.run.cwd)}</code></p>")
    else:
        parts.append("<p><b>Run:</b> none detected</p>")

    if info.ports:
        sources: dict[int, list[str]] = {}
        for p in info.ports:
            sources.setdefault(p.port, [])
            if p.source not in sources[p.port]:
                sources[p.port].append(p.source)
        parts.append("<p><b>Ports</b></p><ul>")
        for port, where in sources.items():
            state = "listening now" if port_status.get(port) else "not running"
            parts.append(f"<li>{port} &mdash; {e('; '.join(where))} &mdash; {state}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p><b>Ports:</b> none declared</p>")

    if info.urls:
        parts.append("<p><b>UI:</b> " + ", ".join(e(u) for u in info.urls) + "</p>")

    if info.docker:
        d = info.docker
        parts.append("<p><b>Docker</b></p>")
        if d.compose_file:
            parts.append(f"<p>Compose file: <code>{e(d.compose_file)}</code></p><ul>")
            for s in d.services:
                ports = ", ".join(s.ports) if s.ports else "no ports"
                build = f"build {e(s.build_context)}" if s.build_context else "no build"
                parts.append(f"<li><b>{e(s.name)}</b> &mdash; image {e(s.image or '—')}; {build}; {e(ports)}</li>")
            parts.append("</ul>")
        for df in d.dockerfiles:
            exposed = ", ".join(str(x) for x in df.exposed) if df.exposed else "none"
            parts.append(f"<p><code>{e(df.path)}</code>: base {e(df.base_image or '—')}; exposes {e(exposed)}; "
                         f"command <code>{e(df.command or '—')}</code></p>")
    return "".join(parts)
