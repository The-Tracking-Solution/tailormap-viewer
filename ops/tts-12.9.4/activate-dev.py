#!/usr/bin/env python3
"""Activate the verified Tailormap 12.9.4 build on LT3 DEV."""
import argparse
import copy
import fcntl
import gzip
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

spec = importlib.util.spec_from_file_location("verify_lt3", Path(__file__).with_name("verify-lt3.py"))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

BACKUPS = Path("/var/backups/tailormap/dev")
STATIC = Path("/var/tailormap/dev/static")
CANDIDATES = Path("/var/tailormap/candidates")
PROJECT = Path("/srv/tailormap-dev")
CONTAINER = "tailormap-dev"
OLD_IMAGE = "sha256:f3be426220f455468af15df91fe607ce0ee91485ba6f16529b62e48b100888e4"
OLD_VIEWER = "ca468d9dcd93728efc3346b3191c319175cfb021"
ANNOTATION_CLASS = 'jakarta/annotation/PostConstruct.class'
BRANDING = ("apple-touch-icon.png", "favicon.ico", "favicon.svg", "icons/logo.svg",
            "manifest.webmanifest", "tts-branding-overrides.css")
require = verify.require
capture = verify.capture


def compose(files):
    command = ["docker", "compose", "--project-directory", str(PROJECT), "-p", CONTAINER]
    for path in files:
        command += ["-f", str(path)]
    return command


def render(files):
    return json.loads(capture(compose(files) + ["config", "--format", "json"]))


def inspect(container):
    return json.loads(capture(["docker", "inspect", container]))[0]


def save_state(path, state):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2) + "\n")
    temp.replace(path)


def write_static(path, content):
    path.write_bytes(content)
    path.with_name(path.name + ".gz").write_bytes(gzip.compress(content, mtime=0))


def prepare_viewer(build, old, destination):
    source = build / "viewer/dist/app/browser"
    shutil.copytree(source, destination)
    for lang in ("nl", "en", "de"):
        current, previous = destination / lang, old / lang
        index = current / "index.html"
        html = index.read_text()
        title = re.search(r"<title>.*?</title>", (previous / "index.html").read_text(), re.S)
        require(title and "</head>" in html and "<title>" in html, f"Onverwachte brandingstructuur ({lang})")
        for item in BRANDING:
            path = previous / item
            if item == "manifest.webmanifest" and not path.is_file():
                continue
            target = current / item
            target.parent.mkdir(parents=True, exist_ok=True)
            write_static(target, path.read_bytes())
        css = (current / "tts-branding-overrides.css").read_text()
        for asset in re.findall(r"url\([\s'\"]*([^)'\"\s]+)", css):
            if not re.match(r"^(?:[a-z]+:|/|#)", asset, re.I):
                require((current / asset.split("?", 1)[0].split("#", 1)[0]).is_file(),
                        f"Brandingbestand ontbreekt in nieuwe viewer ({lang}): {asset}")
        html = re.sub(r"<title>.*?</title>", lambda _: title.group(), html, count=1, flags=re.S)
        html = html.replace("</head>", '<link rel="stylesheet" href="tts-branding-overrides.css"></head>', 1)
        write_static(index, html.encode())
    tree = capture(["git", "-C", str(build / "viewer"), "rev-parse", "HEAD^{tree}"])
    version = {"version": "12.9.4", "ttsBuild": {"commit": verify.VIEWER, "sourceTree": tree, "apiCommit": verify.API,
                                               "previousViewerCommit": OLD_VIEWER}}
    write_static(destination / "version.json", (json.dumps(version, indent=2) + "\n").encode())
    for item in [destination, *destination.rglob("*")]:
        require(not item.is_symlink(), "Onverwachte symlink in viewerbuild")
        item.chmod(0o755 if item.is_dir() else 0o644)


def runtime_dependencies(build):
    repo = (build / "m2/repository").resolve()
    entries = (build / "api/target/runtime-classpath.txt").read_text().strip().split(":")
    resolved = []
    annotation_jars = []
    for item in entries:
        path = Path(item)
        require(path.is_relative_to("/root/.m2/repository") and path.suffix == ".jar", "Onverwacht Maven-classpath")
        source = (repo / path.relative_to("/root/.m2/repository")).resolve()
        require(source.is_relative_to(repo) and source.is_file(), f"Maven-dependency ontbreekt: {path.name}")
        resolved.append(source)
        if path.name.startswith("jakarta.annotation-api-"):
            annotation_jars.append(source)
    if not annotation_jars:
        # The API POM declares this dependency as provided, but the standalone Tomcat runtime needs it.
        annotation_repo = repo / "jakarta/annotation/jakarta.annotation-api"
        annotation_jars = sorted(path for path in annotation_repo.glob("*/*.jar")
                                 if path.name == f"jakarta.annotation-api-{path.parent.name}.jar")
        require(len(annotation_jars) == 1, "Verwacht één Jakarta Annotation API JAR in de eigen Maven-buildcache")
        resolved.extend(annotation_jars)
    require(len(annotation_jars) == 1, "Dubbele Jakarta Annotation API JARs in de runtime")
    with ZipFile(annotation_jars[0]) as jar:
        require(ANNOTATION_CLASS in jar.namelist(), "Jakarta Annotation API bevat geen PostConstruct")
    return resolved


