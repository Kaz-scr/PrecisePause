"""
Precise Pause - OS glue: find the Roblox window and send hotkeys.

Windows: Win32 via ctypes (SendInput with virtual-key + scan code, so it works
         with apps that register global hotkeys).
macOS:   Quartz window list + pynput for key presses.
"""
from __future__ import annotations

import sys
import time
from typing import Optional, Tuple

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

Rect = Tuple[int, int, int, int]  # left, top, width, height (screen coords)

# --------------------------------------------------------------------------- #
# Hotkey parsing (shared)
# --------------------------------------------------------------------------- #
MODIFIERS = {"ctrl", "control", "alt", "shift", "win", "cmd", "super"}


def parse_combo(combo: str):
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods = [p for p in parts[:-1]]
    key = parts[-1]
    for m in mods:
        if m not in MODIFIERS:
            raise ValueError(f"unknown modifier '{m}' in '{combo}'")
    return mods, key


def to_pynput(combo: str) -> str:
    """'ctrl+f7' -> '<ctrl>+<f7>' (pynput GlobalHotKeys format)."""
    mods, key = parse_combo(combo)
    alias = {"control": "ctrl", "win": "cmd", "super": "cmd"}
    out = [f"<{alias.get(m, m)}>" for m in mods]
    out.append(key if len(key) == 1 else f"<{key}>")
    return "+".join(out)


