#!/usr/bin/env python3
"""Verify the built LT3 release against disposable DEV and replica database copies."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys

ROOT = Path("/srv/tailormap-releases/tts-12.9.4-lt3")
VIEWER = "0a98800a54fe53f2704d0f8bdaa640d6e8045c91"
API = "7b9daeba11e024e1d56aacc0cd38aa1bfb46601d"
BUILD_OUTPUTS = ("api/target/tailormap-api.jar", "api/target/runtime-classpath.txt")
DATABASE = "tailormap"
DEV = ("postgis18-dev", 5432, "f")
REPLICA = ("postgis18", 5433, "t")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def capture(args):
    return subprocess.check_output(args, text=True).strip()


def db_command(server, action, *options, read_only=False):
    container, port, _ = server
    docker = ["docker", "exec", "-i"]
    if read_only:
        docker += ["-e", "PGOPTIONS=-c default_transaction_read_only=on"]
    return docker + [container, action, "-U", "postgres", "-p", str(port), *options]


def verify_server(server):
    _, port, recovery = server
    identity = capture(db_command(
        server, "psql", "-XqAt", "-F", "|", "-v", "ON_ERROR_STOP=1",
        "-d", DATABASE, "-c", "SELECT current_database(), current_setting('port'), pg_is_in_recovery()",
        read_only=True))
    require(identity == f"{DATABASE}|{port}|{recovery}", f"Onverwachte database-identiteit: {server[0]}")


def read_build(manifest):
    require(manifest.name == "prepared.txt" and manifest.parent.parent == ROOT
            and re.fullmatch(r"prepare-[A-Za-z0-9]{8}", manifest.parent.name),
            "Onverwachte bouwregistratie")
    lines = manifest.read_text().splitlines()
    require(len(lines) == 6, "Onverwachte inhoud van de bouwregistratie")
    meta = dict(line.split("=", 1) for line in lines[:4])
    require(meta.get("viewer_commit") == VIEWER and meta.get("api_commit") == API, "Onverwachte broncommits")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", meta.get("maven_image_id", "")), "Maven-image-ID ontbreekt")
    for line, relative in zip(lines[4:], BUILD_OUTPUTS, strict=True):
        expected, file = line.split()
        require(file == relative, "Onverwacht bouwbestand")
        with (manifest.parent / relative).open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == expected, f"Checksum wijkt af: {relative}")
    for directory, commit in (("viewer", VIEWER), ("api", API)):
        require(capture(["git", "-C", str(manifest.parent / directory), "rev-parse", "HEAD"]) == commit,
                f"Bronboom wijkt af: {directory}")
    return meta


def db_credentials():
    container = DEV[0]
    raw = capture(["docker", "inspect", "--format", "{{json .Config.Env}}", container])
    env = dict(item.split("=", 1) for item in json.loads(raw) if "=" in item)
    user = env.get("POSTGRES_USER", "postgres")
    password = env.get("POSTGRES_PASSWORD")
    if password is None and env.get("POSTGRES_PASSWORD_FILE"):
        password = capture(["docker", "exec", container, "cat", env["POSTGRES_PASSWORD_FILE"]])
    require(bool(password) and not re.search(r"[\r\n]", user + password), "DEV-databasewachtwoord ontbreekt of heeft een onverwacht formaat")
    return user, password


@contextmanager
def temporary_database(mode):
    database = f"tts_1294_{mode}_{secrets.token_hex(6)}"
    subprocess.run(db_command(DEV, "createdb", "-T", "template0", database), check=True)
    try:
        yield database
    finally:
        subprocess.run(db_command(DEV, "dropdb", "--if-exists", "--force", database), check=True)


def restore_copy(source, database, log):
    flags = ["--no-owner", "--no-acl"] if source == REPLICA else []
    dump = db_command(source, "pg_dump", "-Fc", "-Z1", "-d", DATABASE, read_only=True)
    restore = db_command(DEV, "pg_restore", "--exit-on-error", "-d", database, *flags)
    with log.open("wb") as stream, subprocess.Popen(dump, stdout=subprocess.PIPE, stderr=stream) as producer:
        try:
            result = subprocess.run(restore, stdin=producer.stdout, stdout=stream, stderr=stream)
            producer.stdout.close()
            require(producer.wait() == 0 and result.returncode == 0, f"Dump of restore mislukt: {log}")
        finally:
            if producer.poll() is None:
                producer.terminate()
                producer.wait()


def verify_copy(mode, source, work, meta, credentials):
    print(f"{mode.upper()}: kopie lezen uit {source[0]}:{source[1]} en Flyway daarop testen.", flush=True)
    with temporary_database(mode) as database:
        restore_copy(source, database, work / f"{mode}-restore.log")
        connection = work / "jdbc.env"
        user, password = credentials
        connection.write_text(f"TTS_PROBE_DATABASE={database}\nTTS_PROBE_USER={user}\nTTS_PROBE_PASSWORD={password}\n")
        java = Path(__file__).with_name("VerifyLt3Database.java")
        args = [
            "docker", "run", "--rm", "--network", "container:postgis18-dev", "--memory=2g", "--cpus=2",
            "--env-file", str(connection),
            "--mount", f"type=bind,src={work.parent}/api/target,dst=/artifacts,readonly",
            "--mount", f"type=bind,src={work.parent}/m2,dst=/root/.m2,readonly",
            "--mount", f"type=bind,src={java},dst=/probe/VerifyLt3Database.java,readonly",
            "--entrypoint", "/bin/sh", meta["maven_image_id"], "-eu", "-c",
            'exec java -Xmx1g -cp "/artifacts/tailormap-api.jar:$(cat /artifacts/runtime-classpath.txt)" /probe/VerifyLt3Database.java',
        ]
        log = work / f"{mode}-flyway.log"
        try:
            with log.open("wb") as output:
                result = subprocess.run(args, stdout=output, stderr=subprocess.STDOUT)
        finally:
            connection.unlink(missing_ok=True)
        proof = [line for line in log.read_text().splitlines() if line.startswith("FLYWAY_OK ")]
        require(result.returncode == 0 and len(proof) == 1, f"Flyway-proef mislukt: {log}")
        print(proof[0], flush=True)
        return proof[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    manifest = parser.parse_args().manifest.resolve()
    os.umask(0o077)
    require(os.geteuid() == 0, "Uitvoeren als root op LT3")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    meta = read_build(manifest)
    with Path("/run/lock/tailormap-lt3-refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for source in (DEV, REPLICA):
            verify_server(source)
        credentials = db_credentials()
        work = manifest.parent / f"verify-{secrets.token_hex(4)}"
        work.mkdir()
        print(f"Proeflogboeken: {work}", flush=True)
        proof = {mode: verify_copy(mode, source, work, meta, credentials)
                 for mode, source in (("dev", DEV), ("replica", REPLICA))}
        registration = work / "verified.json"
        registration.write_text(json.dumps({"state": "VERIFIED_NOT_ACTIVE", "build": str(manifest), **meta, "proof": proof}, indent=2) + "\n")
        print(f"VERIFIED_NOT_ACTIVE {registration}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        sys.exit(1)
