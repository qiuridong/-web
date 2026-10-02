"""Check working-tree source (including untracked additions); print locations, never values.

This does not erase Git history or revoke any credential. Run from the repository root.
"""
import re
import subprocess
from pathlib import Path


def main() -> int:
    paths = subprocess.check_output([
        "git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
    ]).split(b"\0")
    patterns = [re.compile(r"\bsa_[A-Za-z0-9_-]{43}\b"),
                re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
                re.compile(r"\b(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,})\b")]
    findings = 0
    for raw in sorted(set(paths)):
        if not raw:
            continue
        path = Path(raw.decode("utf-8"))
        if not path.is_file() or path.suffix.lower() not in {".md", ".txt", ".py", ".yaml", ".yml", ".json", ".toml", ".sh", ".ps1", ".ts", ".tsx"}:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for index, line in enumerate(lines, 1):
            if any(pattern.search(line) for pattern in patterns):
                print(f"Possible credential: {path.as_posix()}:{index}")
                findings += 1
    print(f"Credential-pattern findings: {findings} (working tree only)")
    return int(findings > 0)


if __name__ == "__main__":
    raise SystemExit(main())
