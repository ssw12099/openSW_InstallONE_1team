import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build_monitor_agent():
    folder = ROOT / "runtime" / "monitor-agent-build"
    dist = folder / "dist"

    folder.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [
            sys.executable,
            "-X", "utf8",
            "-m", "PyInstaller",
            "--noconfirm",
            "--onefile",
            "--windowed",
            "--noupx",
            "--name", "InstallONE-Monitor-Agent",
            "--distpath", str(dist),
            "--workpath", str(folder / "work"),
            "--specpath", str(folder),
            "--paths", str(ROOT), "--collect-submodules", "mss",
            str(ROOT / "scripts" / "monitor_agent_gui.py"),
        ],
        cwd=ROOT,
        check=True,
    )

    executable = dist / "InstallONE-Monitor-Agent.exe"

    if not executable.is_file():
        raise RuntimeError("Monitoring agent build failed.")

    return executable


if __name__ == "__main__":
    print(build_monitor_agent())