import re
from pathlib import Path

from app.core.config import get_settings

SAFE_TASK_ID = re.compile(r"^[A-Za-z0-9-]+$")


class ArtifactStore:
    def __init__(self, root: str | Path | None = None) -> None:
        configured_root = root or get_settings().app_output_dir
        self.root = Path(configured_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def task_directory(self, task_id: str) -> Path:
        if not SAFE_TASK_ID.fullmatch(task_id):
            raise ValueError("Invalid task id")
        directory = (self.root / task_id).resolve()
        if not directory.is_relative_to(self.root):
            raise ValueError("Artifact path escapes the output directory")
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def path_for(self, task_id: str, filename: str) -> Path:
        if Path(filename).name != filename:
            raise ValueError("Artifact filename must not contain a path")
        path = (self.task_directory(task_id) / filename).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Artifact path escapes the output directory")
        return path

    def resolve_existing(self, stored_path: str) -> Path:
        path = Path(stored_path).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise FileNotFoundError("Artifact does not exist")
        return path
