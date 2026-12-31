"""Native Windows paths for filesystem operations that can exceed MAX_PATH."""

import os
from pathlib import Path


def native_path(path: Path, *, reserve: int = 0) -> Path:
    text = str(path)
    if os.name != "nt" or len(text) + reserve < 240 or text.startswith("\\\\?\\"):
        return path
    absolute = os.path.abspath(text)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)
