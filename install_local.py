"""Install this plugin into the active Hermes profile using Hermes' enable command."""

import argparse
import os
from pathlib import Path
import shutil
import sqlite3
from datetime import datetime, timezone


PLUGIN_FILES = ("__init__.py", "library.py", "pdf_reader.py", "pdf_qa.py", "requirements-pdf.txt", "plugin.yaml", "README.md")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, help="Explicit Hermes profile directory")
    parser.add_argument("--upgrade", action="store_true", help="Back up installed plugin files and its SQLite library before replacing changed files")
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    missing = [name for name in PLUGIN_FILES if not (source / name).is_file()]
    if missing:
        raise SystemExit("Incomplete plugin package. Missing files: " + ", ".join(missing))
    try:
        from hermes_cli.profiles import get_active_profile, get_profile_dir
        from hermes_constants import get_hermes_home
    except ImportError as exc:
        raise SystemExit("Hermes Agent is not available in this Python environment. Run this installer using the Python interpreter that runs Hermes.") from exc

    if args.home:
        home = args.home.resolve()
    elif os.environ.get("HERMES_HOME"):
        home = get_hermes_home()
    else:
        home = get_profile_dir(get_active_profile())
    os.environ["HERMES_HOME"] = str(home)
    destination = home / "plugins" / "research-library"
    files = PLUGIN_FILES
    changed = [name for name in files if (destination / name).exists() and (destination / name).read_bytes() != (source / name).read_bytes()]
    if changed and not args.upgrade:
        raise SystemExit("Installed files differ. Stop Hermes and run with --upgrade to back up and replace this plugin.")
    if changed:
        backup = home / "plugin-backups" / "research-library" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup.mkdir(parents=True)
        for name in files:
            if (destination / name).exists():
                shutil.copy2(destination / name, backup / name)
        database = home / "plugin-data" / "research-library" / "library.sqlite3"
        if database.exists():
            from contextlib import closing
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as src_db, closing(sqlite3.connect(backup / "library.sqlite3")) as dst_db:
                src_db.backup(dst_db)
        print(f"Backup: {backup}")
    destination.mkdir(parents=True, exist_ok=True)
    for name in files:
        shutil.copy2(source / name, destination / name)
    from hermes_cli.plugins_cmd import cmd_enable
    cmd_enable("research-library")
    print(f"Installed: {destination}")
    print("Restart Hermes to load the updated Research Library tools.")


if __name__ == "__main__":
    main()
