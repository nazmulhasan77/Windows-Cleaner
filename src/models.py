"""Data models for Windows Cleaner.

Python mirror of the macOS Cleaner `Models.swift` — safety levels, item
categories, clean actions, storage items, and disk summary helpers.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum


class SafetyLevel(str, Enum):
    SAFE = "Safe to Clean"
    OPTIONAL = "Optional / Review"
    IMPORTANT = "Important / Keep"

    @property
    def sort_order(self) -> int:
        return {SafetyLevel.SAFE: 0, SafetyLevel.OPTIONAL: 1, SafetyLevel.IMPORTANT: 2}[self]

    @property
    def badge_summary(self) -> str:
        if self is SafetyLevel.SAFE:
            return "100% safe cache or obsolete file. Apps recreate it automatically if needed."
        if self is SafetyLevel.OPTIONAL:
            return "Large optional data (models, VMs, project deps, or large downloads). Review before deleting."
        return "Active app, runtime, or core system data. Recommended to keep."


class ItemCategory(str, Enum):
    BROWSERS = "Browsers"
    DEV_CACHES = "Dev Caches"
    ANDROID = "Android & Mobile"
    AI_MODELS = "AI Models"
    VMS_DOCKER = "VMs & Docker"
    PACKAGE_MANAGERS = "Package Managers"
    IDE_APP_CACHES = "IDE & App Caches"
    PROJECT_DEPS = "Project Deps"
    LARGE_FILES = "Large Files"
    SYSTEM_RECYCLE = "System & Recycle Bin"
    APPLICATIONS = "Applications"

    @property
    def icon(self) -> str:
        """A short unicode glyph used as a lightweight icon in the GUI/CLI."""
        return {
            ItemCategory.BROWSERS: "\U0001F310",        # globe
            ItemCategory.DEV_CACHES: "\U0001F6E0",      # hammer & wrench
            ItemCategory.ANDROID: "\U0001F4F1",         # mobile phone
            ItemCategory.AI_MODELS: "\U0001F9E0",       # brain
            ItemCategory.VMS_DOCKER: "\U0001F4E6",      # package
            ItemCategory.PACKAGE_MANAGERS: "\U0001F4DA",  # books
            ItemCategory.IDE_APP_CACHES: "\U0001F527",  # wrench
            ItemCategory.PROJECT_DEPS: "\U0001F4C1",    # folder
            ItemCategory.LARGE_FILES: "\U0001F4C4",     # page
            ItemCategory.SYSTEM_RECYCLE: "\U0001F5D1",  # wastebasket
            ItemCategory.APPLICATIONS: "\U0001F5C2",    # card index
        }[self]


class ActionKind(str, Enum):
    REMOVE_ITEM = "remove_item"
    REMOVE_CHILDREN = "remove_children"
    SHELL = "shell"
    EMPTY_RECYCLE_BIN = "empty_recycle_bin"
    INSPECT_ONLY = "inspect_only"


@dataclass
class CleanAction:
    """Describes how a scanned item should be cleaned."""

    kind: ActionKind
    path: str = ""
    command: str = ""
    reason: str = ""
    description: str = ""
    requires_admin: bool = False

    @property
    def is_cleanable(self) -> bool:
        return self.kind is not ActionKind.INSPECT_ONLY

    @classmethod
    def remove_item(cls, path: str, requires_admin: bool = False) -> "CleanAction":
        return cls(kind=ActionKind.REMOVE_ITEM, path=path, requires_admin=requires_admin)

    @classmethod
    def remove_children(cls, path: str, requires_admin: bool = False) -> "CleanAction":
        return cls(kind=ActionKind.REMOVE_CHILDREN, path=path, requires_admin=requires_admin)

    @classmethod
    def shell(cls, command: str, description: str = "") -> "CleanAction":
        return cls(kind=ActionKind.SHELL, command=command, description=description)

    @classmethod
    def empty_recycle_bin(cls) -> "CleanAction":
        return cls(kind=ActionKind.EMPTY_RECYCLE_BIN)

    @classmethod
    def inspect_only(cls, reason: str) -> "CleanAction":
        return cls(kind=ActionKind.INSPECT_ONLY, reason=reason)


@dataclass
class StorageItem:
    name: str
    path: str
    category: ItemCategory
    safety: SafetyLevel
    recommendation: str
    impact_note: str
    size_bytes: int
    action: CleanAction
    requires_browser_quit: bool = False
    is_selected: bool = False
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def display_recommendation(self) -> str:
        return f"{self.recommendation} {self.impact_note}".strip()


@dataclass
class DiskSummary:
    total_bytes: int = 0
    used_bytes: int = 0
    free_bytes: int = 0

    @property
    def used_fraction(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return min(1.0, max(0.0, self.used_bytes / self.total_bytes))


@dataclass
class CleanOutcome:
    succeeded: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    reclaimed_bytes: int = 0


def format_bytes(num_bytes: int) -> str:
    """Human readable, 1024-based size string (KB / MB / GB / TB)."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(size) < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"
