from __future__ import annotations

import re
from pathlib import Path


EXPERIMENT_ID_RE = re.compile(r"^EXP-[0-9a-f]{32}$")


class ExperimentWorkspace:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def create(self, experiment_id: str) -> Path:
        if not EXPERIMENT_ID_RE.fullmatch(experiment_id):
            raise ValueError("Invalid experiment identifier")
        target = (self.root / experiment_id).resolve()
        if target.parent != self.root:
            raise ValueError("Experiment workspace escapes its configured root")
        target.mkdir(mode=0o700, exist_ok=False)
        return target

    def contains(self, path: str | Path) -> bool:
        resolved = Path(path).resolve()
        return resolved == self.root or self.root in resolved.parents
