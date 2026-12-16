"""Build the panel and write a local integration ZIP under dist/."""

import json
import os
import subprocess
import sys
from pathlib import Path

from package_marketplace import ROOT, build_package

FRONTEND = ROOT / "frontend"
OUTPUT = ROOT / "dist"


def main() -> None:
    """Build frontend assets, then package the version declared in the manifest."""
    npm = "npm.cmd" if os.name == "nt" else "npm"
    if not (FRONTEND / "node_modules").is_dir():
        subprocess.run([npm, "ci"], cwd=FRONTEND, check=True)
    subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)
    version = json.loads((ROOT / "custom_components" / "sonoff_device_hub" / "manifest.json").read_text(encoding="utf-8"))["version"]
    build_package(version, OUTPUT)
    print(OUTPUT / version / "sonoff_device_hub.zip")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
