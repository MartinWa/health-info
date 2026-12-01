"""Seed or refresh a Linux virtualenv in the development volume from the image."""

import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    if os.geteuid() == 0:
        raise RuntimeError("Run development commands as a non-root user.")
    state = Path("/state")
    environment = state / "venv"
    fingerprint = Path("/opt/venv-seed.sha256").read_text()
    with (state / ".venv.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = environment / ".image-fingerprint"
        if not stamp.exists() or stamp.read_text() != fingerprint:
            if environment.exists():
                shutil.rmtree(environment)
            shutil.copytree("/opt/venv-seed", environment, symlinks=True)
            stamp.write_text(fingerprint)
    (state / "tmp").mkdir(exist_ok=True)
    subprocess.run(
        [str(environment / "bin/python"), "-c", "import django, pytest, waitress"],
        check=True,
    )
    # The compiled catalogue is gitignored, so a fresh checkout has none and the switcher
    # would silently stay English. It is written into the state volume, not the working copy:
    # on a CI runner the checkout is bind-mounted and not writable by this user.
    if (Path("/app") / "locale").is_dir():
        (state / "locale").mkdir(exist_ok=True)
        subprocess.run(
            [
                str(environment / "bin/python"),
                "tools/compile_translations.py",
                "--output",
                str(state / "locale"),
            ],
            cwd="/app",
            check=True,
        )
        os.environ["HEALTH_INFO_LOCALE_DIR"] = str(state / "locale")
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
