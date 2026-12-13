"""Local JMeter installation and per-run directory."""

import ctypes
import os
from pathlib import Path
import shutil
import tempfile


def desktop_root():
    # CSIDL_DESKTOPDIRECTORY follows Windows Known Folder redirection.
    folder = ctypes.create_unicode_buffer(32768)
    if os.name != "nt" or ctypes.windll.shell32.SHGetFolderPathW(None, 16, None, 0, folder):
        raise ValueError("无法定位 Windows 桌面，请指定 --out。")
    return Path(folder.value) / "jmeter"


def prepare_output(root):
    root = (root or desktop_root()).resolve()
    try:
        root.mkdir(parents=True)
        return root
    except FileExistsError:
        return Path(tempfile.mkdtemp(prefix="run-", dir=root))


def resolve_java():
    home = os.environ.get("JAVA_HOME")
    if home:
        binary = Path(home) / "bin" / ("java.exe" if os.name == "nt" else "java")
        if binary.is_file():
            return str(binary)
    return shutil.which("java")
