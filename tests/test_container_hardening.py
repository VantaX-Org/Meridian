"""Container and deployment hardening, held on every compose file, Dockerfile and the Helm chart.

What this proves (security review B1, B2, M7, M8; CIS Docker Benchmark 4.1 and section 5):
- every image Meridian builds ends on a fixed, numeric, non-root USER;
- every compose service has cap_drop ALL and no-new-privileges, a read-only root filesystem (two listed
  exceptions, third-party images not yet run read-only), adds back only the capabilities measured for it, and only
  the updater and the one-shot volume-init run as root;
- no service is given the whole .env (no env_file), the frontend holds no key, database URL or Redis URL, beat
  holds no key, and only the migrate job holds the owner role's URL;
- the api and worker are given every variable the code reads (derived here from the source) and the NAME_FILE form
  of every secret api/secret_files.py accepts;
- Redis requires a password and every client URL carries it; the engine sidecar sits on its own network and is
  pinned by digest at release;
- the Helm chart sets the matching securityContext on every workload.
`docker compose config` is run on each compose file when Docker is available (the dev override is left out: it
requires a developer .env beside it).
"""
from __future__ import annotations

import ast
import functools
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from api.secret_files import SECRET_ENV_NAMES

ROOT = Path(__file__).resolve().parents[1]

# Compose files shipped to hosts or used as the base of a deployment; the dev override is checked separately.
HARDENED_COMPOSE = [
    "docker/docker-compose.customer.yml",
    "docker-compose.yml",
    "docker/docker-compose.updater.yml",
    "docker/docker-compose.customer.ollama.yml",
    "docker/docker-compose.monitoring.yml",
]
ALL_COMPOSE = HARDENED_COMPOSE + ["docker/docker-compose.secrets.yml", "docker-compose.dev.yml",
                                  "docker-compose.build.yml"]

# Third-party images whose write paths have not been measured read-only. Both still drop every capability.
READ_ONLY_EXCEPTIONS = {
    ("docker/docker-compose.customer.yml", "aletheia"),
    ("docker/docker-compose.customer.ollama.yml", "ollama"),
}
# Capabilities added back, per service, each measured as the minimum the image's entrypoint needs.
ALLOWED_CAPS = {
    "db": {"CHOWN", "DAC_READ_SEARCH", "FOWNER", "SETGID", "SETUID"},
    "redis": {"CHOWN", "SETGID", "SETUID"},
    "nginx": {"CHOWN", "NET_BIND_SERVICE", "SETGID", "SETUID"},
    "volume-init": {"CHOWN", "DAC_OVERRIDE", "FOWNER"},
    "updater": {"CHOWN", "DAC_OVERRIDE", "FOWNER"},
}
ROOT_ALLOWED = {"volume-init", "updater"}

# Variables the code reads that the api and worker deliberately do not get from .env, with the reason.
NOT_PASSED = {
    "DATABASE_URL_MIGRATE": "owner role: migrate job only",
    "MERIDIAN_APP_PASSWORD": "read by the migrations only: migrate job only",
    "STORAGE_SOURCE_ACCESS_KEY": "passed by update.sh with -e for the one-time MinIO copy",
    "STORAGE_SOURCE_SECRET_KEY": "passed by update.sh with -e for the one-time MinIO copy",
    "TENANT_ID": "db/seeds script run by hand",
    "ENV": "generic shell name (POSIX sh startup file); MERIDIAN_ENV is the setting",
}
SKIP_SOURCES = ("workers/ewm_flash/tools/",)  # a developer tool, in no image
SCAN_PACKAGES = ("api", "workers", "llm", "sap", "agents", "checks", "db")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")


def _load(rel: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / rel).read_text()) or {}


def _services(rel: str) -> dict[str, dict[str, Any]]:
    return _load(rel).get("services") or {}


def _env(svc: dict[str, Any]) -> dict[str, Any]:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        return dict((e.split("=", 1) + [None])[:2] for e in env)
    return dict(env)


def _is_env_read(call: ast.Call) -> bool:
    fn = ast.unparse(call.func)
    return fn.endswith(("environ.get", "getenv", "environ.setdefault", "environ.pop"))