# --------------------------------------------------------------------------- #
# Windows
# --------------------------------------------------------------------------- #
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    try:  # physical pixels everywhere so window rects match screen captures
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _INPUTunion(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTunion)]

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_EXTENDEDKEY = 0x0001
    MAPVK_VK_TO_VSC = 0

    VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
          "win": 0x5B, "cmd": 0x5B, "super": 0x5B,
          "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
          "home": 0x24, "end": 0x23, "insert": 0x2D, "delete": 0x2E,
          "pageup": 0x21, "pagedown": 0x22, "pause": 0x13}
    for _i in range(1, 25):
        VK[f"f{_i}"] = 0x6F + _i
    for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
        VK[_c] = ord(_c.upper())
    EXTENDED = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x5B}

    def _key_input(vk: int, up: bool) -> INPUT:
        scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        flags = KEYEVENTF_KEYUP if up else 0
        if vk in EXTENDED:
            flags |= KEYEVENTF_EXTENDEDKEY
        return INPUT(type=INPUT_KEYBOARD,
                     u=_INPUTunion(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))

    def send_combo(combo: str, hold_ms: int = 60) -> None:
        mods, key = parse_combo(combo)
        if key not in VK:
            raise ValueError(f"unsupported key '{key}'")
        seq = [VK[m] for m in mods] + [VK[key]]
        for vk in seq:
            inp = _key_input(vk, False)
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            time.sleep(0.01)
        time.sleep(hold_ms / 1000)
        for vk in reversed(seq):
            inp = _key_input(vk, True)
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            time.sleep(0.01)

    _EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    # explicit signatures so 64-bit window handles are passed correctly
    user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    def _find_roblox_hwnd() -> Optional[int]:
        found = []

        def cb(hwnd, _):
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value == "Roblox":
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows(_EnumProc(cb), 0)
        return found[0] if found else None

    _roblox_cache = {"hwnd": None, "checked": 0.0}

    def _roblox_hwnd_cached() -> Optional[int]:
        """Roblox's window, remembered (looking through every window 100+ times
        a second costs time).  Re-checked if it closes or is minimised."""
        c = _roblox_cache
        h = c["hwnd"]
        now = time.time()
        if h and user32.IsWindow(h) and user32.IsWindowVisible(h) and not user32.IsIconic(h):
            if now - c["checked"] < 2.0:
                return h
            buf = ctypes.create_unicode_buffer(16)
            user32.GetWindowTextW(h, buf, 16)
            if buf.value == "Roblox":
                c["checked"] = now
                return h
        h = _find_roblox_hwnd()
        c["hwnd"], c["checked"] = h, now
        return h

    def get_roblox_rect() -> Optional[Rect]:
        hwnd = _roblox_hwnd_cached()
        if not hwnd:
            return None
        rc = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
            return None
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        w, h = rc.right - rc.left, rc.bottom - rc.top
        if w < 200 or h < 200:
            return None
        return pt.x, pt.y, w, h

    def beep() -> None:
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass

    # ---- finding the Revolution window (by its .exe, not its title) ------ #
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                    wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        _SetLongPtr = user32.SetWindowLongPtrW
    except AttributeError:  # 32-bit Python
        _SetLongPtr = user32.SetWindowLongW
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    except OSError:
        dwmapi = None
    _GW_OWNER = 4
    _GWLP_HWNDPARENT = -8
    _exe_cache: dict = {}

    def _exe_of(hwnd) -> str:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in _exe_cache:
            return _exe_cache[pid.value]
        name = ""
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                name = buf.value
            kernel32.CloseHandle(h)
        _exe_cache[pid.value] = name
        return name

    def find_app_window(exe_name: str) -> Optional[int]:
        """Biggest visible top-level window belonging to `exe_name`."""
        want = exe_name.lower()
        best = [None, 0]

        def cb(hwnd, _):
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, _GW_OWNER):
                return True
            path = _exe_of(hwnd)
            if not path or path.replace("/", "\\").split("\\")[-1].lower() != want:
                return True
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            area = (rc.right - rc.left) * (rc.bottom - rc.top)
            if area > best[1]:
                best[0], best[1] = hwnd, area
            return True

        user32.EnumWindows(_EnumProc(cb), 0)
        return best[0]

    def app_running(exe_name: str) -> bool:
        return find_app_window(exe_name) is not None

    _app_cache: dict = {}

    def cached_app_window(exe_name: str) -> Optional[int]:
        """find_app_window, remembered: re-checked only if that window closes
        (looking through every window takes a few ms - not on a pause)."""
        h = _app_cache.get(exe_name)
        if h and user32.IsWindow(h) and user32.IsWindowVisible(h):
            return h
        h = find_app_window(exe_name)
        _app_cache[exe_name] = h
        return h

    def window_state(hwnd) -> Optional[Tuple[int, int, int, int, bool]]:
        """(left, top, right, bottom, minimized) of a window, or None if gone."""
        if not hwnd or not user32.IsWindow(hwnd):
            return None
        rc = wintypes.RECT()
        got = False
        if dwmapi is not None:  # visible frame, without the invisible resize border
            got = dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rc), ctypes.sizeof(rc)) == 0
        if not got:
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
        return rc.left, rc.top, rc.right, rc.bottom, bool(user32.IsIconic(hwnd))

    def set_owner(child_hwnd: int, owner_hwnd: int) -> None:
        """Make our dock button an owned window of Revolution: it then stays
        just above Revolution, hides when Revolution is minimised and never
        floats over Roblox or other apps."""
        _SetLongPtr(child_hwnd, _GWLP_HWNDPARENT, owner_hwnd or 0)

    # ---- clicking a button in a window WITHOUT focusing it ---------------- #
    _WM_MOUSEMOVE, _WM_LBUTTONDOWN, _WM_LBUTTONUP, _MK_LBUTTON = 0x0200, 0x0201, 0x0202, 0x0001
    _CWP_SKIPINVISIBLE, _CWP_SKIPTRANSPARENT = 0x0001, 0x0004
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
    user32.ChildWindowFromPointEx.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    def _deepest_child(top: int, sx: int, sy: int) -> int:
        """The innermost child window under a screen point (even if covered)."""
        h = top
        for _ in range(12):
            pt = wintypes.POINT(sx, sy)
            user32.ScreenToClient(h, ctypes.byref(pt))
            c = user32.ChildWindowFromPointEx(h, pt, _CWP_SKIPINVISIBLE | _CWP_SKIPTRANSPARENT)
            if not c or c == h:
                break
            h = c
        return h

    def post_click(top_hwnd: int, sx: int, sy: int) -> bool:
        """Click at a screen point inside `top_hwnd` by posting mouse messages
        straight to the window under it: no real mouse movement, no focus
        change, the window isn't brought to the front."""
        if not top_hwnd or not user32.IsWindow(top_hwnd):
            return False
        h = _deepest_child(top_hwnd, sx, sy)
        pt = wintypes.POINT(sx, sy)
        user32.ScreenToClient(h, ctypes.byref(pt))
        lp = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        ok = bool(user32.PostMessageW(h, _WM_MOUSEMOVE, 0, lp))
        ok &= bool(user32.PostMessageW(h, _WM_LBUTTONDOWN, _MK_LBUTTON, lp))
        ok &= bool(user32.PostMessageW(h, _WM_LBUTTONUP, 0, lp))     # no wait: the click fires on release
        return ok

    def foreground() -> int:
        return user32.GetForegroundWindow() or 0

    def root_of(hwnd: int) -> int:
        return (user32.GetAncestor(hwnd, 3) or hwnd) if hwnd else 0     # GA_ROOTOWNER

    def exe_name_of(hwnd: int) -> str:
        p = _exe_of(hwnd) if hwnd else ""
        return p.replace("/", "\\").split("\\")[-1].lower()

    def give_focus_back(hwnd: int) -> bool:
        """Put `hwnd` (Roblox) back in front after another window took focus."""
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        fg = user32.GetForegroundWindow()
        me = kernel32.GetCurrentThreadId()
        other = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(other and other != me and user32.AttachThreadInput(me, other, True))
        try:
            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd))
        finally:
            if attached:
                user32.AttachThreadInput(me, other, False)
        return ok

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]

    def is_admin() -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def window_elevated(hwnd) -> Optional[bool]:
        """Is the process owning this window running as administrator?
        None = couldn't tell (often because it IS elevated and we are not)."""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return None
        try:
            tok = wintypes.HANDLE()
            if not advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):   # TOKEN_QUERY
                return None
            try:
                val = wintypes.DWORD()
                ret = wintypes.DWORD()
                if not advapi32.GetTokenInformation(tok, 20, ctypes.byref(val), ctypes.sizeof(val),
                                                    ctypes.byref(ret)):        # TokenElevation
                    return None
                return bool(val.value)
            finally:
                kernel32.CloseHandle(tok)
        finally:
            kernel32.CloseHandle(h)

    def desktop_dir() -> str:
        import subprocess
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                capture_output=True, text=True, timeout=15,
                creationflags=0x08000000)  # CREATE_NO_WINDOW
            p = out.stdout.strip()
            if p:
                return p
        except Exception:
            pass
        import os
        return os.path.join(os.path.expanduser("~"), "Desktop")

    def make_shortcut(lnk_path: str, target: str, args: str, workdir: str, icon: str) -> bool:
        import subprocess

        def q(x: str) -> str:
            return x.replace("'", "''")
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk_path)}');"
              f"$s.TargetPath='{q(target)}';$s.Arguments='{q(args)}';"
              f"$s.WorkingDirectory='{q(workdir)}';$s.IconLocation='{q(icon)},0';$s.Save()")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=30, creationflags=0x08000000)
        return r.returncode == 0

