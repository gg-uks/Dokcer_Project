#!/usr/bin/env python3
"""Generate local Compose secrets without contacting a Swarm manager.
Run as root on the dedicated lab VM; existing values are never silently rotated.
"""

import base64
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".secrets-compose"
PASSWORDS = [
    "mariadb_root_password",
    "mariadb_repl_password",
    "mariadb_app_password",
    "mariadb_connect_password",
    "mariadb_backup_password",
    "mariadb_esreader_password",
    "mariadb_exporter_password",
    "mariadb_aimonitor_password",
    "mongo_root_password",
    "mongo_connect_password",
    "mongo_monstache_password",
    "mongo_backup_password",
    "mongo_exporter_password",
    "valkey_password",
    "es_elastic_password",
    "es_kibana_password",
    "session_secret",
    "jwt_secret",
    "grafana_admin_password",
]
API = [
    "google_client_secret",
    "gemini_api_key",
    "smtp_password",
    "itad_key",
    "twitch_client_secret",
    "steam_key",
    "slack_webhook",
    "slack_bot_token",  # 없으면 local-dummy → ai-monitor 는 토큰 모양이 아니라서 웹훅만 쓴다
    "slack_app_token",
]


def put(name, value, mode=0o444, owner=(0, 0)):
    path = ROOT / name
    if path.is_symlink():
        raise RuntimeError("Refusing symlink: " + name)
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(value)
    elif path.read_text() != value and name.endswith("_restricted"):
        raise RuntimeError("Restricted copy differs; rotate explicitly: " + name)
    os.chown(path, *owner)
    path.chmod(mode)
    return path.read_text()


def get(name):
    return (ROOT / name).read_text()


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root on the dedicated VM")
    os.umask(0o077)
    if ROOT.is_symlink():
        raise SystemExit("Refusing secret directory symlink")
    ROOT.mkdir(mode=0o700, exist_ok=True)
    ROOT.chmod(0o700)
    for name in PASSWORDS:
        put(name, secrets.token_hex(24))
    put("mongo_keyfile", base64.b64encode(secrets.token_bytes(512)).decode("ascii"), 0o400)
    put("mongo_keyfile_restricted", get("mongo_keyfile"), 0o400, (999, 999))
    put("es_elastic_password_restricted", get("es_elastic_password"), 0o400, (1000, 0))
    members = "mongodb-pr:27017,mongo-se1:27017,mongo-se2:27017"
    for name, account, pw in (
        ("mongo_uri_connect", "gamenuri_connect", "mongo_connect_password"),
        ("mongo_uri_monstache", "monstache", "mongo_monstache_password"),
        ("mongo_uri_backup", "backup", "mongo_backup_password"),
    ):
        put(name, f"mongodb://{account}:{get(pw)}@{members}/?replicaSet=rs0&authSource=admin")
    put("valkey_url", "redis://:" + get("valkey_password") + "@valkey:6379/0")
    put(
        "mariadb_exporter_cnf",
        "[client]\nuser=exporter\npassword=" + get("mariadb_exporter_password"),
    )
    for name in API:
        default = "http://127.0.0.1:9/slack-disabled" if name == "slack_webhook" else "local-dummy"
        put(name, os.environ.get(name.upper(), default))
    # Do not print the URI. The operator must copy it into protected .env.compose.
    put(
        "mongo_exporter_uri",
        f"mongodb://exporter:{get('mongo_exporter_password')}@{members}/admin?replicaSet=rs0",
        0o600,
    )
    print("Secrets prepared; no values printed. Set MONGO_EXPORTER_URI privately in .env.compose.")


if __name__ == "__main__":
    main()
