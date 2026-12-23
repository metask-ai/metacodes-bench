"""Give a task its own compose overlay in place of the run's shared one."""

from __future__ import annotations

from pathlib import Path

TASK_OVERLAYS = "task-overlays"


def for_task(overlay: Path, task: str) -> Path:
    own = overlay.parent / TASK_OVERLAYS / (task + ".json")
    return own if own.is_file() else overlay


def install(environment_class) -> None:
    normalize = environment_class._normalize_extra_docker_compose_paths

    def per_task(environment, paths):
        task = Path(environment.environment_dir).parent.name
        return [for_task(path, task) for path in normalize(paths)]

    environment_class._normalize_extra_docker_compose_paths = per_task
