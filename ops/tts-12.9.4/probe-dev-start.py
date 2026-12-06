#!/usr/bin/env python3
"""Start the failed candidate image on an isolated DEV database copy and retain its logs."""
from contextlib import contextmanager
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time

spec = importlib.util.spec_from_file_location("verify_lt3", Path(__file__).with_name("verify-lt3.py"))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

spec = importlib.util.spec_from_file_location("activate_dev", Path(__file__).with_name("activate-dev.py"))
activation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(activation)

BACKUP = Path("/var/backups/tailormap/dev/tts-12.9.4-kcy6x6o3")
STATIC_ROOT = Path("/var/tailormap/candidates")
PORT = 18086
require = verify.require


def run(*arguments, **kwargs):
    return subprocess.run(arguments, **kwargs)


def inspect(name):
    return json.loads(verify.capture(["docker", "inspect", name]))[0]


@contextmanager
def candidate(name, command, path):
    with path.open("wb") as stream:
        run(*command, stdout=stream, stderr=subprocess.STDOUT, check=True)
    try:
        yield
    finally:
        with path.with_name("java.log").open("wb") as stream:
            run("docker", "logs", "--timestamps", name, stdout=stream, stderr=subprocess.STDOUT)
        try:
            state = inspect(name)["State"]
            path.with_name("container-state.json").write_text(json.dumps(state, indent=2) + "\n")
        finally:
            run("docker", "rm", "-f", name, stdout=subprocess.DEVNULL, check=True)


def wait_for_api(name):
    check = (
        'exec 3<>/dev/tcp/127.0.0.1/' + str(PORT) + ' || exit 1\n'
        'printf "GET /api/user HTTP/1.1\\r\\nHost: localhost\\r\\nConnection: close\\r\\n\\r\\n" >&3\n'
        'IFS= read -r -t 3 status <&3 && [[ "$status" == "HTTP/1.1 200 "* ]] || exit 1\n'
        'grep -Eq \'"isAuthenticated"[[:space:]]*:[[:space:]]*false\' <&3'
    )
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if not inspect(name)["State"]["Running"]:
            return False
        result = run("docker", "exec", name, "bash", "-c", check, timeout=7,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode == 0:
            return True
        time.sleep(2)
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repair-image", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    require(os.geteuid() == 0, "Uitvoeren als root op LT3")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(129))
    record = json.loads((BACKUP / "state.json").read_text())
    require(record.get("kind") == "tts-dev-12.9.4" and record.get("phase") == "ROLLED_BACK",
            "Onverwachte DEV-registratie")
    image = record["new_image"]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Onverwachte kandidaat-image")
    static = Path(record["candidate"]).resolve()
    require(static.parent == STATIC_ROOT and static.name.startswith("tts-dev-12.9.4-"), "Onverwachte viewer")
    require(json.loads((static / "version.json").read_text())["ttsBuild"]["commit"] == verify.VIEWER,
            "Kandidaat-viewer wijkt af")
    verify.verify_server(verify.DEV)
    env = dict(item.split("=", 1) for item in inspect("tailormap-dev")["Config"]["Env"] if "=" in item)
    selected = {key: env[key] for key in ("JAVA_OPTS", "LOGGING_FILE_NAME") if key in env}
    require(all("\n" not in value and "\r" not in value for value in selected.values()),
            "Onverwachte meerregelige runtimeoptie")
    user, password = verify.db_credentials()
    if env.get("SPRING_DATASOURCE_USERNAME") and env.get("SPRING_DATASOURCE_PASSWORD"):
        user, password = env["SPRING_DATASOURCE_USERNAME"], env["SPRING_DATASOURCE_PASSWORD"]
    require(not re.search(r"[\r\n]", user + password), "Onverwacht credentialformaat")

    token = secrets.token_hex(5)
    name = f"tts-1294-dev-probe-{token}"
    work = BACKUP / name
    work.mkdir()
    logs = work / "logs"
    logs.mkdir()
    os.chown(logs, 1002, 1001)
    if "LOGGING_FILE_NAME" in selected and selected["LOGGING_FILE_NAME"]:
        output = Path(selected["LOGGING_FILE_NAME"])
        if output.is_relative_to("/var/log/tailormap"):
            subdir = logs / output.parent.relative_to("/var/log/tailormap")
            subdir.mkdir(parents=True, exist_ok=True)
            for path in [subdir, *[p for p in subdir.parents if p.is_relative_to(logs)]]:
                os.chown(path, 1002, 1001)
    print(f"Opstartproef: {work}", flush=True)
    build_file = Path(record["build"])
    if args.repair_image:
        image = activation.build_image(build_file.parent, verify.read_build(build_file), work, token)
    with Path("/run/lock/tailormap-lt3-refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with verify.temporary_database("dev") as database:
            with (BACKUP / "tailormap-before-12.9.4.dump").open("rb") as dump, (work / "restore.log").open("wb") as log:
                run(*verify.db_command(verify.DEV, "pg_restore", "--exit-on-error", "-d", database),
                    stdin=dump, stdout=log, stderr=subprocess.STDOUT, check=True)
            credentials = work / "runtime.env"
            selected.update(SPRING_DATASOURCE_URL=f"jdbc:postgresql://127.0.0.1:5432/{database}",
                            SPRING_DATASOURCE_USERNAME=user, SPRING_DATASOURCE_PASSWORD=password)
            credentials.write_text("".join(f"{key}={value}\n" for key, value in selected.items()))
            command = [
                "docker", "run", "-d", "--name", name, "--network", "container:postgis18-dev",
                "--env-file", str(credentials),
                "--mount", f"type=bind,src={static},dst=/home/cnb/static,readonly",
                "--mount", f"type=bind,src={logs},dst=/var/log/tailormap",
                image, f"--server.port={PORT}", "--server.address=127.0.0.1",
                f"--spring.datasource.url=jdbc:postgresql://127.0.0.1:5432/{database}",
                "--spring.profiles.active=default",
                "--spring.quartz.auto-startup=false", "--spring.quartz.overwrite-existing-jobs=false",
                "--tailormap-api.security.admin.create-if-not-exists=false",
                "--tailormap-api.solr-url=http://127.0.0.1:9/solr/",
                "--tailormap-api.prometheus-api-url=http://127.0.0.1:9/api/v1",
                "--tailormap-api.extract.location=/app/tmp/exports",
            ]
            try:
                with candidate(name, command, work / "docker-run.log"):
                    ok = wait_for_api(name)
            finally:
                credentials.unlink(missing_ok=True)
    label = "PROBE_API_OK" if ok else "PROBE_API_FAILED"
    if ok and args.repair_image:
        (work / "image-proof.json").write_text(json.dumps({"state": label, "image": image,
                                                           "build": str(build_file)}, indent=2) + "\n")
    print(f"{label} {work}", flush=True)
    if not ok:
        pattern = re.compile(r"APPLICATION FAILED TO START|Application run failed|Caused by:|Permission denied|Could not find or load main class|NoClassDefFoundError|UnsupportedClassVersionError|Address already in use|Description:|Action:", re.I)
        entries = [line for line in (work / "java.log").read_text(errors="replace").splitlines() if pattern.search(line)]
        for line in entries[-18:]:
            print(re.sub(r"(?i)(password|token|secret)(\s*[=:]\s*)[^&\s]+", r"\1\2[verborgen]", line))
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        sys.exit(1)
