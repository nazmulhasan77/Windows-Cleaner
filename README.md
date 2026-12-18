# Windows Cleaner — Disk Audit & Safe Cleanup (GUI App + CLI)

A native **Windows** disk audit & safe-cleanup tool — a Python/PySide6 GUI app plus a PowerShell CLI script. Inspect storage usage, see safety recommendations, check/uncheck items, and clean safely.

![Windows Cleaner GUI — storage overview bar, safety filters, and per-item recommendations](assets/screenshot.png)

> Mirrors the macOS Cleaner project: same safety model (Safe / Optional / Important), same read-everything / delete-only-what-you-select workflow.

## Safety levels

| Level | Meaning |
|---|---|
| 🛡 **Safe to Clean** | 100% safe cache or obsolete file. Apps recreate it automatically. |
| ⚠ **Optional / Review** | Large optional data (models, VMs, project deps, large downloads). Review first. |
| 🔒 **Important / Keep** | Active app, runtime, or core system data. Recommended to keep. |

## Option A: GUI App (`Windows Cleaner.exe`)

Run from source:

```powershell
python -m pip install -r requirements.txt
python src\main.py
```

Or build a standalone executable:

```powershell
.\build_app.ps1            # -> dist\Windows Cleaner.exe
.\build_app.ps1 -Zip       # also -> Windows-Cleaner.zip
```

Features:
- **Storage overview bar** — used/free breakdown colored by safety level.
- **Sidebar filters** — by safety level or category (Browsers, Dev Caches, Android & Mobile, AI Models, VMs & Docker, Package Managers, IDE & App Caches, Project Deps, Large Files, System & Recycle Bin, Applications).
- **Checkboxes & safety notes** — check individual items or click **Select All Safe**, open any path in Explorer, choose **Move to Recycle Bin** vs permanent delete, and confirm before cleaning.
- **Browser-safe** — if Chrome/Edge is running, it offers to close it first (bookmarks, passwords, and cookies are never touched).

### Automated GitHub Releases

Pushing a version tag (`git tag v1.0.0 && git push origin v1.0.0`) or triggering **Actions → Release Windows Cleaner → Run workflow** builds `Windows Cleaner.exe`, packages `Windows-Cleaner.zip`, and publishes a GitHub Release with `SHA256SUMS.txt`.

## Option B: CLI Script (`win_clean.ps1`)

### 1. Full Storage Breakdown (read-only)

```powershell
powershell -ExecutionPolicy Bypass -File .\win_clean.ps1 -Audit
```

Shows drive usage, Tier-1 cache sizes (Chrome/Edge, npm, pip, uv, Yarn, Scoop, pub, Gradle, HuggingFace, VS Code, temp), Tier-2 optional sizes (Recycle Bin, Windows Update cache, Prefetch, Windows.old, project deps), and large files (>150 MB).

### 2. Preview cleanup without deleting

```powershell
.\win_clean.ps1 -Clean -DryRun
```

### 3. Safe cache cleanup (Tier 1)

```powershell
.\win_clean.ps1 -Clean
.\win_clean.ps1 -Clean -Yes      # non-interactive
```

### 4. Deep cleanup (Tier 1 + Tier 2 prompts)

```powershell
.\win_clean.ps1 -Deep
```

> **Note:** Admin-only targets (Windows Temp, Windows Update cache, Prefetch, Windows.old) trigger a single UAC prompt. Browser caches are skipped automatically while Chrome/Edge is running.

## First launch

The executable is unsigned, so Windows SmartScreen may warn about an unknown publisher — click **More info → Run anyway**. Admin actions prompt a single User Account Control (UAC) dialog.

## Project layout

```
Windows-Cleaner/
├─ src/
│  ├─ main.py       # application entry point
│  ├─ models.py     # SafetyLevel / ItemCategory / CleanAction / StorageItem / DiskSummary
│  ├─ scanner.py    # scans Windows cache, dev, project and app locations
│  ├─ cleaner.py    # safe-path guard, recycle-bin/permanent delete, UAC batching
│  └─ ui.py         # PySide6 MainWindow / ItemRow / ConfirmDialog
├─ assets/
│  ├─ icon.png      # app icon source
│  ├─ icon.ico      # app icon (Windows executable)
│  └─ screenshot.png # README preview
├─ win_clean.ps1    # PowerShell CLI
├─ build_app.ps1    # PyInstaller build script
├─ requirements.txt
└─ .github/workflows/release.yml
```
