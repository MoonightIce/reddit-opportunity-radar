from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


PROJECT_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_BASE_LINK = Path(".local") / "knowledge-base"
REQUIRED_ENTRIES = ("CLAUDE.md", "index.md", "wiki")


class KnowledgeBaseError(ValueError):
    """Raised when a local knowledge-base link cannot be configured."""


@dataclass(frozen=True)
class KnowledgeBaseStatus:
    state: str
    link_path: Path
    resolved_path: Optional[Path]
    message: str = ""

    @property
    def exit_code(self) -> int:
        return 1 if self.state == "invalid" else 0


def knowledge_base_link_path(project_root: Path = PROJECT_ROOT) -> Path:
    return project_root / KNOWLEDGE_BASE_LINK


def _resolve_path(path: Path) -> Path:
    expanded = path.expanduser()
    try:
        return expanded.resolve(strict=False)
    except RuntimeError as exc:
        raise KnowledgeBaseError(f"path contains a symlink loop: {expanded}") from exc


def _validate_target(path: Path) -> Path:
    resolved = _resolve_path(path)
    if not resolved.exists():
        raise KnowledgeBaseError(f"knowledge-base target does not exist: {resolved}")
    if not resolved.is_dir():
        raise KnowledgeBaseError(f"knowledge-base target is not a directory: {resolved}")
    if not os.access(resolved, os.R_OK):
        raise KnowledgeBaseError(f"knowledge-base target is not readable: {resolved}")

    missing = []
    for entry in REQUIRED_ENTRIES:
        entry_path = resolved / entry
        if entry == "wiki":
            valid = entry_path.is_dir()
        else:
            valid = entry_path.is_file() and os.access(entry_path, os.R_OK)
        if not valid:
            missing.append(entry)
    if missing:
        names = ", ".join(missing)
        raise KnowledgeBaseError(f"knowledge-base target is missing required entries: {names}")
    return resolved


def _invalid_status(link_path: Path, message: str, resolved_path: Optional[Path]) -> KnowledgeBaseStatus:
    return KnowledgeBaseStatus(
        state="invalid",
        link_path=link_path,
        resolved_path=resolved_path,
        message=message,
    )


def inspect_knowledge_base(project_root: Path = PROJECT_ROOT) -> KnowledgeBaseStatus:
    link_path = knowledge_base_link_path(project_root)
    if not os.path.lexists(link_path):
        return KnowledgeBaseStatus(
            state="unconfigured",
            link_path=link_path,
            resolved_path=None,
        )

    try:
        resolved_path = _resolve_path(link_path)
    except KnowledgeBaseError as exc:
        return _invalid_status(link_path, str(exc), link_path.absolute())
    if not link_path.is_symlink():
        return _invalid_status(
            link_path,
            "local knowledge-base entry is not a symlink",
            resolved_path,
        )

    try:
        validated_path = _validate_target(resolved_path)
    except KnowledgeBaseError as exc:
        return _invalid_status(link_path, str(exc), resolved_path)
    return KnowledgeBaseStatus(
        state="configured",
        link_path=link_path,
        resolved_path=validated_path,
    )


def _create_or_replace_link(link_path: Path, target: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_link = link_path.parent / f".{link_path.name}.tmp-{uuid.uuid4().hex}"
    try:
        os.symlink(str(target), str(temporary_link), target_is_directory=True)
        os.replace(str(temporary_link), str(link_path))
    except OSError as exc:
        if os.path.lexists(temporary_link):
            temporary_link.unlink()
        raise KnowledgeBaseError(f"could not create local knowledge-base link: {exc}") from exc


def link_knowledge_base(path: Path, project_root: Path = PROJECT_ROOT) -> KnowledgeBaseStatus:
    target = _validate_target(path)
    link_path = knowledge_base_link_path(project_root)

    if os.path.lexists(link_path):
        if not link_path.is_symlink():
            raise KnowledgeBaseError(
                f"local knowledge-base entry already exists and is not a symlink: {link_path}"
            )
        try:
            current_target = _resolve_path(link_path)
        except KnowledgeBaseError:
            _create_or_replace_link(link_path, target)
        else:
            if current_target != target:
                _create_or_replace_link(link_path, target)
    else:
        _create_or_replace_link(link_path, target)

    status = inspect_knowledge_base(project_root)
    if status.state != "configured":
        raise KnowledgeBaseError(status.message or "local knowledge-base link is invalid")
    return status


def format_status(status: KnowledgeBaseStatus) -> str:
    lines = [
        f"status: {status.state}",
        f"link: {status.link_path}",
        f"path: {status.resolved_path if status.resolved_path is not None else '-'}",
    ]
    if status.message:
        lines.append(f"reason: {status.message}")
    return "\n".join(lines)