@functools.lru_cache(maxsize=1)
def code_env_names() -> dict[str, set[str]]:
    """Every environment variable name the application code reads, with the files that read it.

    Literal reads (os.getenv("X"), os.environ["X"]), pydantic Settings fields and their aliases, and the indirect
    reads the code uses: a module-level constant or collection of names passed to getenv, and a module's own
    helper that passes its parameter to getenv (called with literals)."""
    found: dict[str, set[str]] = {}

    def add(name: object, rel: str) -> None:
        if isinstance(name, str) and ENV_NAME.match(name):
            found.setdefault(name, set()).add(rel)

    for pkg in SCAN_PACKAGES:
        for path in sorted((ROOT / pkg).rglob("*.py")):
            rel = str(path.relative_to(ROOT))
            if "migrations/versions" in rel or rel.startswith(SKIP_SOURCES):
                continue
            tree = ast.parse(path.read_text())
            dynamic = False
            helpers: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and _is_env_read(node) and node.args:
                    arg = node.args[0]
                    if isinstance(arg, ast.Constant):
                        add(arg.value, rel)
                    else:
                        dynamic = True
                if isinstance(node, ast.Subscript) and ast.unparse(node.value).endswith("environ"):
                    if isinstance(node.slice, ast.Constant):
                        add(node.slice.value, rel)
                if isinstance(node, ast.FunctionDef):
                    params = {a.arg for a in node.args.args}
                    for sub in ast.walk(node):
                        if (isinstance(sub, ast.Call) and _is_env_read(sub) and sub.args
                                and isinstance(sub.args[0], ast.Name) and sub.args[0].id in params):
                            helpers.add(node.name)
                if isinstance(node, ast.ClassDef) and any("BaseSettings" in ast.unparse(b) for b in node.bases):
                    for st in node.body:
                        if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                            aliases = [c.value for c in ast.walk(st.value) if isinstance(c, ast.Constant)
                                       and isinstance(c.value, str) and ENV_NAME.match(c.value)] if st.value else []
                            if st.value is not None and "validation_alias" in ast.unparse(st.value) and aliases:
                                for a in aliases:
                                    add(a, rel)
                            else:
                                add(st.target.id.upper(), rel)
            if dynamic:
                for st in tree.body:  # module-level names and collections of names
                    if isinstance(st, (ast.Assign, ast.AnnAssign)) and st.value is not None:
                        for c in ast.walk(st.value):
                            if isinstance(c, ast.Constant):
                                add(c.value, rel)
            if helpers:
                for node in ast.walk(tree):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers
                            and node.args and isinstance(node.args[0], ast.Constant)):
                        add(node.args[0].value, rel)
    return found


# ---------------------------------------------------------------------------------------------------------------
# Dockerfiles


def _final_stage_user(rel: str) -> str | None:
    lines = [ln.strip() for ln in (ROOT / rel).read_text().splitlines()]
    last_from = max(i for i, ln in enumerate(lines) if ln.upper().startswith("FROM "))
    users = [ln.split(None, 1)[1] for ln in lines[last_from:] if ln.upper().startswith("USER ")]
    return users[-1] if users else None


@pytest.mark.parametrize("rel", ["docker/Dockerfile.api.prod", "docker/Dockerfile.worker.prod",
                                 "docker/Dockerfile.updater", "docker/Dockerfile.rfc",
                                 "docker/Dockerfile.frontend.prod"])
def test_image_runs_as_numeric_non_root_user(rel: str) -> None:
    user = _final_stage_user(rel)
    assert user, f"{rel}: the final stage sets no USER"
    uid, _, gid = user.partition(":")
    assert uid.isdigit() and int(uid) > 0, f"{rel}: USER {user} is not a numeric non-root uid"
    assert not gid or (gid.isdigit() and int(gid) > 0), f"{rel}: USER {user} has a root or named group"


