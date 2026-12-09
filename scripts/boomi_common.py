"""
boomi_common.py — shared credential loading, AtomSphere auth headers, and activity logging.

API-compatible with the sibling aina-services-interop-boomi-companion workspace so both
repos can point at the same Boomi account and share operational conventions.

Never prints or logs BOOMI_API_TOKEN. Never returns it in any structure that gets written
to migration-output/ or .activity-log/.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import base64
import datetime
import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

REQUIRED_VARS = [
    "BOOMI_API_URL",
    "BOOMI_USERNAME",
    "BOOMI_API_TOKEN",
    "BOOMI_ACCOUNT_ID",
]

REPO_ROOT = Path(__file__).resolve().parent.parent
ACTIVITY_LOG_DIR = REPO_ROOT / ".activity-log"
MIGRATION_OUTPUT_DIR = REPO_ROOT / "migration-output"
# Analysis / plan state BEFORE /migrate Step 0 (migration-output/ holds only .gitkeep until then).
STAGING_DIR = REPO_ROOT / ".migration-staging"
INVENTORY_DIR = STAGING_DIR / "_inventory"

# One top-level source folder per supported platform, selected by /source-connect.
SOURCE_DIRS = {
    "iib": REPO_ROOT / "iib-source",
    "webmethods": REPO_ROOT / "webmethods-source",
    "celigo": REPO_ROOT / "celigo-source",
    "tibco": REPO_ROOT / "tibco-source",
    "tdd": REPO_ROOT / "tdd-source",
    "microservice": REPO_ROOT / "microservice-source",
}


def resolve_source_subfolder(source_type: str, subfolder: str) -> Path:
    """Resolve a subfolder name/path under the given source platform's top-level folder
    (as selected by /source-connect). Raises ConfigError if the source_type is unknown or
    the subfolder doesn't exist — never silently searches elsewhere or falls back to a
    different platform's folder."""
    if source_type not in SOURCE_DIRS:
        raise ConfigError(f"Unknown source_type '{source_type}' — expected one of {list(SOURCE_DIRS)}.")
    source_dir = SOURCE_DIRS[source_type]
    candidate = (source_dir / subfolder).resolve()
    if source_dir.resolve() not in candidate.parents and candidate != source_dir.resolve():
        raise ConfigError(f"'{subfolder}' resolves outside {source_dir.name}/ — refusing to use it.")
    if not candidate.exists():
        raise ConfigError(
            f"{source_dir.name}/{subfolder} does not exist. Add the source artifacts there "
            f"first (see {source_dir.name}/README.md), then re-run /source-connect."
        )
    return candidate


class ConfigError(RuntimeError):
    pass


def load_config() -> dict[str, str]:
    """Load and validate required Boomi env vars. Raises ConfigError if any are missing."""
    config = {}
    missing = []
    for var in REQUIRED_VARS:
        value = os.environ.get(var)
        if not value:
            missing.append(var)
        else:
            config[var] = value
    if missing:
        raise ConfigError(
            f"Missing required env vars: {', '.join(missing)}. "
            f"Copy .env.template to .env and fill them in."
        )
    # Optional but commonly used
    for optional in [
        "BOOMI_TARGET_FOLDER",
        "BOOMI_ENVIRONMENT_ID_STG",
        "BOOMI_ENVIRONMENT_ID_PROD",
        "BOOMI_TEST_ATOM_ID",
        "CONFLUENCE_BASE_URL",
        "CONFLUENCE_SPACE_KEY",
    ]:
        value = os.environ.get(optional)
        if value:
            config[optional] = value
    return config


def api_token_user(username: str) -> str:
    """With a Boomi API token, the Basic-auth user is BOOMI_TOKEN.<username> (as in the official
    Boomi Companion scripts, references/apim/api-gateway/api_convention.md). .env holds the
    plain username; a value that already has the prefix is kept as is."""
    username = username.strip()
    return username if username.startswith("BOOMI_TOKEN.") else f"BOOMI_TOKEN.{username}"


def auth_headers(config: dict[str, str] | None = None) -> dict[str, str]:
    """Build Basic Auth headers for the AtomSphere API. Token is base64-encoded here only,
    at call time — never stored encoded, never logged."""
    config = config or load_config()
    username = api_token_user(config["BOOMI_USERNAME"])
    token = config["BOOMI_API_TOKEN"]
    account_id = config["BOOMI_ACCOUNT_ID"]
    raw = f"{username}:{token}".encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    return {
        "Authorization": f"Basic {encoded}",
        "Content-Type": "application/xml",
        "Accept": "application/xml",
        "X-Boomi-Account": account_id,
    }


