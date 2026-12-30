"""The assistant (/ask) on this computer: the real page, the real console sign-in and the real models.

    .venv/bin/python -m scripts.ask_local            then open http://127.0.0.1:8030/ask

It reads a copy of the published texts, made with ``scripts.ask_copy fetch`` and loaded here the first time
(a minute or two), as the service reads its own catalogue. It searches with the
database's own index: the live service's search engine (Vespa) needs more memory than a laptop can spare,
and orders results a little differently. With no copy, or with ``--live``, it reads the live
site over its public addresses, which is slower. Accounts and texts are in a PostgreSQL of its own under
private-staging/ask-local, so it touches neither the live database nor another local one. Sign-in is
the console's development page, which answers this computer only: any address works and no mail is sent. The
OpenAI key is read from the macOS keychain (service "openai-trial", account "trial") or from OPENAI_API_KEY,
is given to the server alone and is never printed. ``--dollars`` stops the day's questions at that cost."""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = ROOT / "private-staging" / "ask-local"


def run(*command, **options) -> None:
    subprocess.run([str(c) for c in command], check=True, **{"cwd": ROOT, **options})


def key() -> str:
    found = os.getenv("OPENAI_API_KEY")
    if not found:
        asked = ["security", "find-generic-password", "-s", "openai-trial", "-a", "trial", "-w"]
        found = subprocess.run(asked, capture_output=True, text=True).stdout.strip()
    if not found.startswith("sk-"):
        raise SystemExit("No OpenAI key was found. Save one in the keychain or set OPENAI_API_KEY.")
    return found


def tools() -> Path:
    for place in ("/opt/homebrew/opt/postgresql@17/bin", "/usr/local/opt/postgresql@17/bin"):
        if (Path(place) / "initdb").exists():
            return Path(place)
    found = shutil.which("initdb")
    if not found:
        raise SystemExit("PostgreSQL 17 is needed: brew install postgresql@17 pgvector")
    return Path(found).parent


PLANS = """
import json
from accounts.store import TIERS, Accounts
from api.store import engine_for
from rights.database import PolicyNamespace
Accounts(engine_for(), PolicyNamespace("public")).set_tiers(json.loads(TIERS.read_text()))
"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--port", type=int, default=8030)
    parser.add_argument("--dollars", type=float, default=2.0)
    parser.add_argument("--no-build", action="store_true", help="serve the pages as last built")
    parser.add_argument("--live", action="store_true", help="read the live site, not the copy")
    a = parser.parse_args()
    # A second run would stop the first one's database, which they share.
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", a.port)) == 0:
            raise SystemExit(
                f"Port {a.port} is in use. If Ask is already running, open http://127.0.0.1:{a.port}/ask"
            )
    secret, binaries, data, db_port = key(), tools(), HOME / "postgres", a.port + 1
    HOME.mkdir(parents=True, exist_ok=True)
    fresh = not (data / "PG_VERSION").exists()
    if fresh:
        run(
            binaries / "initdb",
            "-D",
            data,
            "-U",
            "ask",
            "--auth=trust",
            "-E",
            "UTF8",
            "--locale=C",
            stdout=subprocess.DEVNULL,
        )
    os.environ["LC_ALL"] = "en_US.UTF-8"  # without it PostgreSQL may refuse to start on a Mac
    # A run that was killed leaves its own database up: that one, and no other, is stopped first.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    stop = [binaries / "pg_ctl", "-D", data, "-m", "fast", "-w", "stop"]
    if (data / "postmaster.pid").exists():
        subprocess.run(stop, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    options = (
        f"-p {db_port} -c listen_addresses=127.0.0.1 -c unix_socket_directories='' -c max_connections=60"
    )
    run(
        binaries / "pg_ctl",
        "-D",
        data,
        "-w",
        "-l",
        HOME / "postgres.log",
        "-o",
        options,
        "start",
        stdout=subprocess.DEVNULL,
    )
    try:
        url = f"postgresql+psycopg://ask@127.0.0.1:{db_port}/ask"
        # Nothing of the developer's own settings reaches this server: no mail, billing, sign-in or cloud.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ} | {
            "DATABASE_URL": url, "ALVARY_ACCOUNTS": "1", "ALVARY_CONSOLE_DEV_LOGIN": "1", "ALVARY_CONSOLE_CLIENT_ID": "",
            "RESEND_API_KEY": "", "ALVARY_KEY_PEPPER": base64.b64encode(secrets.token_bytes(32)).decode(),
            "ALVARY_FRONTEND": str(HOME / "web"),
        }  # fmt: skip
        if fresh:
            connect = [
                binaries / "psql",
                "-h",
                "127.0.0.1",
                "-p",
                db_port,
                "-U",
                "ask",
                "-v",
                "ON_ERROR_STOP=1",
                "-q",
            ]
            run(*connect, "-d", "postgres", "-c", "CREATE ROLE open_alvary", "-c", "CREATE DATABASE ask")
            run(*connect, "-d", "ask", "-c", "CREATE EXTENSION IF NOT EXISTS vector")
        run(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "head",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if fresh:
            run(sys.executable, "-m", "scripts.seed", env=env, stdout=subprocess.DEVNULL)
        else:  # the plans as accounts/tiers.json has them now, the monthly AI allowance among them
            run(sys.executable, "-c", PLANS, env=env)
        copied, loaded = HOME / "copy" / "records.json", HOME / "loaded"
        if copied.exists() and not a.live and (fresh or not loaded.exists()):
            loaded.unlink(missing_ok=True)
            run(sys.executable, "-m", "scripts.ask_copy", "load", env=env)
            loaded.touch()
        if a.live or not loaded.exists():
            env["ALVARY_ASK_LIBRARY"] = "https://open.alvary.ai"
        if not a.no_build or not (HOME / "web" / "index.html").exists():
            built = ["--outDir", HOME / "web", "--emptyOutDir", "--logLevel", "warn"]
            run("npx", "vite", "build", *built, cwd=ROOT / "web")
        env |= {"ALVARY_ASK": "1", "ALVARY_ASK_DAILY_DOLLARS": str(a.dollars), "OPENAI_API_KEY": secret}
        print("Reading", env.get("ALVARY_ASK_LIBRARY", "the copy on this computer"))
        print(f"\nAsk is at http://127.0.0.1:{a.port}/ask   (Control-C stops it)\n", flush=True)
        server = [
            sys.executable,
            "-m",
            "uvicorn",
            "api.service:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(a.port),
        ]
        subprocess.run([*server, "--no-access-log"], cwd=ROOT, env=env)
    except KeyboardInterrupt:
        pass
    finally:
        subprocess.run(stop, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
