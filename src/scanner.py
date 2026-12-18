"""Disk scanner for Windows.

Python mirror of the macOS Cleaner `Scanner.swift`. Walks the well-known
Windows locations (browser caches, dev caches, package-manager caches,
project dependencies, large files, installed apps) and produces
`StorageItem` entries with a safety recommendation each.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from typing import Optional

from models import (
    CleanAction,
    DiskSummary,
    ItemCategory,
    SafetyLevel,
    StorageItem,
)

# Resolved user directories -------------------------------------------------
HOME = os.path.expanduser("~")
LOCALAPPDATA = os.environ.get("LOCALAPPDATA", os.path.join(HOME, "AppData", "Local"))
APPDATA = os.environ.get("APPDATA", os.path.join(HOME, "AppData", "Roaming"))
TEMP = os.environ.get("TEMP", os.path.join(LOCALAPPDATA, "Temp"))
SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:") + "\\"
PROGRAM_FILES = os.environ.get("ProgramFiles", "C:\\Program Files")
PROGRAM_FILES_X86 = os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")
PROGRAM_DATA = os.environ.get("ProgramData", "C:\\ProgramData")

MB = 1_000_000

# Directories scanned for project dependencies / large files.
USER_SCAN_ROOTS = [
    os.path.join(HOME, "Desktop"),
    os.path.join(HOME, "Downloads"),
    os.path.join(HOME, "Documents"),
    os.path.join(HOME, "source"),
    os.path.join(HOME, "Projects"),
]

PROJECT_DEP_DIRS = {"node_modules", ".venv", "venv", "build", "dist", "target"}
BROWSER_PROFILE_DIRS = ("Default", "Profile")

# Progress reporting --------------------------------------------------------
# A scan can take a while (walking multi-GB caches), so callers may pass a
# callback ``progress(percent: int, message: str)`` to ``scan_all`` to drive a
# progress indicator. The callback is stored here so the deep helpers can
# report which folder they are currently measuring.
_progress_callback = None
_progress_percent = 0


def _report(message: str) -> None:
    """Tell the active listener what is being measured right now."""
    if _progress_callback is not None:
        _progress_callback(_progress_percent, message)


@dataclass
class ScanResult:
    summary: DiskSummary
    items: list[StorageItem]
    blocked_paths: list[str]


def read_disk_summary() -> DiskSummary:
    try:
        usage = shutil.disk_usage(SYSTEM_DRIVE)
        return DiskSummary(
            total_bytes=usage.total,
            used_bytes=usage.used,
            free_bytes=usage.free,
        )
    except OSError:
        return DiskSummary()


def dir_size_bytes(path: str) -> int:
    """Recursively sum file sizes, tolerating permission errors and loops."""
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            continue
    return total


def _is_accessible(path: str) -> bool:
    try:
        with os.scandir(path):
            return True
    except OSError:
        return False


def scan_all(progress=None) -> ScanResult:
    """Scan the disk and return every large cleanable/junk item found.

    ``progress`` (optional) is called as ``progress(percent, message)`` so a UI
    can show live feedback instead of appearing frozen.
    """
    global _progress_callback, _progress_percent
    _progress_callback = progress

    summary = read_disk_summary()
    items: list[StorageItem] = []
    blocked: list[str] = []

    steps = [
        ("browser caches", lambda: _scan_browsers(items)),
        ("developer caches", lambda: _scan_dev_caches(items)),
        ("Android & mobile data", lambda: _scan_android(items)),
        ("AI models", lambda: _scan_ai_models(items)),
        ("virtual machines & Docker", lambda: _scan_vms_docker(items)),
        ("package-manager caches", lambda: _scan_package_managers(items)),
        ("IDE & app caches", lambda: _scan_ide_app_caches(items)),
        ("system & Recycle Bin", lambda: _scan_system_and_recycle_bin(items, blocked)),
        ("projects & large files", lambda: _scan_projects_and_large_files(items, blocked)),
        ("installed applications", lambda: _scan_applications(items)),
    ]

    total = len(steps)
    try:
        for index, (label, step) in enumerate(steps, start=1):
            _progress_percent = int((index - 1) * 100 / total)
            _report(label)
            step()
            _progress_percent = int(index * 100 / total)
            _report(label)
        _progress_percent = 100
        _report("final touches")
    finally:
        _progress_callback = None

    filtered = [i for i in items if i.size_bytes > MB]  # > 1 MB
    filtered.sort(key=lambda i: (i.safety.sort_order, -i.size_bytes))
    return ScanResult(summary=summary, items=filtered, blocked_paths=blocked)


# ---------------------------------------------------------------------------
# Browsers
# ---------------------------------------------------------------------------

def _iter_browser_profiles(root: str):
    if not os.path.isdir(root):
        return
    for entry in os.listdir(root):
        if entry == "Default" or entry.startswith("Profile"):
            yield entry, os.path.join(root, entry)


def _scan_browsers(items: list[StorageItem]) -> None:
    browsers = [
        ("Google Chrome", os.path.join(LOCALAPPDATA, "Google", "Chrome", "User Data"), "chrome.exe"),
        ("Microsoft Edge", os.path.join(LOCALAPPDATA, "Microsoft", "Edge", "User Data"), "msedge.exe"),
    ]

    for label, user_data, _exe in browsers:
        for profile_name, profile_path in _iter_browser_profiles(user_data) or []:
            for cache_sub in ("Cache", "Code Cache", "GPUCache"):
                _add_dir(
                    items,
                    name=f"{label} ({profile_name}) {cache_sub}",
                    path=os.path.join(profile_path, cache_sub),
                    category=ItemCategory.BROWSERS,
                    safety=SafetyLevel.SAFE,
                    recommendation="Safe to clean. Cached web images & scripts only.",
                    impact_note="Bookmarks, passwords, logins, extensions, and history stay untouched.",
                    children_only=True,
                    requires_browser_quit=True,
                )

            _add_dir(
                items,
                name=f"{label} ({profile_name}) Service Worker Cache",
                path=os.path.join(profile_path, "Service Worker"),
                category=ItemCategory.BROWSERS,
                safety=SafetyLevel.OPTIONAL,
                recommendation="Optional. Web app offline service worker cache.",
                impact_note="Sites re-cache scripts automatically on next visit.",
                min_bytes=50 * MB,
                children_only=True,
                requires_browser_quit=True,
            )


# ---------------------------------------------------------------------------
# Dev caches
# ---------------------------------------------------------------------------

def _scan_dev_caches(items: list[StorageItem]) -> None:
    _add_dir(
        items,
        name="Gradle Build Caches",
        path=os.path.join(HOME, ".gradle", "caches"),
        category=ItemCategory.DEV_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Downloaded Java/Android Gradle artifacts.",
        impact_note="Next Gradle build re-downloads required dependencies.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Gradle Daemon & Temp",
        path=os.path.join(HOME, ".gradle", "daemon"),
        category=ItemCategory.DEV_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Old Gradle daemon logs.",
        impact_note="Zero impact on projects.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Flutter / Dart Pub Cache",
        path=os.path.join(LOCALAPPDATA, "Pub", "Cache"),
        category=ItemCategory.DEV_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Cached Dart/Flutter packages.",
        impact_note="Run `flutter pub get` when building a Flutter project again.",
        children_only=True,
    )
    _add_dir(
        items,
        name="HuggingFace Cache",
        path=os.path.join(HOME, ".cache", "huggingface"),
        category=ItemCategory.DEV_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean if you don't need cached HF downloads offline.",
        impact_note="Transformers/Diffusers re-download models when needed.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Windows Store / MSIX Dev Cache",
        path=os.path.join(LOCALAPPDATA, "Microsoft", "WindowsApps"),
        category=ItemCategory.DEV_CACHES,
        safety=SafetyLevel.IMPORTANT,
        recommendation="Important. Installed Microsoft Store applications.",
        impact_note="Manage Store apps from Settings -> Apps or the Microsoft Store.",
        action_override=CleanAction.inspect_only(
            reason="Managed by Microsoft Store / Settings -> Apps"
        ),
    )


# ---------------------------------------------------------------------------
# Android & Mobile
# ---------------------------------------------------------------------------

def _scan_android(items: list[StorageItem]) -> None:
    avd_root = os.path.join(HOME, ".android", "avd")
    if os.path.isdir(avd_root):
        for avd in os.listdir(avd_root):
            if not avd.endswith(".avd"):
                continue
            avd_path = os.path.join(avd_root, avd)
            _add_dir(
                items,
                name=f"Android AVD Snapshots ({avd})",
                path=os.path.join(avd_path, "snapshots"),
                category=ItemCategory.ANDROID,
                safety=SafetyLevel.SAFE,
                recommendation="Safe to clean. Emulator quick-boot state snapshots.",
                impact_note="Emulator still works normally (performs a clean cold boot next time).",
                children_only=True,
            )
            _add_dir(
                items,
                name=f"Android Emulator Image ({avd})",
                path=avd_path,
                category=ItemCategory.ANDROID,
                safety=SafetyLevel.OPTIONAL,
                recommendation="Optional. Virtual Android phone disk image.",
                impact_note="Delete only if you no longer use this Android emulator.",
            )

    _add_dir(
        items,
        name="Android NDK",
        path=os.path.join(LOCALAPPDATA, "Android", "Sdk", "ndk"),
        category=ItemCategory.ANDROID,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional. Needed only for C/C++ native Android builds.",
        impact_note="Safe to remove for standard Flutter/Kotlin apps; re-installable in Android Studio.",
    )


# ---------------------------------------------------------------------------
# AI models
# ---------------------------------------------------------------------------

def _scan_ai_models(items: list[StorageItem]) -> None:
    _add_dir(
        items,
        name="Ollama Local Models",
        path=os.path.join(HOME, ".ollama", "models"),
        category=ItemCategory.AI_MODELS,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional. Downloaded Ollama models.",
        impact_note="Manage individual models with `ollama rm <model>`.",
        min_bytes=50 * MB,
        action_override=CleanAction.inspect_only(
            reason="Use `ollama list` and `ollama rm` to remove specific models"
        ),
    )

    lm_models = os.path.join(HOME, ".lmstudio", "models")
    if os.path.isdir(lm_models):
        for owner in os.listdir(lm_models):
            if owner.startswith("."):
                continue
            owner_path = os.path.join(lm_models, owner)
            if not os.path.isdir(owner_path):
                continue
            for repo in os.listdir(owner_path):
                if repo.startswith("."):
                    continue
                _add_dir(
                    items,
                    name=f"LM Studio Model: {owner}/{repo}",
                    path=os.path.join(owner_path, repo),
                    category=ItemCategory.AI_MODELS,
                    safety=SafetyLevel.OPTIONAL,
                    recommendation="Optional. Downloaded local LLM weights.",
                    impact_note="Delete if you no longer run this local model in LM Studio.",
                )


# ---------------------------------------------------------------------------
# VMs & Docker
# ---------------------------------------------------------------------------

def _scan_vms_docker(items: list[StorageItem]) -> None:
    _add_dir(
        items,
        name="Docker Desktop WSL Data",
        path=os.path.join(LOCALAPPDATA, "Docker", "wsl"),
        category=ItemCategory.VMS_DOCKER,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional. Holds Docker images, containers, and volumes.",
        impact_note="Best cleaned inside Docker Desktop or via `docker system prune -af --volumes`.",
        min_bytes=100 * MB,
        action_override=CleanAction.inspect_only(
            reason="Run `docker system prune -af --volumes` from Docker Desktop"
        ),
    )

    # WSL distro disks live at %LOCALAPPDATA%\Packages\<distro>\LocalState\ext4.vhdx.
    packages = os.path.join(LOCALAPPDATA, "Packages")
    if os.path.isdir(packages):
        try:
            names = os.listdir(packages)
        except OSError:
            names = []
        for name in names:
            vhdx = os.path.join(packages, name, "LocalState", "ext4.vhdx")
            if not os.path.isfile(vhdx):
                continue
            try:
                size = os.path.getsize(vhdx)
            except OSError:
                continue
            if size < 100 * MB:
                continue
            items.append(
                StorageItem(
                    name=f"WSL Distro Disk: {name}",
                    path=vhdx,
                    category=ItemCategory.VMS_DOCKER,
                    safety=SafetyLevel.OPTIONAL,
                    recommendation="Optional. Linux distro virtual disk used by WSL.",
                    impact_note="Shrink it or remove the distro with `wsl --unregister <distro>`.",
                    size_bytes=size,
                    action=CleanAction.inspect_only(
                        reason="Manage WSL distros via `wsl --list` and `wsl --unregister <distro>`"
                    ),
                )
            )


# ---------------------------------------------------------------------------
# Package manager caches
# ---------------------------------------------------------------------------

def _scan_package_managers(items: list[StorageItem]) -> None:
    _add_dir(
        items,
        name="npm Cache (_cacache)",
        path=os.path.join(LOCALAPPDATA, "npm-cache", "_cacache"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Downloaded npm package tarballs.",
        impact_note="Does not remove installed project or global packages.",
        children_only=True,
    )
    _add_dir(
        items,
        name="pip Cache",
        path=os.path.join(LOCALAPPDATA, "pip", "Cache"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Cached Python wheel downloads.",
        impact_note="Existing virtual environments remain intact.",
        children_only=True,
    )
    _add_dir(
        items,
        name="uv / Python Cache",
        path=os.path.join(LOCALAPPDATA, "uv", "cache"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Cached Python wheel downloads (uv).",
        impact_note="Existing virtual environments remain intact.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Yarn Cache",
        path=os.path.join(LOCALAPPDATA, "Yarn", "Cache"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Cached Yarn package archives.",
        impact_note="Next `yarn install` re-downloads required packages.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Scoop Download Cache",
        path=os.path.join(LOCALAPPDATA, "Scoop", "cache"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Downloaded Scoop installer archives.",
        impact_note="Installed Scoop packages remain intact.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Chocolatey Cache",
        path=os.path.join(PROGRAM_DATA, "chocolatey", "cache"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean (asks admin). Cached Chocolatey packages.",
        impact_note="Installed Chocolatey packages remain intact.",
        children_only=True,
        requires_admin=True,
    )
    _add_dir(
        items,
        name="NuGet Global Packages",
        path=os.path.join(HOME, ".nuget", "packages"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional. Global NuGet package cache used by .NET builds.",
        impact_note="Run `dotnet nuget locals global-packages --clear` to manage.",
        action_override=CleanAction.inspect_only(
            reason="Manage with `dotnet nuget locals global-packages --clear`"
        ),
    )
    _add_dir(
        items,
        name="Windows Installer Cache",
        path=os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Installer"),
        category=ItemCategory.PACKAGE_MANAGERS,
        safety=SafetyLevel.IMPORTANT,
        recommendation="Important. MSI cache required for repairing/uninstalling apps.",
        impact_note="Do not delete manually; use the Windows Disk Cleanup tool.",
        action_override=CleanAction.inspect_only(reason="Use the built-in Disk Cleanup tool"),
    )


# ---------------------------------------------------------------------------
# IDE & app caches
# ---------------------------------------------------------------------------

def _scan_ide_app_caches(items: list[StorageItem]) -> None:
    _add_dir(
        items,
        name="VS Code Cached Extension VSIXs",
        path=os.path.join(APPDATA, "Code", "CachedExtensionVSIXs"),
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Old extension `.vsix` installers.",
        impact_note="Your installed VS Code extensions and settings stay intact.",
        children_only=True,
    )
    _add_dir(
        items,
        name="VS Code Cache",
        path=os.path.join(APPDATA, "Code", "Cache"),
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Electron/Chromium caches for VS Code.",
        impact_note="Rebuilt automatically by VS Code.",
        children_only=True,
    )
    _add_dir(
        items,
        name="VS Code GPU Cache",
        path=os.path.join(APPDATA, "Code", "GPUCache"),
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Chromium GPU shader cache for VS Code.",
        impact_note="Rebuilt automatically by VS Code.",
        children_only=True,
    )
    _add_dir(
        items,
        name="VS Code Workspace Storage",
        path=os.path.join(APPDATA, "Code", "User", "workspaceStorage"),
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional. Per-project UI state & language server indexes.",
        impact_note="Safe to clear, though extensions may re-index open projects.",
        min_bytes=50 * MB,
        children_only=True,
    )
    _add_dir(
        items,
        name="User Temp (%TEMP%)",
        path=TEMP,
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Temporary files from running apps.",
        impact_note="Files still in use are skipped automatically.",
        children_only=True,
    )
    _add_dir(
        items,
        name="Windows Temp (C:\\Windows\\Temp)",
        path=os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Temp"),
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean (asks admin). System-wide temporary files.",
        impact_note="Files still in use are skipped automatically.",
        children_only=True,
        requires_admin=True,
    )
    _add_dir(
        items,
        name="Thumbnail & Icon Cache",
        path=os.path.join(LOCALAPPDATA, "Microsoft", "Windows", "Explorer"),
        category=ItemCategory.IDE_APP_CACHES,
        safety=SafetyLevel.SAFE,
        recommendation="Safe to clean. Cached file thumbnails and icons.",
        impact_note="Explorer rebuilds thumbnails on next view.",
        min_bytes=50 * MB,
        children_only=True,
    )


# ---------------------------------------------------------------------------
# System & Recycle Bin
# ---------------------------------------------------------------------------

def _scan_system_and_recycle_bin(items: list[StorageItem], blocked: list[str]) -> None:
    recycle_bin = os.path.join(SYSTEM_DRIVE, "$Recycle.Bin")
    if _is_accessible(recycle_bin):
        size = dir_size_bytes(recycle_bin)
        if size > MB:
            items.append(
                StorageItem(
                    name="Recycle Bin",
                    path=recycle_bin,
                    category=ItemCategory.SYSTEM_RECYCLE,
                    safety=SafetyLevel.SAFE,
                    recommendation="Safe to clean. Files you already moved to the Recycle Bin.",
                    impact_note="Emptying the Recycle Bin permanently removes deleted items.",
                    size_bytes=size,
                    action=CleanAction.empty_recycle_bin(),
                )
            )
    else:
        blocked.append(recycle_bin)

    _add_dir(
        items,
        name="Windows Update Download Cache",
        path=os.path.join(
            os.environ.get("WINDIR", "C:\\Windows"), "SoftwareDistribution", "Download"
        ),
        category=ItemCategory.SYSTEM_RECYCLE,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional (asks admin). Downloaded Windows Update packages.",
        impact_note="Windows re-downloads updates when needed. Stop the wuauserv service first.",
        min_bytes=100 * MB,
        children_only=True,
        requires_admin=True,
    )
    _add_dir(
        items,
        name="Windows Prefetch",
        path=os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Prefetch"),
        category=ItemCategory.SYSTEM_RECYCLE,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional (asks admin). App launch optimization files.",
        impact_note="Apps boot slightly slower once, then rebuild their prefetch data.",
        children_only=True,
        requires_admin=True,
    )
    _add_dir(
        items,
        name="Windows Old Installation (Windows.old)",
        path=os.path.join(SYSTEM_DRIVE, "Windows.old"),
        category=ItemCategory.SYSTEM_RECYCLE,
        safety=SafetyLevel.OPTIONAL,
        recommendation="Optional (asks admin). Previous Windows installation backup.",
        impact_note="Removing it means you cannot roll back to the previous Windows version.",
        min_bytes=500 * MB,
        children_only=False,
        requires_admin=True,
    )


# ---------------------------------------------------------------------------
# Project dependencies & large files
# ---------------------------------------------------------------------------

def _scan_projects_and_large_files(items: list[StorageItem], blocked: list[str]) -> None:
    for root in USER_SCAN_ROOTS:
        if not os.path.isdir(root):
            continue
        if not _is_accessible(root):
            blocked.append(root)
            continue

        root_depth = root.rstrip("\\").count("\\")
        for current, dirs, files in os.walk(root):
            depth = current.count("\\") - root_depth
            if depth > 4:
                dirs[:] = []
                continue

            for d in list(dirs):
                if d in PROJECT_DEP_DIRS:
                    dep_path = os.path.join(current, d)
                    dirs.remove(d)
                    _report(f"project {d}")
                    size = dir_size_bytes(dep_path)
                    if size > 25 * MB:
                        parent_name = os.path.basename(current)
                        items.append(
                            StorageItem(
                                name=f"Project {d} ({parent_name})",
                                path=dep_path,
                                category=ItemCategory.PROJECT_DEPS,
                                safety=SafetyLevel.OPTIONAL,
                                recommendation="Optional. Re-installable via `npm install`, `pip/uv`, or a fresh build.",
                                impact_note="Clean if this project is archived or idle.",
                                size_bytes=size,
                                action=CleanAction.remove_item(dep_path),
                            )
                        )

            for f in files:
                fpath = os.path.join(current, f)
                try:
                    fsize = os.path.getsize(fpath)
                except OSError:
                    continue
                if fsize > 150 * MB:
                    items.append(
                        StorageItem(
                            name=f"Large File: {f}",
                            path=fpath,
                            category=ItemCategory.LARGE_FILES,
                            safety=SafetyLevel.OPTIONAL,
                            recommendation=f"Optional. Large file (>150 MB) in {os.path.basename(root)}.",
                            impact_note="Review before deleting (e.g. installer or video export).",
                            size_bytes=fsize,
                            action=CleanAction.remove_item(fpath),
                        )
                    )


# ---------------------------------------------------------------------------
# Applications (visibility breakdown)
# ---------------------------------------------------------------------------

def _scan_applications(items: list[StorageItem]) -> None:
    entries: list[tuple[str, str, int]] = []
    for apps_root in (PROGRAM_FILES, PROGRAM_FILES_X86):
        if not os.path.isdir(apps_root):
            continue
        try:
            names = os.listdir(apps_root)
        except OSError:
            continue
        for entry in names:
            if entry.startswith("."):
                continue
            path = os.path.join(apps_root, entry)
            _report(f"installed app {entry}")
            size = dir_size_bytes(path)
            if size > 300 * MB:
                entries.append((entry, path, size))

    for entry, path, size in sorted(entries, key=lambda e: -e[2])[:12]:
        items.append(
            StorageItem(
                name=entry,
                path=path,
                category=ItemCategory.APPLICATIONS,
                safety=SafetyLevel.IMPORTANT,
                recommendation="Important. Installed application.",
                impact_note="Uninstall via Settings -> Apps only if you no longer use this app.",
                size_bytes=size,
                action=CleanAction.inspect_only(
                    reason="Uninstall applications from Settings -> Apps"
                ),
            )
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _add_dir(
    items: list[StorageItem],
    *,
    name: str,
    path: str,
    category: ItemCategory,
    safety: SafetyLevel,
    recommendation: str,
    impact_note: str,
    min_bytes: int = MB,
    children_only: bool = False,
    requires_admin: bool = False,
    requires_browser_quit: bool = False,
    action_override: Optional[CleanAction] = None,
) -> None:
    if not os.path.exists(path):
        return
    _report(name)
    size = dir_size_bytes(path)
    if size < min_bytes:
        return

    if action_override is not None:
        action = action_override
    elif children_only:
        action = CleanAction.remove_children(path, requires_admin=requires_admin)
    else:
        action = CleanAction.remove_item(path, requires_admin=requires_admin)

    items.append(
        StorageItem(
            name=name,
            path=path,
            category=category,
            safety=safety,
            recommendation=recommendation,
            impact_note=impact_note,
            size_bytes=size,
            action=action,
            requires_browser_quit=requires_browser_quit,
        )
    )