def api_base_url(config: dict[str, str] | None = None) -> str:
    config = config or load_config()
    return config["BOOMI_API_URL"].rstrip("/")


def redact(value: str) -> str:
    """Never used to *store* a secret — only for the rare case a secret must appear in a
    human-facing message, so it renders as e.g. 'ab****yz'."""
    if len(value) <= 6:
        return "*" * len(value)
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def log_activity(action: str, detail: dict[str, Any]) -> None:
    """Append a JSON-lines entry to .activity-log/. `detail` must never contain a raw
    credential value."""
    ACTIVITY_LOG_DIR.mkdir(exist_ok=True)
    entry = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "action": action,
        "detail": detail,
    }
    log_file = ACTIVITY_LOG_DIR / f"{datetime.date.today().isoformat()}.jsonl"
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    # Per-interface copy once the interface's output folder exists (logs/activity.jsonl).
    flow = detail.get("flow_name") if isinstance(detail, dict) else None
    if flow and output_exists(flow):
        with open(flow_output_dir(flow) / "logs" / "activity.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name).strip("_")


def output_exists(flow_name: str) -> bool:
    return (MIGRATION_OUTPUT_DIR / safe_name(flow_name)).is_dir()


def flow_output_dir(flow_name: str, ensure: bool = False) -> Path:
    """migration-output/<folder>/ for one interface (e.g. OrderMgmt_CustomerOrder) or the
    project's shared folder (e.g. OrderMgmt_Shared).

    It is created ONLY by /migrate Step 0 (output_layout.py step0 -> create_output_structure).
    `ensure=True` therefore refuses to create it implicitly; it raises instead, so nothing
    appears under migration-output/ before a migration actually runs."""
    d = MIGRATION_OUTPUT_DIR / safe_name(flow_name)
    if ensure and not d.is_dir():
        raise ConfigError(
            f"migration-output/{safe_name(flow_name)}/ does not exist yet — it is created by /migrate Step 0 "
            f"(python scripts/output_layout.py step0 ...). Analysis/plan files live in "
            f".migration-staging/<plan-key>/MigrationPlan/ until then.")
    return d


def create_output_structure(folder_name: str) -> Path:
    """/migrate Step 0: create migration-output/<folder>/ with every standard subfolder."""
    d = MIGRATION_OUTPUT_DIR / safe_name(folder_name)
    for sub in OUTPUT_SUBFOLDERS:
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def plan_dir(flow_name: str) -> Path:
    """MigrationPlan folder: inside migration-output/<folder>/ once Step 0 created it,
    otherwise the staging area .migration-staging/<key>/MigrationPlan/."""
    if output_exists(flow_name):
        d = MIGRATION_OUTPUT_DIR / safe_name(flow_name) / "MigrationPlan"
    else:
        d = STAGING_DIR / safe_name(flow_name) / "MigrationPlan"
    d.mkdir(parents=True, exist_ok=True)
    return d


# Maps a component "type" tag (used by component_registry.py, migrate.prompt.md, etc.) to
# its subfolder under migration-output/<flow>/. Names match the structure in requirement #11
# exactly, including the mixed-case folders.
COMPONENT_TYPE_SUBFOLDER = {
    "process": "processes",
    "connection": "connections",
    "profile": "profiles",
    "map": "maps",
    "property": "properties",
    "crossreference": "properties",
    "plan": "MigrationPlan",
    "test": "TestCases",
    "doc": "Documentations",
    "log": "logs",
}

# Every interface folder gets exactly these subfolders at Step 0.
OUTPUT_SUBFOLDERS = ["processes", "connections", "profiles", "maps", "properties",
                     "MigrationPlan", "TestCases", "Documentations", "logs"]


def component_type_dir(flow_name: str, component_type: str, ensure: bool = True) -> Path:
    """Folder for a component type, e.g. ('OrderMgmt_CustomerOrder', 'map') ->
    migration-output/OrderMgmt_CustomerOrder/maps/. 'plan' resolves via plan_dir() (staging
    before Step 0). Every other type requires the Step-0 folder to exist. Unknown types fall
    back to 'processes/' rather than inventing a new folder."""
    if component_type == "plan":
        return plan_dir(flow_name)
    base = flow_output_dir(flow_name, ensure=ensure)
    d = base / COMPONENT_TYPE_SUBFOLDER.get(component_type, "processes")
    if ensure:
        d.mkdir(parents=True, exist_ok=True)
    return d
