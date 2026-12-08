"""Where finished audio lives: one file per key on disk.

Swap this class for S3 / R2 later; nothing else needs to change.
"""
import os
import tempfile
from pathlib import Path
from typing import Iterator


class AudioStore:
    def __init__(self, root: str | Path, ext: str = "mp3") -> None:
        self.root = Path(root)
        self.ext = ext
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.{self.ext}"

    def has(self, key: str) -> bool:
        return self.path(key).is_file()

    def save(self, key: str, data: bytes) -> None:
        """Write the whole file, then move it into place, so a reader never sees half a file."""
        final = self.path(key)
        final.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=final.parent, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, final)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def chunks(self, key: str, size: int = 32768) -> Iterator[bytes]:
        with open(self.path(key), "rb") as f:
            while piece := f.read(size):
                yield piece