def build_image(build, meta, backup, token):
    context = backup / "image"
    deps = context / "lib"
    deps.mkdir(parents=True)
    target = build / "api/target"
    shutil.copy2(target / "tailormap-api.jar", context / "api.jar")
    classpath = ["/app/api.jar"]
    for index, source in enumerate(runtime_dependencies(build)):
        name = f"{index:04d}-{source.name}"
        shutil.copy2(source, deps / name)
        classpath.append("/app/lib/" + name)
    base = f"local/tts-lt3-runtime-base:1294-{token}"
    tag = f"local/tailormap-api:tts-lt3-12.9.4-{token}"
    subprocess.run(["docker", "tag", meta["maven_image_id"], base], check=True)
    (context / "start.sh").write_text(
        '#!/bin/sh\nset -efu\nexec java ${JAVA_OPTS:--Xmx2g} -Djava.io.tmpdir=/app/tmp -Duser.home=/home/tts -cp '
        + shlex.quote(":".join(classpath)) + ' org.tailormap.api.TailormapApiApplication "$@"\n')
    (context / "Dockerfile").write_text(f"""FROM {base}
USER root
WORKDIR /home/tts
COPY --chown=1002:1001 api.jar /app/api.jar
COPY --chown=1002:1001 lib /app/lib
COPY --chown=1002:1001 start.sh /app/start.sh
RUN mkdir -p /app/tmp /home/tts /home/cnb/static /var/log/tailormap /var/tailormap/uploads && chown 1002:1001 /app/tmp /home/tts
ENV HOME=/home/tts
USER 1002:1001
ENTRYPOINT ["/bin/sh","/app/start.sh"]
CMD []
""")
    # Files written with umask 077 need read permission after COPY --chown.
    for item in (context / "start.sh", context / "api.jar", *deps.iterdir()):
        item.chmod(0o644)
    deps.chmod(0o755)
    with (backup / "image-build.log").open("wb") as stream:
        subprocess.run(["docker", "build", "--pull=false", "--network=none", "-t", tag, str(context)],
                       stdout=stream, stderr=subprocess.STDOUT, check=True)
    return capture(["docker", "image", "inspect", "--format", "{{.Id}}", tag])


def history():
    command = verify.db_command(verify.DEV, "psql", "-XqAt", "-F", "|", "-v", "ON_ERROR_STOP=1",
                                "-d", "tailormap", read_only=True)
    info = capture(command + ["-c", """
SELECT current_database(), current_setting('port'), pg_is_in_recovery(),
       (SELECT max(version::integer) FROM public.flyway_schema_history WHERE version ~ '^[0-9]+$' AND success),
       (SELECT count(*) FROM tts_start.flyway_schema_history WHERE version='1' AND checksum=1761125400 AND success),
       (SELECT md5(jsonb_agg(to_jsonb(h) ORDER BY installed_rank)::text) FROM public.flyway_schema_history h),
       (SELECT md5(jsonb_agg(to_jsonb(h) ORDER BY installed_rank)::text) FROM tts_start.flyway_schema_history h);
"""])
    require(info.startswith("tailormap|5432|f|40|1|"), "DEV-database of Flyway-versie wijkt af")
    return info


def change_static(target):
    require(STATIC.is_symlink(), "DEV-static is geen symlink")
    with tempfile.TemporaryDirectory(prefix=".switch-1294-", dir=STATIC.parent) as temp:
        link = Path(temp) / "static"
        link.symlink_to(target, target_is_directory=True)
        link.replace(STATIC)


def restart(files, log):
    command = compose(files) + ["up", "-d", "--no-deps", "--no-build", "--pull", "never",
                                "--force-recreate", "tailormap"]
    with log.open("ab") as stream:
        subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=True)


def ready(image, viewer):
    deadline = time.monotonic() + 180
    last = "DEV is nog niet gestart"
    while time.monotonic() < deadline:
        try:
            container = inspect(CONTAINER)
            require(container["Image"] == image and container["State"]["Running"], "Onverwachte DEV-runtime")
            with urlopen("http://127.0.0.1:8085/version.json", timeout=3) as response:
                require(json.load(response).get("ttsBuild", {}).get("commit") == viewer, "DEV-viewer wijkt af")
            with urlopen("http://127.0.0.1:8085/api/user", timeout=3) as response:
                require(json.load(response).get("isAuthenticated") is False, "API-respons wijkt af")
            return
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            last = str(error)
            time.sleep(2)
    raise RuntimeError(last)


