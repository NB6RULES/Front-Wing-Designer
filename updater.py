"""
updater.py - GitHub-release based self-updater for Front Wing Designer.

Flow (EXE build):
  1. fetch_latest() asks the GitHub API for the newest release of REPO.
  2. If its tag (v1.N) is newer than wing_core.VERSION the GUI offers the update.
  3. download() streams FrontWingDesigner.exe next to the running EXE (.download),
     checks size + Windows PE header.
  4. install_and_restart() renames the running EXE to *.old (Windows allows
     renaming a running executable), moves the new one into its place and
     launches it; the GUI then exits.  If renaming is blocked (protected
     folder), a tiny .cmd script waits for the app to close and swaps the files.
  5. cleanup_old() deletes leftover *.old files on the next start.

When run from source (python wing_designer.py) updates just open the release page.
"""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = "NB6RULES/Front-Wing-Designer"
# Update channel: "stable" = main branch builds (tags v1.N, FrontWingDesigner.exe);
# "ai" = ai-assistant branch builds (pre-releases ai-v1.N, FrontWingDesigner-AI.exe), so the AI
# build only ever updates to newer AI builds and never to the stable app (and vice versa).
CHANNEL = "ai"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
API_RELEASES = f"https://api.github.com/repos/{REPO}/releases?per_page=50"
TAG_PREFIX = "ai-v" if CHANNEL == "ai" else "v"
RELEASES_PAGE = (f"https://github.com/{REPO}/releases?q=ai-v&expanded=true" if CHANNEL == "ai"
                 else f"https://github.com/{REPO}/releases/latest")
ASSET_NAME = "FrontWingDesigner-AI.exe" if CHANNEL == "ai" else "FrontWingDesigner.exe"
UA = {"User-Agent": "FrontWingDesigner-updater", "Accept": "application/vnd.github+json"}


# ---------------------------------------------------------------- versions
def parse_version(s: str):
    nums = re.findall(r"\d+", str(s))
    return tuple(int(n) for n in nums) if nums else (0,)


def is_newer(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


# ---------------------------------------------------------------- user config
def _config_path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "FrontWingDesigner")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "settings.json")


def load_config():
    cfg = {"auto_check": True, "skip_version": ""}
    try:
        with open(_config_path(), "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        with open(_config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------- GitHub
def _get_json(url, timeout):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def pick_channel_release(releases, prefix=None):
    """Newest non-draft release whose tag starts with prefix (e.g. 'ai-v')."""
    prefix = prefix or TAG_PREFIX
    cands = [r for r in releases if not r.get("draft") and str(r.get("tag_name", "")).startswith(prefix)]
    if not cands:
        raise RuntimeError("No release found for this update channel yet")
    return max(cands, key=lambda r: parse_version(r["tag_name"][len(prefix):]))


def fetch_latest(timeout=10):
    if CHANNEL == "ai":
        data = pick_channel_release(_get_json(API_RELEASES, timeout))
    else:
        data = _get_json(API_LATEST, timeout)
    tag = data.get("tag_name", "")
    asset = next((a for a in data.get("assets", []) if a.get("name", "").lower() == ASSET_NAME.lower()), None)
    return {
        "tag": tag,
        "version": tag[len(TAG_PREFIX):] if tag.startswith(TAG_PREFIX) else tag.lstrip("vV"),
        "name": data.get("name") or tag,
        "notes": data.get("body") or "",
        "page": data.get("html_url") or RELEASES_PAGE,
        "url": asset.get("browser_download_url") if asset else None,
        "size": int(asset.get("size", 0)) if asset else 0,
        "published": data.get("published_at", ""),
    }


def download(url, dest, expected_size=0, progress=None, cancelled=lambda: False):
    """Stream url -> dest. progress(done_bytes, total_bytes). Returns dest."""
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or expected_size or 0)
        done = 0
        while True:
            if cancelled():
                raise RuntimeError("Download cancelled")
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    size = os.path.getsize(part)
    if expected_size and size != expected_size:
        os.remove(part)
        raise RuntimeError(f"Download incomplete ({size} of {expected_size} bytes)")
    with open(part, "rb") as f:
        if f.read(2) != b"MZ":
            os.remove(part)
            raise RuntimeError("Downloaded file is not a Windows executable")
    os.replace(part, dest)
    return dest


# ---------------------------------------------------------------- install
def _clean_env():
    """Environment for launching a fresh PyInstaller one-file EXE from inside one."""
    env = os.environ.copy()
    meipass = getattr(sys, "_MEIPASS", None)
    for k in list(env):
        v = env[k]
        if k.startswith(("_MEI", "_PYI")) or k in ("TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "MATPLOTLIBDATA"):
            env.pop(k, None)
        elif meipass and meipass in v:
            env.pop(k, None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _detached_flags():
    if os.name != "nt":
        return 0
    return 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW


def target_paths():
    exe = os.path.abspath(sys.executable)
    return exe, exe + ".download"


def install_and_restart(new_file: str) -> str:
    """Swap the running EXE for new_file and launch it. Returns 'restarted' or 'scheduled'."""
    exe = os.path.abspath(sys.executable)
    old = exe + ".old"
    try:
        if os.path.exists(old):
            os.remove(old)
    except OSError:
        old = f"{exe}.{int(time.time())}.old"
    try:
        os.replace(exe, old)            # renaming a running EXE is allowed on Windows
        try:
            os.replace(new_file, exe)
        except OSError:
            os.replace(old, exe)        # roll back
            raise
        refresh_shell_icon(exe)
        subprocess.Popen([exe], cwd=os.path.dirname(exe), env=_clean_env(), close_fds=True,
                         creationflags=_detached_flags())
        return "restarted"
    except OSError:
        # fallback: let a script swap the files once this process has exited
        script = os.path.join(tempfile.gettempdir(), f"fwd_update_{os.getpid()}.cmd")
        with open(script, "w", encoding="utf-8") as f:
            f.write(
                "@echo off\r\n"
                "set n=0\r\n"
                ":wait\r\n"
                "timeout /t 1 /nobreak >nul\r\n"
                f'move /y "{new_file}" "{exe}" >nul 2>&1 && goto done\r\n'
                "set /a n+=1\r\n"
                "if %n% lss 60 goto wait\r\n"
                "exit /b 1\r\n"
                ":done\r\n"
                f'start "" "{exe}"\r\n'
                'del "%~f0"\r\n'
            )
        subprocess.Popen(["cmd", "/c", script], env=_clean_env(), close_fds=True,
                         creationflags=_detached_flags())
        return "scheduled"


def refresh_shell_icon(path=None):
    """Ask Windows Explorer to drop its cached icon (after the EXE was replaced in place)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        shell32 = ctypes.windll.shell32
        if path:
            # SHCNE_UPDATEITEM (0x2000) with SHCNF_PATHW (0x0005)
            shell32.SHChangeNotify(0x00002000, 0x0005, ctypes.c_wchar_p(path), None)
        # SHCNE_ASSOCCHANGED (0x08000000), SHCNF_IDLIST (0) - Explorer refreshes icons
        shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def cleanup_old():
    """Remove leftovers of a previous update; returns True if we were just updated."""
    if not is_frozen():
        return False
    exe = os.path.abspath(sys.executable)
    updated = False
    for f in glob.glob(exe + "*.old") + glob.glob(exe + ".download.part"):
        try:
            os.remove(f)
            updated = updated or f.endswith(".old")
        except OSError:
            pass
    if updated:
        refresh_shell_icon(exe)
    return updated
