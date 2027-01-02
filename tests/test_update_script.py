"""scripts/update.sh end to end against a stub `docker` that records every call."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

STUB = r"""#!/usr/bin/env bash
echo "docker $*" >> "$CALLS"
case "$1" in
  create) echo cid123 ;;
  ps) [[ "$*" == *"service=minio"* && -n "${OLD_MINIO:-}" ]] && echo "$OLD_MINIO" ;;
  inspect) echo old_minio_data ;;
  cp) cp -a "$BUNDLE/." "${3%/}/" ;;
  compose)
    args="$*"
    if [[ "$args" == *"config --format json"* ]]; then
      echo '{"name":"opt","networks":{"meridian-net":{"name":"opt_meridian-net"}}}'
    fi
    if [[ "$args" == *" ps -q "* ]]; then echo app1; fi
    if [[ "$args" == *"inspect active"* ]]; then echo '{"celery@w1": []}'; fi
    if [[ "$args" == *"storage_migration"* && -n "${FAIL_COPY:-}" ]]; then exit 1; fi
    if [[ "$args" == *"pg_dump"* ]]; then echo "PGDMP-fake"; fi
    if [[ "$args" == *"curl -sf http://localhost:8000/health"* ]]; then echo '{"status":"ok","version":"9.9.9"}'; fi
    if [[ "$args" == *"revalidate"* ]]; then echo "log line"; echo "MERIDIAN_LATEST=${HQ_LATEST-2.4.1}"; fi
    if [[ "$args" == *"alembic upgrade head"* && -n "${FAIL_MIGRATE:-}" ]]; then
      [[ -n "${PART_MIGRATED:-}" ]] && touch "$CALLS.migrated"
      exit 1
    fi
    if [[ "$args" == *"alembic upgrade head"* ]]; then touch "$CALLS.migrated"; fi
    if [[ "$args" == *"pg_dump"* && -f "$CALLS.migrated" && -n "${FAIL_DUMP2:-}" ]]; then exit 1; fi
    if [[ "$args" == *"alembic downgrade"* && -n "${FAIL_DOWNGRADE:-}" ]]; then exit 1; fi
    if [[ "$args" == *"alembic downgrade"* ]]; then touch "$CALLS.downgraded"; fi
    if [[ "$args" == *"alembic_version"* && -n "${PRE_REV:-}" ]]; then
      if [[ -f "$CALLS.downgraded" ]]; then echo "$PRE_REV"
      elif [[ -f "$CALLS.migrated" ]]; then echo "${POST_REV:-$PRE_REV}"
      else echo "$PRE_REV"; fi
    fi
    if [[ "$args" == *"aletheia"* && -n "${FAIL_ENGINE:-}" ]]; then exit 1; fi
    ;;