@pytest.mark.parametrize("rel", ["docker/Dockerfile.api.prod", "docker/Dockerfile.worker.prod"])
def test_app_images_prepare_writable_paths_for_uid_10001(rel: str) -> None:
    text = (ROOT / rel).read_text()
    assert "useradd --system --uid 10001" in text
    for path in ("/var/lib/meridian", "/var/tmp/meridian-duckdb", "/aletheia-data"):
        assert re.search(rf"chown 10001:10001[^\n]*{re.escape(path)}", text), f"{rel}: {path} not handed to 10001"
    assert "PYTHONDONTWRITEBYTECODE=1" in text


def test_rfc_overlay_builds_as_root_and_ends_non_root() -> None:
    lines = [ln.strip() for ln in (ROOT / "docker/Dockerfile.rfc").read_text().splitlines()]
    users = [(i, ln) for i, ln in enumerate(lines) if ln.startswith("USER ")]
    first_run = next(i for i, ln in enumerate(lines) if ln.startswith("RUN "))
    assert users[0][1] == "USER root" and users[0][0] < first_run
    assert users[-1][1] == "USER 10001:10001"


# ---------------------------------------------------------------------------------------------------------------
# Compose: runtime restrictions


@pytest.mark.parametrize("rel", HARDENED_COMPOSE)
def test_every_service_drops_capabilities_and_privilege_gain(rel: str) -> None:
    for name, svc in _services(rel).items():
        assert svc.get("cap_drop") == ["ALL"], f"{rel}:{name} cap_drop"
        assert "no-new-privileges:true" in (svc.get("security_opt") or []), f"{rel}:{name} no-new-privileges"
        assert not svc.get("privileged"), f"{rel}:{name} privileged"
        extra = set(svc.get("cap_add") or []) - ALLOWED_CAPS.get(name, set())
        assert not extra, f"{rel}:{name} adds capabilities {sorted(extra)}"
        assert "env_file" not in svc, f"{rel}:{name} is given the whole .env"
        user = str(svc.get("user", ""))
        if user.split(":")[0] in ("0", "root"):
            assert name in ROOT_ALLOWED, f"{rel}:{name} runs as root"


# Services allowed a process limit above the 512 of the x-hardening anchor: threads count against pids_limit.
PIDS_ABOVE_DEFAULT = {"db": 2048, "api": 2048, "worker": 4096, "aletheia": 1024, "ollama": 1024}


@pytest.mark.parametrize("rel", HARDENED_COMPOSE)
def test_every_service_has_a_process_and_open_file_limit(rel: str) -> None:
    """CIS Docker Benchmark section 5 (a PIDs cgroup limit, ulimits set explicitly): a fork bomb or a thread
    leak stops at the service's own limit, and open files are bounded."""
    for name, svc in _services(rel).items():
        pids = svc.get("pids_limit")
        assert isinstance(pids, int) and 0 < pids <= PIDS_ABOVE_DEFAULT.get(name, 512), f"{rel}:{name} pids_limit {pids}"
        nofile = (svc.get("ulimits") or {}).get("nofile") or {}
        assert isinstance(nofile, dict) and 0 < nofile.get("soft", 0) <= nofile.get("hard", 0) <= 1_048_576, \
            f"{rel}:{name} ulimits.nofile {nofile}"


@pytest.mark.parametrize("rel", HARDENED_COMPOSE)
def test_every_service_has_a_read_only_root_filesystem(rel: str) -> None:
    for name, svc in _services(rel).items():
        if (rel, name) in READ_ONLY_EXCEPTIONS:
            assert svc.get("read_only") is not True, f"remove ({rel}, {name}) from READ_ONLY_EXCEPTIONS"
            continue
        assert svc.get("read_only") is True, f"{rel}:{name} root filesystem is writable"


