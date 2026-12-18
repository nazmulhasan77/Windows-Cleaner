"""Disk cleaner for Windows.

Python mirror of the macOS Cleaner `Cleaner.swift`. Deletes selected items
(recycle-bin or permanent), guarding against unsafe paths and batching
admin-required deletions into a single UAC-elevated PowerShell run.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import tempfile

from models import ActionKind, CleanAction, CleanOutcome, StorageItem
from scanner import (
    APPDATA,
    HOME,
    LOCALAPPDATA,
    PROGRAM_DATA,
    PROGRAM_FILES,
    PROGRAM_FILES_X86,
    SYSTEM_DRIVE,
    TEMP,
)

WINDIR = os.environ.get("WINDIR", "C:\\Windows")

# Exact paths that must never be deleted.
_BLOCKED_ROOTS = {
    SYSTEM_DRIVE,
    HOME,
    LOCALAPPDATA,
    APPDATA,
    TEMP,
    WINDIR,
    PROGRAM_FILES,
    PROGRAM_FILES_X86,
    PROGRAM_DATA,
    os.path.join(SYSTEM_DRIVE, "Users"),
}

# Prefixes under which deletion is permitted.
_ALLOWED_PREFIXES = [
    HOME,
    LOCALAPPDATA,
    APPDATA,
    TEMP,
    os.path.join(PROGRAM_DATA, "chocolatey"),
    os.path.join(WINDIR, "Temp"),
    os.path.join(WINDIR, "SoftwareDistribution"),
    os.path.join(WINDIR, "Prefetch"),
    os.path.join(SYSTEM_DRIVE, "Windows.old"),
    os.path.join(SYSTEM_DRIVE, "$Recycle.Bin"),
]


def _norm(path: str) -> str:
    return os.path.normpath(os.path.abspath(path))


def is_safe_path(path: str) -> bool:
    if not path:
        return False
    norm = _norm(path)
    low = norm.lower()
    if low in {_norm(p).lower() for p in _BLOCKED_ROOTS}:
        return False
    for prefix in _ALLOWED_PREFIXES:
        plow = _norm(prefix).lower()
        if low == plow or low.startswith(plow + os.sep):
            return True
    return False


# ---------------------------------------------------------------------------
# Browser process handling
# ---------------------------------------------------------------------------

def is_browser_running(exe_name: str) -> bool:
    try:
        import psutil
    except ImportError:
        return False
    exe_low = exe_name.lower()
    for proc in psutil.process_iter(["name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name == exe_low:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def quit_browser(exe_name: str) -> bool:
    try:
        import psutil
    except ImportError:
        return True
    exe_low = exe_name.lower()
    targets = []
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").lower() == exe_low:
                targets.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    for proc in targets:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    try:
        _gone, alive = psutil.wait_procs(targets, timeout=5)
        return not alive
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Deletion primitives
# ---------------------------------------------------------------------------

def _send_to_recycle_bin(path: str) -> None:
    try:
        from send2trash import send2trash

        send2trash(path)
        return
    except ImportError:
        pass

    # Fallback: PowerShell VisualBasic FileSystem API.
    if os.path.isdir(path):
        method = "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory"
    else:
        method = "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile"
    escaped = path.replace("'", "''")
    script = (
        "Add-Type -AssemblyName Microsoft.VisualBasic; "
        f"{method}('{escaped}','OnlyErrorDialogs','SendToRecycleBin')"
    )
    _run_powershell(script, check=True)


def delete_path(path: str, use_recycle_bin: bool) -> None:
    if use_recycle_bin:
        _send_to_recycle_bin(path)
        return
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def _delete_children(parent: str, use_recycle_bin: bool) -> None:
    with os.scandir(parent) as entries:
        names = [entry.path for entry in entries]
    for child in names:
        if not is_safe_path(child):
            continue
        try:
            delete_path(child, use_recycle_bin)
        except OSError:
            continue


# ---------------------------------------------------------------------------
# PowerShell helpers
# ---------------------------------------------------------------------------

def _run_powershell(command: str, check: bool = False) -> int:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise OSError(proc.stderr.strip() or f"PowerShell exited with {proc.returncode}")
    return proc.returncode


def _encode_ps(command: str) -> str:
    return base64.b64encode(command.encode("utf-16-le")).decode("ascii")


def _run_elevated(script: str) -> bool:
    """Run a PowerShell script elevated (single UAC prompt) and wait for it."""
    inner = (
        "Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru "
        f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{_encode_ps(script)}' "
        "| Select-Object -ExpandProperty ExitCode"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", inner],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or "0" not in proc.stdout.strip():
        return False
    return True


def _empty_recycle_bin() -> bool:
    script = "try { Clear-RecycleBin -Force -ErrorAction Stop } catch { }; exit 0"
    return _run_powershell(script) == 0


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def clean(items: list[StorageItem], use_recycle_bin: bool = False) -> CleanOutcome:
    outcome = CleanOutcome()
    admin_jobs: list[tuple[str, int, CleanAction]] = []

    for item in items:
        action = item.action

        if action.kind is ActionKind.INSPECT_ONLY:
            outcome.failed.append((item.name, action.reason or "Inspect only"))
            continue

        if action.kind is ActionKind.SHELL:
            if _run_powershell(action.command) == 0:
                outcome.succeeded.append(item.name)
                outcome.reclaimed_bytes += item.size_bytes
            else:
                outcome.failed.append((item.name, f"Command failed: {action.command}"))
            continue

        if action.kind is ActionKind.EMPTY_RECYCLE_BIN:
            if _empty_recycle_bin():
                outcome.succeeded.append(item.name)
                outcome.reclaimed_bytes += item.size_bytes
            else:
                outcome.failed.append((item.name, "Failed to empty Recycle Bin"))
            continue

        # remove_item / remove_children
        if not is_safe_path(action.path):
            outcome.failed.append((item.name, "Blocked unsafe path"))
            continue

        if action.requires_admin:
            admin_jobs.append((item.name, item.size_bytes, action))
            continue

        try:
            if action.kind is ActionKind.REMOVE_ITEM:
                delete_path(action.path, use_recycle_bin)
            else:
                _delete_children(action.path, use_recycle_bin)
            outcome.succeeded.append(item.name)
            outcome.reclaimed_bytes += item.size_bytes
        except OSError as exc:
            outcome.failed.append((item.name, str(exc)))

    if admin_jobs:
        _run_admin_batch(admin_jobs, use_recycle_bin, outcome)

    return outcome


def _run_admin_batch(
    jobs: list[tuple[str, int, CleanAction]],
    use_recycle_bin: bool,
    outcome: CleanOutcome,
) -> None:
    lines = ["$ErrorActionPreference = 'SilentlyContinue'"]
    for _name, _size, action in jobs:
        escaped = action.path.replace("'", "''")
        if action.kind is ActionKind.REMOVE_ITEM:
            lines.append(f"Remove-Item -LiteralPath '{escaped}' -Recurse -Force")
        else:
            lines.append(
                f"Get-ChildItem -LiteralPath '{escaped}' -Force | "
                "Remove-Item -Recurse -Force"
            )
    lines.append("exit 0")

    if _run_elevated("\n".join(lines)):
        for name, size, _action in jobs:
            outcome.succeeded.append(name)
            outcome.reclaimed_bytes += size
    else:
        for name, _size, _action in jobs:
            outcome.failed.append((name, "Administrator authorization cancelled or failed"))