esac
exit 0
"""


def _setup(tmp: Path, new_update_sh: bool) -> tuple[Path, dict]:
    host = tmp / "opt"
    (host / "docker").mkdir(parents=True)
    (host / "scripts").mkdir()
    shutil.copy(REPO / "docker/docker-compose.customer.yml", host / "docker/docker-compose.customer.yml")
    for s in ("update.sh", "build-rfc-overlay.sh"):
        shutil.copy(REPO / "scripts" / s, host / "scripts" / s)
    bundle = tmp / "bundle"
    (bundle / "docker/nginx").mkdir(parents=True)
    (bundle / "scripts").mkdir()
    for f in ("docker-compose.customer.yml", "docker-compose.customer.ollama.yml", "docker-compose.updater.yml",
              "Dockerfile.rfc"):
        shutil.copy(REPO / "docker" / f, bundle / "docker" / f)
    for f in ("meridian.conf", "nginx.conf"):
        shutil.copy(REPO / "docker/nginx" / f, bundle / "docker/nginx" / f)
    for s in ("update.sh", "build-rfc-overlay.sh", "preflight.sh", "backup.sh", "restore.sh"):
        shutil.copy(REPO / "scripts" / s, bundle / "scripts" / s)
    if new_update_sh:
        with open(bundle / "scripts/update.sh", "a") as f:
            f.write("\n# next release\n")
    bindir = tmp / "bin"
    bindir.mkdir()
    stub = bindir / "docker"
    stub.write_text(STUB)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "CALLS": str(tmp / "calls"),
           "BUNDLE": str(bundle)}
    env.pop("MERIDIAN_UPDATE_REEXEC", None)
    return host, env


def _run(host: Path, env: dict, ok: bool = True, args: tuple[str, ...] = ()) -> list[str]:
    r = subprocess.run(["bash", "scripts/update.sh", *args], cwd=host, env=env, capture_output=True, text=True,
                       timeout=60)
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    return Path(env["CALLS"]).read_text().splitlines()


def _index(calls: list[str], needle: str) -> int:
    return next(i for i, c in enumerate(calls) if needle in c)


def test_update_order_backup_before_migrate_and_beat_recreated(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    calls = _run(host, env)
    pulled = _index(calls, "docker pull ghcr.io/vantax-org/meridian-api:v2.4.1")
    synced = _index(calls, "docker cp cid123:/deploy/.")
    dump = _index(calls, "pg_dump")
    up = _index(calls, "up -d --no-deps --force-recreate api worker beat frontend nginx")
    migrate = _index(calls, "alembic upgrade head")
    stopped = _index(calls, "stop worker beat")
    assert _index(calls, "revalidate") < pulled < synced < dump < stopped < migrate < up
    assert "run --rm --no-deps -T migrate" in calls[migrate]  # the one-shot migrate job on the new image
    assert _index(calls, "cancel_consumer") < dump  # queues paused before the final busy check
    assert migrate < _index(calls, "run --rm --no-deps -T volume-init") < up  # volumes handed to uid 10001 first
    assert not (host / "backups/update-state").exists()
    assert "docker create ghcr.io/vantax-org/meridian-api:v2.4.1" in calls  # the deployment files of that release
    assert not any("docker pull" in c and c.endswith(":latest") for c in calls)
    assert sum("docker tag ghcr.io/vantax-org/meridian-api:latest ghcr.io/vantax-org/meridian-api:rollback" in c
               for c in calls) == 1
    backups = list((host / "backups").glob("pre-update-*.dump"))
    assert len(backups) == 1 and backups[0].read_text().startswith("PGDMP")
    assert (host / "scripts/preflight.sh").exists()  # new scripts delivered by the update


def test_changed_update_script_reexecs_once_without_second_snapshot(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=True)
    calls = _run(host, env)
    assert (host / "scripts/update.sh").read_text().endswith("# next release\n")
    assert sum("meridian-api:latest ghcr.io/vantax-org/meridian-api:rollback" in c for c in calls) == 1
    assert sum("alembic upgrade head" in c for c in calls) == 1
    assert sum("docker cp cid123" in c for c in calls) == 1  # re-exec skips the sync


def test_minio_install_copies_objects_to_garage_before_switching(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    calls = _run(host, {**env, "OLD_MINIO": "oldminio"})
    stop = _index(calls, "docker stop app1")
    alias = _index(calls, "network connect --alias meridian-minio-migrate opt_meridian-net oldminio")
    garage = _index(calls, "up -d --wait storage")
    copy = _index(calls, "-m api.services.storage_migration --source-endpoint meridian-minio-migrate:9000")
    removed = _index(calls, "docker rm -f oldminio")
    up = _index(calls, "up -d --no-deps --force-recreate api worker beat frontend nginx")
    assert _index(calls, "pg_dump") < stop < alias < garage < copy < removed < up
    assert not any("volume rm" in c for c in calls)  # old data kept for rollback
    assert (host / ".storage-migrated").exists()
    calls_before = len(calls)
    calls = _run(host, {**env, "OLD_MINIO": "oldminio"})  # marker: never again
    assert not any("storage_migration" in c for c in calls[calls_before:])


def test_failed_copy_aborts_and_restores_minio(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    calls = _run(host, {**env, "OLD_MINIO": "oldminio", "FAIL_COPY": "1"}, ok=False)
    assert _index(calls, "rm -sf storage") < _index(calls, "network connect --alias minio opt_meridian-net oldminio") \
        < _index(calls, "docker start app1")
    assert not any("--force-recreate" in c or "rm -f oldminio" in c for c in calls)
    assert not (host / ".storage-migrated").exists()


def test_root_update_sh_runs_the_real_update_from_any_directory(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    shutil.copy(REPO / "update.sh", host / "update.sh")
    r = subprocess.run(["bash", str(host / "update.sh")], cwd="/", env={**env, "OLD_MINIO": "oldminio"},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = Path(env["CALLS"]).read_text()
    assert "storage_migration" in calls and (host / ".storage-migrated").exists()


def test_ollama_overlay_reresolved_with_installed_tag_and_recreated_once(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    resolved = host / "docker/docker-compose.customer.ollama.resolved.yml"
    resolved.write_text("services:\n  ollama:\n    image: ghcr.io/vantax-org/meridian-ollama:qwen3-5-9b\n")
    calls = _run(host, env)
    text = resolved.read_text()
    assert "meridian-ollama:qwen3-5-9b" in text and "{{MODEL_TAG}}" not in text
    assert 'OLLAMA_MAX_LOADED_MODELS: "1"' in text
    assert sum("up -d --no-deps ollama" in c for c in calls) == 1
    calls_before = len(calls)
    calls = _run(host, env)  # unchanged overlay: no second recreate
    assert not any("ollama" in c for c in calls[calls_before:])


def test_install_without_ollama_overlay_leaves_ollama_alone(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    calls = _run(host, env)
    assert not any("ollama" in c for c in calls)
    assert not (host / "docker/docker-compose.customer.ollama.resolved.yml").exists()


def _env(host: Path) -> dict[str, str]:
    lines = (host / "docker/.env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def test_update_pins_hq_latest_release_and_keeps_the_previous_one(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("# install\nPOSTGRES_PASSWORD=secret\nMERIDIAN_VERSION=v2.3.0\n")
    (host / "docker/.env").chmod(0o600)
    calls = _run(host, env)
    assert _env(host) == {"POSTGRES_PASSWORD": "secret", "MERIDIAN_VERSION": "v2.4.1", "MERIDIAN_PREVIOUS_VERSION": "v2.3.0"}
    assert (host / "docker/.env").read_text().startswith("# install\n")  # other lines kept
    assert oct((host / "docker/.env").stat().st_mode & 0o777) == "0o600"
    # the running release is what rollback keeps, the pinned one is what the stack is recreated on
    assert _index(calls, "docker tag ghcr.io/vantax-org/meridian-api:v2.3.0 ghcr.io/vantax-org/meridian-api:rollback") \
        < _index(calls, "docker pull ghcr.io/vantax-org/meridian-api:v2.4.1") \
        < _index(calls, "up -d --no-deps --force-recreate api worker beat frontend nginx")


def test_version_argument_wins_over_hq(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    calls = _run(host, env, args=("--version", "2.5.0"))
    assert not any("revalidate" in c for c in calls)
    assert "docker pull ghcr.io/vantax-org/meridian-garage:v2.5.0" in calls
    assert _env(host)["MERIDIAN_VERSION"] == "v2.5.0" and _env(host)["MERIDIAN_PREVIOUS_VERSION"] == "latest"
    _run(host, env, args=("--version=v2.5.1",))
    assert _env(host)["MERIDIAN_VERSION"] == "v2.5.1" and _env(host)["MERIDIAN_PREVIOUS_VERSION"] == "v2.5.0"


def test_no_version_from_hq_or_a_bad_one_changes_nothing(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    calls = _run(host, {**env, "HQ_LATEST": ""}, ok=False)
    assert not any("docker pull" in c or "docker tag" in c or "pg_dump" in c for c in calls)
    _run(host, env, ok=False, args=("--version", "latest"))
    assert (host / "docker/.env").read_text() == "MERIDIAN_VERSION=v2.3.0\n"


def test_rollback_restores_the_previous_release(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    _run(host, env)
    before = len(Path(env["CALLS"]).read_text().splitlines())
    calls = _run(host, env, args=("--rollback",))[before:]
    assert _env(host) == {"MERIDIAN_VERSION": "v2.3.0", "MERIDIAN_PREVIOUS_VERSION": "v2.4.1"}
    assert _index(calls, "docker tag ghcr.io/vantax-org/meridian-api:rollback ghcr.io/vantax-org/meridian-api:v2.3.0") \
        < _index(calls, "up -d --no-deps --force-recreate api worker beat frontend nginx")
    assert not any("docker pull" in c for c in calls)


def test_failed_migration_auto_rolls_back_to_the_running_release(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\nMERIDIAN_PREVIOUS_VERSION=v2.2.0\n")
    calls = _run(host, {**env, "FAIL_MIGRATE": "1"}, ok=False)
    assert _env(host) == {"MERIDIAN_VERSION": "v2.3.0", "MERIDIAN_PREVIOUS_VERSION": "v2.2.0"}
    migrate = _index(calls, "alembic upgrade head")
    assert any("docker tag ghcr.io/vantax-org/meridian-api:rollback ghcr.io/vantax-org/meridian-api:v2.3.0" in c
               for c in calls[migrate:])
    assert not any("up -d --force-recreate api worker beat" in c for c in calls[:migrate])  # nothing new started
    state = dict(l.split("=", 1) for l in (host / "backups/update-state").read_text().splitlines())
    assert state["from_tag"] == "v2.3.0" and state["failed_step"].startswith("Migration failed")
    assert state["backup"].endswith(".dump") and "pg_restore" in state["restore_cmd"]


def test_failed_storage_copy_keeps_the_running_release_pinned(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    _run(host, {**env, "OLD_MINIO": "oldminio", "FAIL_COPY": "1"}, ok=False)
    assert _env(host) == {"MERIDIAN_VERSION": "v2.3.0"}


def test_rfc_overlay_builds_on_the_pinned_release_not_latest():
    # A pinned update pulls :vX.Y.Z and never moves :latest, so an overlay built
    # on :latest would put api/worker/beat back on the previous release.
    update = (REPO / "scripts" / "update.sh").read_text()
    overlay = (REPO / "scripts" / "build-rfc-overlay.sh").read_text()
    assert 'MERIDIAN_BASE_TAG="$TARGET_TAG" bash scripts/build-rfc-overlay.sh' in update
    assert 'meridian-${svc}:${MERIDIAN_BASE_TAG:-latest}' in overlay


def test_update_keeps_only_the_newest_pre_update_backups(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "backups").mkdir()
    for day in range(10, 17):
        (host / "backups" / f"pre-update-202610{day}T000000Z.dump").write_text("old")
    (host / "backups/pre-wipe-20261009T000000Z.dump").write_text("keep")
    _run(host, env, args=())
    names = sorted(p.name for p in (host / "backups").iterdir())
    pre = [n for n in names if n.startswith("pre-update-")]
    assert len(pre) == 5 and "pre-update-20261016T000000Z.dump" in pre and "pre-update-20261012T000000Z.dump" not in pre
    assert "pre-wipe-20261009T000000Z.dump" in names


def test_engine_sidecar_pulled_and_started_after_the_stack(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    calls = _run(host, env)
    assert _index(calls, "pull --ignore-pull-failures aletheia") < _index(calls, "pg_dump")
    assert _index(calls, "up -d --no-deps --force-recreate api worker beat frontend nginx") < _index(calls, "up -d aletheia")
    assert not any("--force-recreate" in c and "aletheia" in c for c in calls)


def test_missing_engine_image_or_token_never_fails_the_update(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    env["FAIL_ENGINE"] = "1"
    calls = _run(host, env)  # ok=True: the update still completes
    assert any("alembic upgrade head" in c for c in calls)


def test_error_writes_failed_status_and_keeps_a_rolled_back_state(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    status = tmp_path / "status.json"
    env = {**env, "MERIDIAN_UPDATE_STATUS_FILE": str(status), "FAIL_MIGRATE": "1"}
    _run(host, env, ok=False)  # the migration fails, the update rolls back and ends in error()
    import json
    assert json.loads(status.read_text())["state"] == "rolled_back"
    status.unlink()
    r = subprocess.run(["bash", "scripts/update.sh"], cwd=host, env={**env, "FAIL_MIGRATE": "", "HQ_LATEST": ""},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0, r.stdout  # no release to install: error() after the "pulling" write
    st = json.loads(status.read_text())
    assert st["state"] == "failed" and st["message"]


def _schema(host: Path) -> dict:
    return dict(l.split("=", 1) for l in (host / "backups/schema-state").read_text().splitlines())


def test_update_records_the_schema_before_and_after_with_the_dump(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    _run(host, {**env, "PRE_REV": "233", "POST_REV": "234"})
    st = _schema(host)
    assert (st["schema_before"], st["schema_after"], st["from_tag"], st["to_tag"]) == ("233", "234", "v2.3.0", "v2.4.1")
    assert st["dump"].startswith(str(host / "backups/pre-update-")) and st["dump"].endswith(".dump")


def _updated_to_234(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    env = {**env, "PRE_REV": "233", "POST_REV": "234"}
    _run(host, env)
    Path(env["CALLS"]).write_text("")
    (tmp_path / "calls.downgraded").unlink(missing_ok=True)
    return host, env


def _out(host, env, *args):
    return subprocess.run(["bash", "scripts/update.sh", *args], cwd=host, env=env, capture_output=True, text=True,
                          timeout=60)


def test_rollback_with_a_moved_schema_stops_and_prints_the_commands(tmp_path):
    host, env = _updated_to_234(tmp_path)
    r = _out(host, env, "--rollback")
    out = r.stdout + r.stderr
    assert r.returncode != 0
    calls = Path(env["CALLS"]).read_text()
    assert "meridian-api:rollback ghcr.io" not in calls and "alembic downgrade" not in calls  # nothing changed
    assert "233" in out and "234" in out and "alembic downgrade 233" in out and "pg_restore" in out
    assert _schema(host)["dump"] in out
    assert _env(host)["MERIDIAN_VERSION"] == "v2.4.1"


def test_rollback_with_db_downgrades_before_the_images_are_swapped(tmp_path):
    host, env = _updated_to_234(tmp_path)
    r = _out(host, env, "--rollback", "--with-db")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = Path(env["CALLS"]).read_text().splitlines()
    down = _index(calls, "alembic downgrade 233")
    assert "run --rm --no-deps -T migrate" in calls[down]  # the migrate job of the current image (ships 234)
    assert down < _index(calls, "docker tag ghcr.io/vantax-org/meridian-api:rollback") < _index(calls, "up -d --no-deps --force-recreate")
    assert _env(host)["MERIDIAN_VERSION"] == "v2.3.0"
    assert "pg_restore" in r.stdout + r.stderr


def test_rollback_images_only_swaps_and_prints_the_commands_at_the_end(tmp_path):
    host, env = _updated_to_234(tmp_path)
    r = _out(host, env, "--rollback", "--images-only")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "alembic downgrade" not in Path(env["CALLS"]).read_text()
    assert out.rindex("alembic downgrade 233") > out.index("Rollback complete") and "pg_restore" in out
    assert "Swap the images back" not in out
    assert _env(host)["MERIDIAN_VERSION"] == "v2.3.0"


def test_failed_downgrade_leaves_the_images_alone(tmp_path):
    host, env = _updated_to_234(tmp_path)
    r = _out(host, {**env, "FAIL_DOWNGRADE": "1"}, "--rollback", "--with-db")
    assert r.returncode != 0
    assert "docker tag ghcr.io/vantax-org/meridian-api:rollback" not in Path(env["CALLS"]).read_text()
    assert _env(host)["MERIDIAN_VERSION"] == "v2.4.1"


def test_auto_rollback_prints_the_schema_commands(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    r = _out(host, {**env, "FAIL_MIGRATE": "1", "PRE_REV": "233", "POST_REV": "234", "PART_MIGRATED": "1"})
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "alembic downgrade 233" in out and "pg_restore" in out
    assert "--images-only" not in out  # the images are swapped already: never say to swap again
    assert not (host / "backups/schema-state").exists()  # the failed update leaves no record behind
    (tmp_path / "b").mkdir()  # schema never moved: no downgrade block
    host2, env2 = _setup(tmp_path / "b", new_update_sh=False)
    r = _out(host2, {**env2, "FAIL_MIGRATE": "1", "PRE_REV": "233"})
    assert r.returncode != 0 and "alembic downgrade" not in r.stdout + r.stderr


def test_rollback_without_a_schema_record_warns_and_swaps(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    _run(host, env)
    (host / "backups/schema-state").unlink()
    r = _out(host, env, "--rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "No schema record" in r.stdout + r.stderr
    assert _env(host)["MERIDIAN_VERSION"] == "v2.3.0"


def test_with_db_restarts_worker_and_beat_when_the_downgrade_fails(tmp_path):
    host, env = _updated_to_234(tmp_path)
    r = _out(host, {**env, "FAIL_DOWNGRADE": "1"}, "--rollback", "--with-db")
    calls = Path(env["CALLS"]).read_text().splitlines()
    assert r.returncode != 0 and "NOT swapped" in r.stdout + r.stderr
    assert "run --rm --no-deps -T migrate" in calls[_index(calls, "alembic downgrade 233")]
    assert any(c.endswith("start worker beat") for c in calls[_index(calls, "alembic downgrade 233"):])


def test_with_db_restarts_worker_and_beat_when_the_backup_fails(tmp_path):
    host, env = _updated_to_234(tmp_path)
    r = _out(host, {**env, "FAIL_DUMP2": "1"}, "--rollback", "--with-db")
    calls = Path(env["CALLS"]).read_text().splitlines()
    assert r.returncode != 0 and "alembic downgrade" not in "\n".join(calls)
    assert any(c.endswith("start worker beat") for c in calls)
    assert _env(host)["MERIDIAN_VERSION"] == "v2.4.1"


def test_with_db_refuses_when_the_revisions_are_unknown(tmp_path):
    host, env = _setup(tmp_path, new_update_sh=False)
    (host / "docker/.env").write_text("MERIDIAN_VERSION=v2.3.0\n")
    _run(host, env)
    r = _out(host, env, "--rollback", "--with-db")
    assert r.returncode != 0 and "unknown" in r.stdout + r.stderr
    assert _env(host)["MERIDIAN_VERSION"] == "v2.4.1"