@pytest.mark.parametrize("rel", ["docker/docker-compose.customer.yml", "docker-compose.yml"])
def test_writable_places_are_declared(rel: str) -> None:
    svcs = _services(rel)

    def mounts(name: str) -> set[str]:
        svc = svcs[name]
        targets = {str(t).split(":")[0] for t in svc.get("tmpfs") or []}
        for v in svc.get("volumes") or []:
            parts = str(v).split(":")
            if len(parts) >= 2 and parts[2:3] != ["ro"]:
                targets.add(parts[1])
        return targets

    # scratch on disk for the api and worker (large spills never sit in memory), tmpfs elsewhere
    assert "api_tmp" in str(svcs["api"]["volumes"]) and "/tmp" in mounts("api")
    assert "worker_tmp" in str(svcs["worker"]["volumes"]) and "/tmp" in mounts("worker")
    assert "/var/lib/meridian" in mounts("api")
    assert "/tmp/meridian-metrics" in mounts("worker")
    assert "/tmp" in mounts("beat") and "--schedule=/tmp/celerybeat-schedule" in svcs["beat"]["command"]
    assert {"/tmp", "/app/.next/cache"} <= mounts("frontend")
    assert {"/tmp", "/var/run/postgresql"} <= mounts("db")
    for name in ("api", "worker"):
        assert svcs[name]["environment"]["MERIDIAN_DUCKDB_TEMP_DIR"].endswith("/tmp/meridian-duckdb}")
    if "nginx" in svcs:
        assert {"/var/cache/nginx", "/var/run", "/tmp"} <= mounts("nginx")


