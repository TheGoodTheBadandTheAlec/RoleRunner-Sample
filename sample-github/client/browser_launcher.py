"""Browser launcher for RoleRunner's SEEK session."""

from __future__ import annotations

import os
import platform
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from client.config_store import APP_DIR


@dataclass
class BrowserInstance:
    """Handle to a launched browser process."""
    process: subprocess.Popen
    cdp_port: int
    cdp_url: str
    profile_dir: Path
    executable: str
    hidden: bool = True

    def is_running(self) -> bool:
        return self.process.poll() is None

    def stop(self) -> None:
        """Gracefully terminate the browser."""
        if not self.is_running():
            return
        try:
            if platform.system() == "Windows":
                self.process.terminate()
            else:
                self.process.send_signal(signal.SIGTERM)
            self.process.wait(timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            self.process.kill()


def find_brave_executable() -> str | None:
    """Locate the Brave browser executable."""
    if platform.system() == "Windows":
        candidates = [
            os.path.expandvars(
                r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe"
            ),
            os.path.expandvars(
                r"%PROGRAMFILES(X86)%\BraveSoftware\Brave-Browser\Application\brave.exe"
            ),
            os.path.expandvars(
                r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"
            ),
        ]
    elif platform.system() == "Darwin":
        candidates = [
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
    else:
        candidates = [
            "/usr/bin/brave-browser",
            "/usr/bin/brave",
            "/snap/bin/brave",
        ]

    for path in candidates:
        if os.path.isfile(path):
            return path

    # Try PATH
    return shutil.which("brave") or shutil.which("brave-browser")


class BrowserStartError(RuntimeError):
    """User-facing error when the browser cannot start."""
    pass


def find_browser_executable() -> tuple[str, str]:
    """
    Find the Brave browser.

    Returns:
        Tuple of (executable_path, browser_name).

    Raises:
        BrowserStartError: If Brave is not found.
    """
    brave = find_brave_executable()
    if brave:
        return brave, "Brave"

    raise BrowserStartError(
        "RoleRunner requires Brave Browser. "
        "Download it free at https://brave.com/download/"
    )


def find_browser_executable_for(choice: str = "") -> tuple[str, str]:
    """Locate Brave browser."""
    return find_browser_executable()


def launch_browser(
    *,
    cdp_port: int = 9222,
    profile_dir: str | Path | None = None,
    hidden: bool = True,
    start_url: str = "about:blank",
    browser_choice: str = "",
    extra_args: list[str] | None = None,
) -> BrowserInstance:
    """
    Launch a browser with CDP remote debugging.

    Args:
        cdp_port: CDP (DevTools Protocol) port.
        profile_dir: User data directory (separate from user's normal profile).
        hidden: If True, launch offscreen / minimized.
        start_url: Initial URL to load.
        extra_args: Additional command-line arguments.

    Returns:
        BrowserInstance handle for managing the browser lifecycle.
    """
    exe, name = find_browser_executable_for(browser_choice)

    if profile_dir is None:
        profile_dir = APP_DIR / "browser_profile"
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    args = [
        exe,
        f"--remote-debugging-port={cdp_port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-extensions",
        "--disable-component-update",
    ]

    if hidden:
        if platform.system() == "Windows":
            args.extend([
                "--window-position=-32000,-32000",
                "--window-size=1280,900",
            ])
        elif platform.system() == "Darwin":
            args.extend([
                "--start-minimized",
                "--window-position=-32000,-32000",
                "--window-size=1280,900",
            ])
        else:
            args.extend([
                "--start-minimized",
                "--window-position=-32000,-32000",
                "--window-size=1280,900",
            ])

    if extra_args:
        args.extend(extra_args)

    args.append(start_url)

    # On Windows, use CREATE_NO_WINDOW to suppress the console
    kwargs: dict = {}
    if platform.system() == "Windows":
        CREATE_NO_WINDOW = 0x08000000
        kwargs["creationflags"] = CREATE_NO_WINDOW

    proc = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )

    # Wait for browser to be ready
    cdp_url = f"http://127.0.0.1:{cdp_port}"
    if not _wait_for_cdp(cdp_url, timeout=20):
        # Retry once with a different port before failing
        proc.kill()
        cdp_port += 1
        args = [a if not a.startswith("--remote-debugging-port") else f"--remote-debugging-port={cdp_port}" for a in args]
        proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        cdp_url = f"http://127.0.0.1:{cdp_port}"
        if not _wait_for_cdp(cdp_url, timeout=20):
            proc.kill()
            raise BrowserStartError(
                "Could not start the browser. Please close any other browser "
                "windows and try again. If the problem persists, restart your computer."
            )

    return BrowserInstance(
        process=proc,
        cdp_port=cdp_port,
        cdp_url=cdp_url,
        profile_dir=profile_dir,
        executable=exe,
        hidden=hidden,
    )


def _wait_for_cdp(url: str, timeout: int = 15) -> bool:
    """Poll CDP endpoint until it responds or timeout."""
    import urllib.request
    import urllib.error

    deadline = time.time() + timeout
    version_url = f"{url}/json/version"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(version_url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(0.5)
    return False


def _windows_for_process(pid: int) -> list[int]:
    """Return top-level Windows window handles for a process id."""
    if platform.system() != "Windows":
        return []

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    EnumWindows = user32.EnumWindowsW
    GetWindowThreadProcessId = user32.GetWindowThreadProcessId
    IsWindowVisible = user32.IsWindowVisible

    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, lparam):
        proc_id = wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value == pid and IsWindowVisible(hwnd):
            found.append(int(hwnd))
        return True

    EnumWindows(callback, 0)
    return found


def show_browser(instance: BrowserInstance) -> None:
    """
    Debug escape hatch: make a hidden browser visible.

    On Windows, moves the window back on-screen.
    On Linux/macOS, browser reveal is not exposed to normal users.
    """
    if not instance.is_running():
        return

    if platform.system() == "Windows":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            SetWindowPos = user32.SetWindowPos
            ShowWindow = user32.ShowWindow

            SW_SHOW = 5
            SWP_NOSIZE = 0x0001
            HWND_TOP = 0

            pid = instance.process.pid
            found = _windows_for_process(pid)
            for hwnd in found:
                ShowWindow(hwnd, SW_SHOW)
                SetWindowPos(hwnd, HWND_TOP, 100, 100, 0, 0, SWP_NOSIZE)

            instance.hidden = False
            print(f"[browser] Moved {len(found)} window(s) on-screen.")
        except Exception as exc:
            print(f"[browser] Could not show window: {exc}")
    else:
        print(
            "[browser] Browser reveal is only supported in Windows debug mode."
        )


def hide_browser(instance: BrowserInstance) -> None:
    """
    Move the controlled browser out of view after the user has signed in.

    This is only window management. It does not change browser identity,
    request headers, automation behavior, or site interaction logic.
    """
    if not instance.is_running():
        return

    if platform.system() == "Windows":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            SetWindowPos = user32.SetWindowPos
            ShowWindow = user32.ShowWindow

            SW_SHOWNOACTIVATE = 4
            SWP_NOZORDER = 0x0004
            SWP_NOACTIVATE = 0x0010

            found = _windows_for_process(instance.process.pid)
            for hwnd in found:
                ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                SetWindowPos(
                    hwnd,
                    0,
                    -32000,
                    -32000,
                    1280,
                    900,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                )

            instance.hidden = True
            print(f"[browser] Moved {len(found)} window(s) out of view.")
        except Exception as exc:
            print(f"[browser] Could not hide window: {exc}")
    else:
        instance.hidden = True


def save_cdp_url(instance: BrowserInstance, output_dir: Path) -> Path:
    """Write cdp_url.txt so other modules can connect."""
    out = output_dir / "cdp_url.txt"
    out.write_text(
        f"windows={instance.cdp_url}\n"
        f"wsl={instance.cdp_url}\n"
        f"{instance.cdp_url}\n",
        encoding="utf-8",
    )
    return out