# --------------------------------------------------------------------------- #
# macOS
# --------------------------------------------------------------------------- #
elif IS_MAC:
    def get_roblox_rect() -> Optional[Rect]:
        try:
            import Quartz  # pyobjc-framework-Quartz
        except ImportError:
            return None
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowOwnerName") != "Roblox" or w.get("kCGWindowLayer", 1) != 0:
                continue
            b = w.get("kCGWindowBounds") or {}
            x, y = int(b.get("X", 0)), int(b.get("Y", 0))
            ww, hh = int(b.get("Width", 0)), int(b.get("Height", 0))
            if ww < 200 or hh < 200:
                continue
            title_bar = 28 if hh < 2000 else 0  # windowed Roblox has a title bar
            return x, y + title_bar, ww, hh - title_bar
        return None

    def send_combo(combo: str, hold_ms: int = 60) -> None:
        from pynput.keyboard import Controller, Key
        mods, key = parse_combo(combo)
        kb = Controller()
        modmap = {"ctrl": Key.ctrl, "control": Key.ctrl, "alt": Key.alt,
                  "shift": Key.shift, "cmd": Key.cmd, "win": Key.cmd, "super": Key.cmd}
        k = getattr(Key, key) if hasattr(Key, key) else key
        held = [modmap[m] for m in mods]
        for m in held:
            kb.press(m)
        kb.press(k)
        time.sleep(hold_ms / 1000)
        kb.release(k)
        for m in reversed(held):
            kb.release(m)

    def beep() -> None:
        try:
            import subprocess
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"])
        except Exception:
            pass

else:  # Linux etc. - not supported by Revolution, but keep the module importable
    def get_roblox_rect() -> Optional[Rect]:
        return None

    def send_combo(combo: str, hold_ms: int = 60) -> None:
        from pynput.keyboard import Controller, Key
        mods, key = parse_combo(combo)
        kb = Controller()
        k = getattr(Key, key) if hasattr(Key, key) else key
        kb.press(k)
        time.sleep(hold_ms / 1000)
        kb.release(k)

    def beep() -> None:
        print("\a", end="", flush=True)


# --------------------------------------------------------------------------- #
# Fallbacks for non-Windows (docking/shortcut features are Windows-only)
# --------------------------------------------------------------------------- #
if not IS_WIN:
    def find_app_window(exe_name: str):
        return None

    def cached_app_window(exe_name: str):
        return None

    def app_running(exe_name: str) -> bool:
        return False

    def window_state(hwnd):
        return None

    def set_owner(child_hwnd: int, owner_hwnd: int) -> None:
        pass

    def desktop_dir() -> str:
        import os
        return os.path.join(os.path.expanduser("~"), "Desktop")

    def make_shortcut(lnk_path: str, target: str, args: str, workdir: str, icon: str) -> bool:
        return False

    def is_admin() -> bool:
        return False

    def window_elevated(hwnd):
        return None

    def post_click(top_hwnd: int, sx: int, sy: int) -> bool:
        return False

    def foreground() -> int:
        return 0

    def root_of(hwnd: int) -> int:
        return hwnd

    def exe_name_of(hwnd: int) -> str:
        return ""

    def give_focus_back(hwnd: int) -> bool:
        return False
