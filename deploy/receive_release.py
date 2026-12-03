#!/usr/bin/env python3
"""Release receiver for Checklists (DragTask) on the VPS.

Installed root-owned at /usr/local/libexec/checklists-receive and run as the
`checklists-deploy` account through an SSH forced command:

    restrict,command="/usr/local/libexec/checklists-receive" ssh-ed25519 KEY

Commands (from SSH_ORIGINAL_COMMAND, or argv when run locally with sudo -u):
    publish <40-char sha>   read a .tar.gz of `git archive` on stdin, build and activate it
    rollback                re-activate the previous release
    status                  print the current and previous revisions

publish: unpack -> venv + pip install -> check -> collectstatic -> pg_dump
backup -> migrate -> swap `current` -> restart -> verify /healthz serves the
SHA. If the restart or verification fails, `current` goes back to the
previous release and the service is restarted again. Migrations are not
reverted automatically: use the pg_dump in /srv/checklists/backups.
"""
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen

ROOT = Path("/srv/checklists")
ENV_FILE = Path("/etc/checklists/checklists.env")
SERVICE = "checklists.service"
PYTHON = "/usr/bin/python3.12"
HEALTH_URL = "http://127.0.0.1:8002/healthz"
KEEP_RELEASES = 5
KEEP_BACKUPS = 10
MAX_SIZE = 512 * 1024**2
MAX_FILES = 20_000
SHA = re.compile(r"[0-9a-f]{40}")


class DeployError(Exception):
    pass


def log(message):
    print(f"[checklists-receive] {message}", file=sys.stderr, flush=True)


# ── input validation ──────────────────────────────────────────────────────────

def parse_command(raw):
    """Return (action, sha|None) or raise DeployError for anything unexpected."""
    parts = shlex.split(raw or "")
    if len(parts) == 2 and parts[0] == "publish" and SHA.fullmatch(parts[1]):
        return "publish", parts[1]
    if parts in (["rollback"], ["status"]):
        return parts[0], None
    raise DeployError("Comando de despliegue no autorizado")


def parse_env_file(text):
    """Parse a systemd-style EnvironmentFile (KEY=VALUE, # comments)."""
    env = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            env[key] = value
    return env


def unpack(stream, target):
    """Safely extract a .tar.gz stream into target (no links, no escapes)."""
    try:
        _unpack(stream, target)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise DeployError(f"Invalid artifact: {exc}") from exc


def _unpack(stream, target):
    total = 0
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for count, entry in enumerate(archive, 1):
            if count > MAX_FILES:
                raise DeployError("The artifact contains too many files")
            name = PurePosixPath(entry.name)
            if name.is_absolute() or ".." in name.parts:
                raise DeployError(f"Disallowed path in the artifact: {entry.name}")
            if name.parts in ((), (".",)):
                continue
            output = target.joinpath(*name.parts)
            if entry.isdir():
                output.mkdir(parents=True, exist_ok=True)
            elif entry.isfile():
                total += entry.size
                if total > MAX_SIZE:
                    raise DeployError("The artifact exceeds the size limit")
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(entry) as source, output.open("xb") as dest:
                    shutil.copyfileobj(source, dest)
                output.chmod(0o755 if entry.mode & 0o111 else 0o644)
            elif entry.type == tarfile.XGLTYPE or entry.type == tarfile.XHDTYPE:
                continue  # pax headers (git archive adds the commit id)
            else:
                raise DeployError(f"Disallowed file type in the artifact: {entry.name}")


# ── release pointers ──────────────────────────────────────────────────────────

def pointer(root, name):
    link = root / name
    if not link.is_symlink():
        return None
    target = Path(os.readlink(link))
    if not target.is_absolute():
        target = root / target
    releases = (root / "releases").resolve()
    target = target.resolve()
    if target.parent != releases or not SHA.fullmatch(target.name):
        return None
    return target


def activate(root, name, target):
    link = root / name
    if target is None:
        link.unlink(missing_ok=True)
        return
    temporary = root / f".{name}-{os.getpid()}"
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target)
    temporary.replace(link)  # atomic rename over the old symlink


