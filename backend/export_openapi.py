"""Export the actual route schemas without startup, credentials or production DB.

Usage: python -B export_openapi.py --output ABSOLUTE_PATH
Omit --output to emit JSON to stdout. No migrations or scheduler are started.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="panel-openapi-") as temporary:
        root = Path(temporary)
        os.environ.update({
            "ENVIRONMENT": "test", "DATABASE_URL": "sqlite:///:memory:",
            "SCHEDULER_DB_URL": "sqlite:///:memory:", "APP_DATA_DIR": str(root),
            "SCRIPTS_DIR": str(root / "scripts"), "LOGS_DIR": str(root / "logs"),
            "ENCRYPTION_KEY_PATH": str(root / "key"),
        })
        from app.main import create_app

        schema = json.dumps(create_app().openapi(), ensure_ascii=False, indent=2)
        if args.output:
            target = args.output.resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(schema + "\n", encoding="utf-8")
            print(target)
        else:
            print(schema)


if __name__ == "__main__":
    main()
