#!/usr/bin/env python
"""
create_conda_lockfile.py

generates a pinned conda lockfile from environment.yml so the
<folder_name> environment can be reproduced exactly in the future

usage:

    cd <repo root where environment.yml lives>
    python create_conda_lockfile.py

re-run any time environment.yml changes
"""

import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ENV_FILE = "environment.yml"
LOCK_FILE = "conda-lock.yml"
PLATFORMS = ["osx-arm64", "linux-64"] # mac is arm64, Duke Computing Cluster is linux
ENV_NAME = "nisar_tide"   # add applicable conda environment

def run(cmd: list[str]) -> None:
    print(f"$ {' '.join(cmd)}")
    subprocess.run(cmd, check=True)

def ensure_conda_lock_installed() -> None:
    if shutil.which("conda-lock"):
        return
    print("conda-lock not found, installing...")
    try:
        run([sys.executable, "-m", "pip", "install", "conda-lock", "--break-system-packages"])
    except subprocess.CalledProcessError:
        run([sys.executable, "-m", "pip", "install", "conda-lock"])

def stamp_timestamp(lock_file: str) -> None:
    """
    insert a '# Generated: <UTC timestamp>' comment as the second line
    
    conda-lock rewrites the whole file on every run, so this has to be
    re-applied after each 'conda-lock lock' call rather than added once
    """
    path = Path(lock_file)
    lines = path.read_text().splitlines(keepends=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp_line = f"# Generated: {timestamp}\n"
    # lines[0] is conda-lock's own "DO NOT EDIT" header comment: insert after it
    lines.insert(1, stamp_line)
    path.write_text("".join(lines))
    print(f"stamped {lock_file} with generation timestamp: {timestamp}")

def main() -> None:
    env_path = Path(ENV_FILE)
    if not env_path.exists():
        sys.exit(f"error: {ENV_FILE} not found in {Path.cwd()}; run this from the repo root")

    ensure_conda_lock_installed()

    platform_flags = []
    for p in PLATFORMS:
        platform_flags += ["-p", p]

    print(f"\nresolving {ENV_FILE} -> {LOCK_FILE} for: {', '.join(PLATFORMS)}")
    run(["conda-lock", "lock", "-f", ENV_FILE, *platform_flags, "--lockfile", LOCK_FILE])
    stamp_timestamp(LOCK_FILE)

    print(f"\ndone; commit {LOCK_FILE} alongside {ENV_FILE}")
    print("\nto recreate the environment from the lockfile later:")
    print(f"    conda-lock install --name {ENV_NAME} {LOCK_FILE}")

if __name__ == "__main__":
    main()