@pytest.mark.parametrize("rel", ["docker/docker-compose.customer.yml", "docker-compose.yml"])
def test_one_shot_jobs_gate_the_app(rel: str) -> None:
    svcs = _services(rel)
    assert svcs["migrate"]["restart"] == "no" and svcs["volume-init"]["restart"] == "no"
    assert svcs["volume-init"]["network_mode"] == "none"
    assert "chown 10001:10001" in svcs["volume-init"]["command"][0]
    assert svcs["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    for name in ("api", "worker"):
        assert svcs[name]["depends_on"]["volume-init"]["condition"] == "service_completed_successfully"


def test_dev_override_only_relaxes_the_read_only_filesystem() -> None:
    for name, svc in _services("docker-compose.dev.yml").items():
        assert not svc.get("cap_add") and not svc.get("privileged") and "cap_drop" not in svc, name
        assert "security_opt" not in svc and "user" not in svc, name


def test_secrets_overlay_adds_only_secret_files() -> None:
    doc = _load("docker/docker-compose.secrets.yml")
    for name, svc in doc["services"].items():
        assert set(svc) <= {"secrets", "environment"}, name
        for key, value in _env(svc).items():
            assert key.endswith("_FILE") and str(value).startswith("/run/secrets/"), (name, key)
            assert key[: -len("_FILE")] in SECRET_ENV_NAMES, (name, key)
    assert "frontend" not in doc["services"] and "nginx" not in doc["services"]
    assert "DATABASE_URL_MIGRATE_FILE" not in _env(doc["services"]["api"])


# ---------------------------------------------------------------------------------------------------------------
# Compose: each service gets only its own variables


KEYS = {"CREDENTIAL_MASTER_KEY", "CREDENTIAL_MASTER_KEY_PREV", "MERIDIAN_DATA_KEY", "MERIDIAN_DATA_KEY_PREVIOUS"}
MIGRATE_ONLY = {"DATABASE_URL_MIGRATE", "MERIDIAN_APP_PASSWORD"}


@pytest.mark.parametrize("rel", ["docker/docker-compose.customer.yml", "docker-compose.yml"])
def test_frontend_holds_no_secret(rel: str) -> None:
    env = _env(_services(rel)["frontend"])
    assert set(env) <= {"INTERNAL_API_URL", "AUTH_MODE", "NEXT_PUBLIC_AUTH_MODE"}, sorted(env)


@pytest.mark.parametrize("rel", ["docker/docker-compose.customer.yml", "docker-compose.yml"])
def test_only_migrate_holds_the_owner_url(rel: str) -> None:
    svcs = _services(rel)
    for name, svc in svcs.items():
        env = set(_env(svc))
        held = {n for n in MIGRATE_ONLY if n in env or f"{n}_FILE" in env}
        assert held == (MIGRATE_ONLY if name == "migrate" else set()), (name, held)
    beat = set(_env(svcs["beat"]))
    assert not {k for k in KEYS if k in beat or f"{k}_FILE" in beat}, "beat holds a key"


@pytest.mark.parametrize("rel", ["docker/docker-compose.customer.yml", "docker-compose.yml"])
@pytest.mark.parametrize("service", ["api", "worker"])
def test_app_services_get_every_variable_the_code_reads(rel: str, service: str) -> None:
    env = set(_env(_services(rel)[service]))
    missing = {n: sorted(f) for n, f in code_env_names().items() if n not in env and n not in NOT_PASSED}
    assert not missing, f"{rel}:{service} lacks variables the code reads (add them to x-app-config): {missing}"
    files = {f"{n}_FILE" for n in SECRET_ENV_NAMES if n not in MIGRATE_ONLY}
    assert files <= env, sorted(files - env)


def test_the_scanner_sees_indirect_reads() -> None:
    names = code_env_names()
    for expected in ("MERIDIAN_OUTBOUND_ALLOW_HTTP", "MERIDIAN_DATA_KEY", "MERIDIAN_DB_POOL_SIZE",
                     "MERIDIAN_DB_ENCRYPTED_AT_REST", "CREDENTIAL_MASTER_KEY", "REDIS_URL"):
        assert expected in names, expected


def test_not_passed_list_holds_only_names_the_code_reads() -> None:
    stale = set(NOT_PASSED) - set(code_env_names())
    assert not stale, f"drop from NOT_PASSED: {sorted(stale)}"


# ---------------------------------------------------------------------------------------------------------------
# Redis password, the engine network, the digest pin


@pytest.mark.parametrize("rel", ["docker/docker-compose.customer.yml", "docker-compose.yml"])
def test_redis_requires_a_password(rel: str) -> None:
    redis = _services(rel)["redis"]
    assert "--requirepass" in " ".join(redis["command"])
    assert ":?" in redis["environment"]["REDIS_PASSWORD"], "REDIS_PASSWORD must be required"
    assert "REDISCLI_AUTH" in " ".join(redis["healthcheck"]["test"])


def test_every_redis_client_url_carries_the_password() -> None:
    dev = _env(_services("docker-compose.dev.yml")["api"])
    assert dev["REDIS_URL"] == "redis://:${REDIS_PASSWORD}@redis:6379/0"
    script = (ROOT / "scripts/ensure-secrets.sh").read_text()
    assert "REDIS_PASSWORD" in script and 'redis://:${pw}@redis:6379' in script
    for rel in ("scripts/update.sh", "scripts/meridian-deploy.sh"):
        assert "ensure-secrets.sh" in (ROOT / rel).read_text(), rel
    assert "REDIS_URL=redis://:${REDIS_PASS}@redis:6379/0" in (ROOT / "scripts/create-customer-package.sh").read_text()
    assert "REDIS_URL" not in (ROOT / "helm/meridian/templates/configmap.yaml").read_text()
    secret = (ROOT / "helm/meridian/templates/secret.yaml").read_text()
    assert 'printf "redis://:%s@%s-redis:6379/0"' in secret


def test_engine_sidecar_is_isolated_and_pinned_at_release() -> None:
    doc = _load("docker/docker-compose.customer.yml")
    svcs = doc["services"]
    assert svcs["aletheia"]["networks"] == ["meridian-engine"]
    for name, svc in svcs.items():
        nets = svc.get("networks") or []
        if "meridian-engine" in nets:
            assert name in {"aletheia", "api", "worker"}, name
    assert "meridian-engine" not in (svcs["db"]["networks"] + svcs["redis"]["networks"])
    wf = (ROOT / ".github/workflows/build-and-deploy.yml").read_text()
    pin = wf.index("Pin the engine sidecar by digest")
    assert pin < wf.index("- name: Build and push API")
    assert "imagetools inspect" in wf[pin:] and "sha256:[0-9a-f]{64}" in wf[pin:]


def test_migrations_run_only_through_the_migrate_job() -> None:
    update = (ROOT / "scripts/update.sh").read_text()
    deploy = (ROOT / "scripts/meridian-deploy.sh").read_text()
    assert "-T api bash -c \"cd /app && alembic" not in update
    assert "dc run --rm --no-deps -T migrate bash -c \"cd /app && alembic upgrade head\"" in update
    assert "exec -T api \\\n    bash -c \"cd /app && alembic" not in deploy
    assert 'run --rm -T migrate' in deploy
    entry = (ROOT / "docker/entrypoint.api.sh").read_text()
    assert '"${1:-}" == "migrate"' in entry and "DATABASE_URL_MIGRATE_FILE" in entry


# ---------------------------------------------------------------------------------------------------------------
# Helm


HELM = ROOT / "helm/meridian/templates"


@pytest.mark.parametrize("name,uid", [("deployment-api.yaml", 10001), ("deployment-worker.yaml", 10001),
                                      ("deployment-beat.yaml", 10001), ("deployment-frontend.yaml", 1001)])
def test_helm_app_pods_run_as_non_root(name: str, uid: int) -> None:
    text = (HELM / name).read_text()
    assert f'include "meridian.podSecurityContext" (dict "uid" {uid})' in text


def test_helm_every_container_has_a_security_context() -> None:
    for path in sorted(HELM.glob("*.yaml")):
        text = path.read_text()
        containers = len(re.findall(r"^\s+- name: [\w-]+\n\s+image:", text, flags=re.M))
        contexts = text.count('include "meridian.containerSecurityContext"')
        assert contexts == containers, f"{path.name}: {containers} containers, {contexts} security contexts"
        if containers:
            assert "seccompProfile" in text or "meridian.podSecurityContext" in text, path.name
        if "readOnly\" false" in text:
            assert path.name == "deployment-llm.yaml", path.name


def test_helm_security_context_helpers() -> None:
    text = (HELM / "_helpers.tpl").read_text()
    for line in ("runAsNonRoot: true", "allowPrivilegeEscalation: false", 'drop: ["ALL"]', "type: RuntimeDefault",
                 "readOnlyRootFilesystem:"):
        assert line in text, line
    secret = (HELM / "secret.yaml").read_text()
    for key in ("CREDENTIAL_MASTER_KEY", "MERIDIAN_DATA_KEY", "REDIS_PASSWORD"):
        assert re.search(rf"{key}: {{{{ required ", secret), key
    frontend = (HELM / "deployment-frontend.yaml").read_text()
    assert "secretRef" not in frontend and "configMapRef" not in frontend


# ---------------------------------------------------------------------------------------------------------------
# docker compose config


def _docker_compose_ok() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "compose", "version"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


COMBOS = [
    ["docker/docker-compose.customer.yml"],
    ["docker/docker-compose.customer.yml", "docker/docker-compose.updater.yml"],
    ["docker/docker-compose.customer.yml", "docker/docker-compose.customer.ollama.yml"],
    ["docker/docker-compose.customer.yml", "docker/docker-compose.monitoring.yml"],
    ["docker/docker-compose.customer.yml", "docker/docker-compose.secrets.yml"],
    ["docker-compose.yml"],
    ["docker-compose.yml", "docker-compose.build.yml"],
]


@pytest.mark.skipif(not _docker_compose_ok(), reason="docker compose is not available")
@pytest.mark.parametrize("files", COMBOS, ids=lambda f: "+".join(Path(x).name for x in f))
def test_docker_compose_config_accepts(files: list[str], tmp_path: Path) -> None:
    env = tmp_path / "test.env"
    env.write_text("REDIS_PASSWORD=r\nDB_PASSWORD=d\nMINIO_ACCESS_KEY=a\nMINIO_PASSWORD=p\nUPDATER_SHARED_SECRET=u\n"
                   "MERIDIAN_DATA_KEY=k\nDATABASE_URL_MIGRATE=postgresql://meridian:d@db:5432/meridian\n")
    args = ["docker", "compose", "--env-file", str(env)]
    for f in files:
        args += ["-f", str(ROOT / f)]
    done = subprocess.run(args + ["config", "--format", "json"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    services = json.loads(done.stdout)["services"]
    if "frontend" in services:
        env_out = services["frontend"].get("environment") or {}
        assert not {k for k in env_out if "KEY" in k or "DATABASE" in k or "REDIS" in k}, env_out
    if "api" in services:
        assert "DATABASE_URL_MIGRATE" not in (services["api"].get("environment") or {})