def prune(root, keep):
    protected = {pointer(root, "current"), pointer(root, "previous")}
    releases = sorted(
        (p for p in (root / "releases").iterdir() if p.is_dir() and SHA.fullmatch(p.name)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in releases[keep:]:
        if old.resolve() not in protected:
            shutil.rmtree(old, ignore_errors=True)


# ── build / runtime steps ─────────────────────────────────────────────────────

def redact(text):
    """Hide credentials in URLs (scheme://user:password@host) before logging."""
    return re.sub(r"(\w+://[^:/@\s]*):[^@\s]*@", r"\1:***@", text)


def run(cmd, env, cwd=None):
    shown = redact(" ".join(cmd))
    log("$ " + shown)
    result = subprocess.run(cmd, env=env, cwd=cwd, stdout=sys.stderr, stderr=sys.stderr)
    if result.returncode != 0:
        raise DeployError(f"Command failed ({result.returncode}): {shown}")


def app_env():
    if not ENV_FILE.exists():
        raise DeployError(f"Missing {ENV_FILE}")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": os.environ.get("HOME", "/tmp")}
    env.update(parse_env_file(ENV_FILE.read_text()))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def build(release, env):
    venv = release / ".venv"
    run([PYTHON, "-m", "venv", str(venv)], env)
    pip = [str(venv / "bin" / "pip"), "--disable-pip-version-check", "--no-input"]
    run(pip + ["install", "--upgrade", "pip"], env)
    run(pip + ["install", "-r", str(release / "requirements.txt")], env)
    python = str(venv / "bin" / "python")
    run([python, "manage.py", "check", "--deploy", "--fail-level", "ERROR"], env, cwd=release)
    run([python, "manage.py", "collectstatic", "--noinput"], env, cwd=release)


def backup(root, env, sha):
    url = env.get("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        log("DATABASE_URL is not PostgreSQL; skipping backup")
        return
    backups = root / "backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backups / f"{stamp}-{sha[:12]}.dump"
    run(["pg_dump", "--format=custom", "--no-owner", f"--file={target}", url], env)
    target.chmod(0o600)
    dumps = sorted(backups.glob("*.dump"), reverse=True)
    for old in dumps[KEEP_BACKUPS:]:
        old.unlink(missing_ok=True)


def restart():
    run(["sudo", "-n", "/usr/bin/systemctl", "restart", SERVICE], {"PATH": "/usr/bin:/bin"})


def verify(env, sha, attempts=30):
    hosts = [h.strip() for h in env.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
    if not hosts:
        raise DeployError("ALLOWED_HOSTS is empty in the env file")
    request = Request(HEALTH_URL, headers={"Host": hosts[0], "X-Forwarded-Proto": "https"})
    last = "no response"
    for _ in range(attempts):
        try:
            with urlopen(request, timeout=5) as response:
                data = json.load(response)
            if data.get("revision") == sha and data.get("db") == "ok":
                log(f"healthz OK: {data}")
                return
            last = str(data)
        except Exception as exc:  # connection refused while gunicorn boots, 503, ...
            last = repr(exc)
        time.sleep(1)
    raise DeployError(f"healthz did not report {sha}: {last}")


# ── commands ──────────────────────────────────────────────────────────────────

def publish(root, sha, stream):
    env = app_env()
    releases = root / "releases"
    releases.mkdir(exist_ok=True)
    release = releases / sha

    if release.exists() and not (release / ".ready").exists():
        shutil.rmtree(release)
    if (release / ".ready").exists():
        log(f"{sha} already built; re-activating")
        stream.read()  # drain so the sender does not get SIGPIPE
    else:
        # Build in the final path: venv scripts embed absolute paths.
        release.mkdir()
        try:
            unpack(stream, release)
            (release / "REVISION").write_text(sha + "\n")
            build(release, env)
            (release / ".ready").write_text(datetime.now(timezone.utc).isoformat() + "\n")
        except BaseException:
            shutil.rmtree(release, ignore_errors=True)
            raise

    backup(root, env, sha)
    run([str(release / ".venv" / "bin" / "python"), "manage.py", "migrate", "--noinput"], env, cwd=release)

    previous = pointer(root, "current")
    activate(root, "current", release)
    try:
        restart()
        verify(env, sha)
    except BaseException:
        if previous is not None and previous != release:
            log(f"Verification failed; restoring {previous.name}")
            activate(root, "current", previous)
            try:
                restart()
            except DeployError as exc:
                log(f"Restart after restore failed too: {exc}")
        raise
    if previous is not None and previous != release:
        activate(root, "previous", previous)
    prune(root, KEEP_RELEASES)
    log(f"Published {sha}")


def rollback(root):
    env = app_env()
    current, previous = pointer(root, "current"), pointer(root, "previous")
    if previous is None:
        raise DeployError("There is no previous release to roll back to")
    activate(root, "current", previous)
    activate(root, "previous", current)
    restart()
    verify(env, previous.name)
    log(f"Rolled back to {previous.name}")


def status(root):
    for name in ("current", "previous"):
        target = pointer(root, name)
        print(f"{name}: {target.name if target else '-'}")


def main():
    os.umask(0o022)
    raw = os.environ.get("SSH_ORIGINAL_COMMAND")
    if raw is None:
        raw = " ".join(shlex.quote(a) for a in sys.argv[1:])
    try:
        action, sha = parse_command(raw)
    except DeployError as exc:
        log(str(exc))
        return 2
    ROOT.mkdir(exist_ok=True)
    with open(ROOT / ".deploy.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if action == "publish":
                publish(ROOT, sha, sys.stdin.buffer)
            elif action == "rollback":
                rollback(ROOT)
            else:
                status(ROOT)
        except DeployError as exc:
            log(f"FAILED: {exc}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