def rollback(state_file):
    state = json.loads(state_file.read_text())
    require(state_file.parent.parent == BACKUPS and state.get("kind") == "tts-dev-12.9.4", "Onbekende rollbackregistratie")
    backup = state_file.parent
    expected = json.loads((backup / "original-compose.json").read_text())
    require(render(state["old_files"]) == expected, "Oude Compose-configuratie is gewijzigd")
    require(STATIC.is_symlink() and str(STATIC.resolve()) in (state["old_static"], state["candidate"]), "DEV-static is gewijzigd")
    if subprocess.run(["docker", "container", "inspect", CONTAINER], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode == 0:
        require(inspect(CONTAINER)["Image"] in (state["new_image"], OLD_IMAGE), "DEV gebruikt inmiddels een andere image")
    change_static(state["old_static"])
    restart(state["old_files"], backup / "rollback.log")
    ready(OLD_IMAGE, OLD_VIEWER)
    state["phase"] = "ROLLED_BACK"
    save_state(state_file, state)
    print("DEV_ROLLED_BACK", state_file, flush=True)


def activate(registration, image_proof=None):
    proof = json.loads(registration.read_text())
    build_file = Path(proof["build"])
    require(registration.parent.parent == build_file.parent and registration.name == "verified.json"
            and proof.get("state") == "VERIFIED_NOT_ACTIVE"
            and proof.get("proof", {}).get("dev", "").startswith("FLYWAY_OK DEV V40 -> V40")
            and proof.get("proof", {}).get("replica", "").startswith("FLYWAY_OK REPLICA V"),
            "DEV- en replicaproef ontbreken")
    meta = verify.read_build(build_file)
    container = inspect(CONTAINER)
    require(container["State"]["Running"] and container["Image"] == OLD_IMAGE
            and container["Config"].get("User") == "1002:1001", "Actieve DEV-API wijkt af")
    labels = container["Config"]["Labels"]
    require(labels.get("com.docker.compose.project") == CONTAINER and labels.get("com.docker.compose.service") == "tailormap"
            and container["HostConfig"]["NetworkMode"] == "host", "Onverwacht DEV-doel")
    old_files = labels["com.docker.compose.project.config_files"].split(",")
    require(old_files[0] == str(PROJECT / "docker-compose.yml"), "Onverwacht DEV Compose-bestand")
    require(STATIC.is_symlink(), "DEV-static is geen symlink")
    old = STATIC.resolve()
    require(old.parent == CANDIDATES and json.loads((old / "version.json").read_text()).get("ttsBuild", {}).get("commit") == OLD_VIEWER,
            "Actieve DEV-viewer wijkt af")
    config = render(old_files)
    service = config["services"]["tailormap"]
    env = service["environment"]
    live_env = dict(item.split("=", 1) for item in container["Config"]["Env"] if "=" in item)
    for name, value in env.items():
        expected = None if value is None else str(value)
        require(name not in live_env if expected is None else live_env.get(name) in (expected, expected.replace("$$", "$")),
                f"Compose wijkt af van actieve DEV voor {name}")
    command = service.get("command") or []
    require(isinstance(command, list) and all(arg.startswith("--") for arg in command), "Onverwacht DEV-startcommando")
    require(service.get("container_name") == CONTAINER and service.get("network_mode") == "host"
            and not service.get("entrypoint") and str(env.get("SERVER_PORT")) == "8085"
            and "populate-testdata" not in str(env.get("SPRING_PROFILES_ACTIVE", "")) + str(env.get("JAVA_OPTS", ""))
            and re.fullmatch(r"jdbc:postgresql:(?://(?:localhost|127\.0\.0\.1)(?::5432)?/)?tailormap(?:\?.*)?",
                             env.get("SPRING_DATASOURCE_URL", "")), "Onverwachte DEV-runtimeconfiguratie")
    require(capture(["docker", "image", "inspect", "--format", "{{.Id}}", service["image"]]) == OLD_IMAGE,
            "Compose-image wijkt af van actieve DEV")
    require((str(STATIC), "/home/cnb/static", False) in {(v["Source"], v["Destination"], v["RW"]) for v in container["Mounts"]},
            "Actieve DEV static-mount wijkt af")
    initial_history = history()

    backup = Path(tempfile.mkdtemp(prefix="tts-12.9.4-", dir=BACKUPS))
    token = backup.name.removeprefix("tts-12.9.4-").lower()
    candidate = CANDIDATES / f"tts-dev-12.9.4-{token}"
    print(f"DEV draait nog. Artefacten verpakken en herstelbasis maken in {backup}", flush=True)
    prepare_viewer(build_file.parent, old, candidate)
    if image_proof:
        require(image_proof.name == "image-proof.json" and image_proof.is_relative_to(BACKUPS)
                and image_proof.parent.name.startswith("tts-1294-dev-probe-"), "Onbekend imageproefrapport")
        tested = json.loads(image_proof.read_text())
        require(tested.get("state") == "PROBE_API_OK" and tested.get("build") == str(build_file),
                "Image hoort niet bij de geverifieerde build")
        image = tested["image"]
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", image)
                and capture(["docker", "image", "inspect", "--format", "{{.Id}}", image]) == image,
                "Geteste image ontbreekt")
    else:
        image = build_image(build_file.parent, meta, backup, token)
    (backup / "original-compose.json").write_text(json.dumps(config, indent=2) + "\n")
    pin = backup / "pinned-image.json"
    pin.write_text(json.dumps({"services": {"tailormap": {"image": image}}}) + "\n")
    new_files = old_files + [str(pin)]
    expected = copy.deepcopy(config)
    expected["services"]["tailormap"]["image"] = image
    require(render(new_files) == expected, "Compose-omschakeling zou meer dan de API-image wijzigen")
    with (backup / "tailormap-before-12.9.4.dump").open("wb") as stream:
        subprocess.run(verify.db_command(verify.DEV, "pg_dump", "-Fc", "-d", "tailormap", read_only=True),
                       stdout=stream, check=True)
    with (backup / "tailormap-before-12.9.4.dump").open("rb") as stream:
        subprocess.run(["docker", "exec", "-i", verify.DEV[0], "pg_restore", "-l"],
                       stdin=stream, stdout=subprocess.DEVNULL, check=True)
    require(history() == initial_history and inspect(CONTAINER)["Id"] == container["Id"]
            and STATIC.resolve() == old and render(old_files) == config, "DEV wijzigde tijdens voorbereiding")
    subprocess.run(["docker", "tag", OLD_IMAGE, f"local/tts-dev-rollback:before-1294-{token}"], check=True)

    for name in ("activate-dev.py", "verify-lt3.py"):
        shutil.copy2(Path(__file__).with_name(name), backup / name)
    state_file = backup / "state.json"
    state = {"kind": "tts-dev-12.9.4", "phase": "PREPARED", "old_files": old_files, "new_files": new_files,
             "old_static": str(old), "candidate": str(candidate), "new_image": image, "build": str(build_file),
             "flyway_before": initial_history}
    save_state(state_file, state)
    rollback_script = backup / "rollback.sh"
    rollback_script.write_text("#!/bin/sh\nexec python3 " + shlex.quote(str(backup / "activate-dev.py"))
                               + " --rollback " + shlex.quote(str(state_file)) + "\n")
    rollback_script.chmod(0o700)

    print(f"Alleen Tailormap DEV op 8085 wordt nu kort onderbroken. Rollback: bash {rollback_script}", flush=True)
    try:
        change_static(candidate)
        restart(new_files, backup / "activate.log")
        ready(image, verify.VIEWER)
        require(history() == initial_history, "Flyway-historie wijzigde tijdens DEV-start")
        state["phase"] = "ACTIVE"
        save_state(state_file, state)
        print(f"DEV_12_9_4_ACTIVE {state_file}", flush=True)
    except BaseException:
        with (backup / "java-before-rollback.log").open("wb") as stream:
            try:
                if inspect(CONTAINER)["Image"] == image:
                    subprocess.run(["docker", "logs", "--timestamps", CONTAINER],
                                   stdout=stream, stderr=subprocess.STDOUT, timeout=8)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        print(f"Activering mislukt. Herstel van de vorige DEV-runtime: {backup}", file=sys.stderr, flush=True)
        rollback(state_file)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--activate", type=Path)
    action.add_argument("--rollback", type=Path)
    parser.add_argument("--image-proof", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    require(os.geteuid() == 0 and PROJECT.is_dir() and Path("/srv/tailormap-staging").is_dir(), "Uitvoeren als root op LT3")
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda signum, _: sys.exit(128 + signum))
    with (BACKUPS / "follow-selected-feature.lock").open("a") as release_lock, Path("/run/lock/tailormap-lt3-refresh.lock").open("a") as refresh_lock:
        for lock in (release_lock, refresh_lock):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.activate:
            activate(args.activate.resolve(), args.image_proof.resolve() if args.image_proof else None)
        else:
            rollback(args.rollback.resolve())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        sys.exit(1)
