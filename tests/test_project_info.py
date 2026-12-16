"""Project info detection: declared ports, run plan and Docker facts from local files (no Docker needed)."""
import json

from aiwm.services.project_info import (collect_project_info, parse_compose_services, parse_dockerfile,
                                        parse_env_ports, parse_package_scripts)

COMPOSE = {
    "services": {
        "web": {"image": "app:latest", "build": {"context": "."}, "ports": [{"mode": "ingress", "target": 8000, "published": "8080", "protocol": "tcp"}]},
        "db": {"image": "postgres:16", "ports": [{"target": 5432, "protocol": "tcp"}]},
    }
}


def _reader(data):
    return lambda path: (data, None)


def test_dockerfile_base_image_exposed_ports_and_command():
    text = "FROM python:3.14-slim\nEXPOSE 8000 9000/tcp\nCMD [\"uvicorn\", \"app:app\"]\n"
    df = parse_dockerfile(text, "Dockerfile")
    assert df.base_image == "python:3.14-slim"
    assert df.exposed == [8000, 9000]
    assert df.command == '["uvicorn", "app:app"]'


def test_env_ports_and_package_scripts():
    assert [(p.port, p.source) for p in parse_env_ports("PORT=3000\nDEBUG=1\nAPI_PORT=8081\n")] == [
        (3000, ".env PORT"), (8081, ".env API_PORT")]
    assert parse_package_scripts(json.dumps({"scripts": {"dev": "vite --port 5173"}})) == {"dev": "vite --port 5173"}
    assert parse_package_scripts("not json") == {}


def test_compose_services_map_published_and_unpublished_ports():
    services = {s.name: s for s in parse_compose_services(COMPOSE)}
    assert services["web"].ports == ["8080:8000/tcp"]
    assert services["web"].build_context == "."
    assert services["db"].ports == ["5432/tcp"] and services["db"].image == "postgres:16"


def test_compose_project_gets_docker_up_run_plan_and_published_url(tmp_path):
    (tmp_path / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    info = collect_project_info(str(tmp_path), _reader(COMPOSE))
    assert info.run.argv == ["docker", "compose", "up", "--build"]
    assert info.urls == ["http://localhost:8080"]
    assert info.docker.compose_file == "compose.yaml"
    assert {s.name for s in info.docker.services} == {"web", "db"}


def test_node_project_uses_dev_script_and_its_port(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"dev": "vite --port 5173", "start": "node server.js"}}), encoding="utf-8")
    info = collect_project_info(str(tmp_path), _reader(None))
    assert info.run.argv == ["npm", "run", "dev"]
    assert info.urls == ["http://localhost:5173"]
    assert info.docker is None


def test_dockerfile_without_compose_has_docker_info_but_no_compose_run(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM node:22\nEXPOSE 3000\n", encoding="utf-8")
    info = collect_project_info(str(tmp_path), _reader(None))
    assert info.docker.compose_file is None and info.docker.dockerfiles[0].base_image == "node:22"
    assert info.run is None
    assert info.urls == ["http://localhost:3000"]


def test_compose_two_levels_down_runs_from_its_own_folder(tmp_path):
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "Dockerfile").write_text("FROM python:3.14\nEXPOSE 8000\n", encoding="utf-8")
    seen = []
    info = collect_project_info(str(tmp_path), lambda folder: seen.append(folder) or (COMPOSE, None))
    assert seen == [str(tmp_path / "infra")]  # compose config read from the folder that holds the file
    assert info.run.cwd == str(tmp_path / "infra")
    assert info.docker.compose_file == "infra/docker-compose.yml"
    assert info.docker.dockerfiles[0].path == "backend/Dockerfile"


def test_skips_dependency_folders(tmp_path):
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
    info = collect_project_info(str(tmp_path), _reader(None))
    assert info.docker is None


def test_empty_or_missing_folder_gives_no_facts(tmp_path):
    info = collect_project_info(str(tmp_path), _reader(None))
    assert info.run is None and info.ports == [] and info.docker is None
    assert collect_project_info(str(tmp_path / "missing"), _reader(None)).urls == []


def test_unresolvable_compose_reports_the_reason(tmp_path):
    (tmp_path / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    info = collect_project_info(str(tmp_path), lambda folder: (None, "set CPDR_VERSION in .env"))
    assert info.notes == ["Compose config not resolved: set CPDR_VERSION in .env"]
    assert info.run.argv == ["docker", "compose", "up", "--build"]  # still runnable, docker reports the problem
