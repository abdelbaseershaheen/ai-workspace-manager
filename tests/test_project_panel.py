"""Project detail HTML: facts shown, file-derived text escaped, port state reflected."""
from aiwm.services.project_info import DockerfileInfo, PortInfo, ProjectInfo, RunPlan
from aiwm.ui.project_panel import render_project_html


def test_renders_run_ports_and_listening_state():
    info = ProjectInfo(path="C:/p", run=RunPlan("npm run dev", ["npm", "run", "dev"], "C:/p"),
                       ports=[PortInfo(5173, "package.json dev"), PortInfo(3000, ".env PORT")])
    out = render_project_html("site", info, {5173: True, 3000: False})
    assert "npm run dev" in out and "5173" in out and "listening now" in out and "not running" in out
    assert "http://localhost:5173" in out


def test_no_run_and_no_ports_say_so():
    out = render_project_html("empty", ProjectInfo(path="C:/e"), {})
    assert "none detected" in out and "none declared" in out


def test_file_text_is_escaped():
    info = ProjectInfo(path="C:/p", ports=[PortInfo(8000, "<script>x</script>")],
                       docker=None)
    out = render_project_html("<b>name</b>", info, {})
    assert "<script>" not in out and "&lt;script&gt;" in out and "&lt;b&gt;name" in out


def test_dockerfile_facts_rendered():
    from aiwm.services.project_info import DockerInfo
    info = ProjectInfo(path="C:/p", docker=DockerInfo(compose_file=None, services=[],
                                                      dockerfiles=[DockerfileInfo("Dockerfile", "node:22", [3000], "node server.js")]))
    out = render_project_html("api", info, {})
    assert "node:22" in out and "3000" in out and "node server.js" in out


def test_same_port_from_several_sources_is_listed_once():
    info = ProjectInfo(path="C:/p", ports=[PortInfo(8000, "backend/Dockerfile EXPOSE"), PortInfo(8000, "compose: api")])
    out = render_project_html("api", info, {8000: False})
    assert out.count("8000") == 2  # once in the ports list and once in the UI URL
    assert "backend/Dockerfile EXPOSE; compose: api" in out
