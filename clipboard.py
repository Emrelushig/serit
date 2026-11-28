"""Şerit pano yöneticisi (P0): Sade, hafif, güvenli ve çok türlü pano geçmişi.

Anti-slop felsefesi:
  * Saf Python + Qt QClipboard + Win32 gizlilik/kaynak tespiti (harici bağımlılık yok).
  * Güvenli: Şifre yöneticisi gizlilik bayraklarını, dışlanan uygulamaları ve devasa metinleri (>50 KB) yoksayar.
  * Atomik JSON depolama (logpath yönlendirmesiyle testleri ve gerçek veriyi korur).
  * Anlık tür + dil tespiti: URL, Renk (hex/rgb/hsl), Kod (CSS, JSON, Python, JS/TS, HTML, SQL, Shell, C#), Görsel ve Düz Metin.
"""

from __future__ import annotations

import atexit
import concurrent.futures
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication, QImage

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import logpath  # noqa: E402

CLIPBOARD_FILE_NAME = "clipboard.json"
IMAGE_CACHE_SUBDIR = "clip-images"
MAX_CLIPS = 200
VALID_CAPACITY_OPTIONS: Tuple[int, ...] = (50, 100, 200, 500)
MAX_TEXT_LEN = 50_000
PREVIEW_LEN = 120

# Parola yöneticileri: varsayılan dışlama listesi (küçük harf exe adları).
PASSWORD_MANAGER_EXES: frozenset[str] = frozenset({
    "1password.exe",
    "1password-browser-support.exe",
    "bitwarden.exe",
    "keepass.exe",
    "keepassxc.exe",
    "lastpass.exe",
    "lastpassbroker.exe",
    "dashlane.exe",
    "dashlaneplugin.exe",
    "enpass.exe",
    "protonpass.exe",
    "roboform.exe",
    "nordpass.exe",
})

# Yaygın uygulamalar için kısa görünen ad tablosu (küçük harf exe -> görünen ad).
APP_DISPLAY_NAMES: Dict[str, str] = {
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "vivaldi.exe": "Vivaldi",
    "arc.exe": "Arc",
    "code.exe": "VS Code",
    "code - insiders.exe": "VS Code",
    "cursor.exe": "Cursor",
    "windsurf.exe": "Windsurf",
    "pycharm64.exe": "PyCharm",
    "idea64.exe": "IntelliJ IDEA",
    "devenv.exe": "Visual Studio",
    "slack.exe": "Slack",
    "discord.exe": "Discord",
    "teams.exe": "Teams",
    "ms-teams.exe": "Teams",
    "telegram.exe": "Telegram",
    "whatsapp.exe": "WhatsApp",
    "winword.exe": "Word",
    "excel.exe": "Excel",
    "powerpnt.exe": "PowerPoint",
    "outlook.exe": "Outlook",
    "olk.exe": "Outlook",
    "onenote.exe": "OneNote",
    "notepad.exe": "Not Defteri",
    "notepad++.exe": "Notepad++",
    "windowsterminal.exe": "Terminal",
    "wt.exe": "Terminal",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "cmd.exe": "Komut İstemi",
    "explorer.exe": "Dosya Gezgini",
    "figma.exe": "Figma",
    "notion.exe": "Notion",
    "obsidian.exe": "Obsidian",
    "postman.exe": "Postman",
    "spotify.exe": "Spotify",
    "snippingtool.exe": "Ekran Alıntısı",
    "screenclippinghost.exe": "Ekran Alıntısı",
}

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Windows pano gizlilik bayrakları ve kaynak pencere/süreç API'leri.
# https://learn.microsoft.com/windows/win32/dataxchg/clipboard-formats
try:
    import ctypes as _ctypes
    from ctypes import wintypes as _wintypes

    _user32 = _ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = _ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.RegisterClipboardFormatW.argtypes = [_wintypes.LPCWSTR]
    _user32.RegisterClipboardFormatW.restype = _wintypes.UINT
    _user32.IsClipboardFormatAvailable.argtypes = [_wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = _wintypes.BOOL
    _user32.OpenClipboard.argtypes = [_wintypes.HWND]
    _user32.OpenClipboard.restype = _wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = _wintypes.BOOL
    _user32.GetClipboardData.argtypes = [_wintypes.UINT]
    _user32.GetClipboardData.restype = _wintypes.HANDLE
    _user32.GetClipboardOwner.argtypes = []
    _user32.GetClipboardOwner.restype = _wintypes.HWND
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = _wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [_wintypes.HWND, _wintypes.LPDWORD]
    _user32.GetWindowThreadProcessId.restype = _wintypes.DWORD

    _kernel32.GlobalLock.argtypes = [_wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = _ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [_wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = _wintypes.BOOL
    _kernel32.GlobalSize.argtypes = [_wintypes.HGLOBAL]
    _kernel32.GlobalSize.restype = _ctypes.c_size_t
    _kernel32.OpenProcess.argtypes = [_wintypes.DWORD, _wintypes.BOOL, _wintypes.DWORD]
    _kernel32.OpenProcess.restype = _wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        _wintypes.HANDLE,
        _wintypes.DWORD,
        _wintypes.LPWSTR,
        _wintypes.LPDWORD,
    ]
    _kernel32.QueryFullProcessImageNameW.restype = _wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [_wintypes.HANDLE]
    _kernel32.CloseHandle.restype = _wintypes.BOOL

    _EXCLUDE_CLIPBOARD_CF = _user32.RegisterClipboardFormatW(
        "ExcludeClipboardContentFromMonitorProcessing"
    )
    _CAN_INCLUDE_HISTORY_CF = _user32.RegisterClipboardFormatW(
        "CanIncludeInClipboardHistory"
    )
    _CLIPBOARD_VIEWER_IGNORE_CF = _user32.RegisterClipboardFormatW(
        "Clipboard Viewer Ignore"
    )
except Exception:  # pragma: no cover - Windows dışı ortam
    _ctypes = None
    _wintypes = None
    _user32 = None
    _kernel32 = None
    _EXCLUDE_CLIPBOARD_CF = 0
    _CAN_INCLUDE_HISTORY_CF = 0
    _CLIPBOARD_VIEWER_IGNORE_CF = 0


def _clipboard_history_disallowed() -> bool:
    """CanIncludeInClipboardHistory formatı 0 (DWORD) ise geçmişe alınmamalı."""
    if _user32 is None or _kernel32 is None or not _CAN_INCLUDE_HISTORY_CF:
        return False
    try:
        if not _user32.IsClipboardFormatAvailable(_CAN_INCLUDE_HISTORY_CF):
            return False
        if not _user32.OpenClipboard(None):
            return True  # format mevcut ama okunamadı: gizlilik lehine atla
        try:
            handle = _user32.GetClipboardData(_CAN_INCLUDE_HISTORY_CF)
            if not handle:
                return True
            size = int(_kernel32.GlobalSize(handle) or 0)
            ptr = _kernel32.GlobalLock(handle)
            if not ptr:
                return True
            try:
                if size >= 4:
                    return int(_ctypes.c_uint32.from_address(ptr).value) == 0
                if size >= 1:
                    return int(_ctypes.c_uint8.from_address(ptr).value) == 0
                return True
            finally:
                _kernel32.GlobalUnlock(handle)
        finally:
            _user32.CloseClipboard()
    except Exception:
        return False


def _clipboard_is_private() -> bool:
    """Pano içeriği gizlilik bayrağıyla işaretlenmiş mi (şifre/2FA/API anahtarı)."""
    if _user32 is None:
        return False
    try:
        if _EXCLUDE_CLIPBOARD_CF and _user32.IsClipboardFormatAvailable(_EXCLUDE_CLIPBOARD_CF):
            return True
        if _CLIPBOARD_VIEWER_IGNORE_CF and _user32.IsClipboardFormatAvailable(_CLIPBOARD_VIEWER_IGNORE_CF):
            return True
    except Exception:
        pass
    return _clipboard_history_disallowed()


def friendly_app_name(exe: str) -> str:
    """İşlem exe adından/yolundan kısa görünen uygulama adı üretir."""
    raw = str(exe or "").strip()
    if not raw:
        return ""
    base = os.path.basename(raw.replace("/", "\\")).strip()
    if not base:
        return ""
    low = base.lower()
    if low in APP_DISPLAY_NAMES:
        return APP_DISPLAY_NAMES[low]
    if not low.endswith(".exe") and f"{low}.exe" in APP_DISPLAY_NAMES:
        return APP_DISPLAY_NAMES[f"{low}.exe"]
    stem = Path(base).stem.strip()
    if not stem:
        return ""
    if stem.islower() or stem.isupper():
        return stem.capitalize()
    return stem[0].upper() + stem[1:]


def _exe_basename_for_pid(pid: int) -> str:
    """PID üzerinden exe dosya adını (ör. 'chrome.exe') hızlıca okur."""
    if pid <= 0:
        return ""
    if _kernel32 is not None and _ctypes is not None and _wintypes is not None:
        h_proc = None
        try:
            h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if h_proc:
                buf_len = _wintypes.DWORD(512)
                buf = _ctypes.create_unicode_buffer(512)
                if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, _ctypes.byref(buf_len)):
                    val = buf.value.strip()
                    if val:
                        return os.path.basename(val)
        except Exception:
            pass
        finally:
            if h_proc:
                try:
                    _kernel32.CloseHandle(h_proc)
                except Exception:
                    pass
    try:
        import psutil

        name = psutil.Process(int(pid)).name()
        return os.path.basename(str(name or "").strip())
    except Exception:
        return ""


def get_clipboard_source_exe() -> str:
    """Pano sahibinin (yoksa ön plan penceresinin) işlem exe adını döndürür."""
    if _user32 is None or _ctypes is None or _wintypes is None:
        return ""
    try:
        hwnd = int(_user32.GetClipboardOwner() or 0)
        if not hwnd:
            hwnd = int(_user32.GetForegroundWindow() or 0)
        if not hwnd:
            return ""
        pid = _wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, _ctypes.byref(pid))
        pid_val = int(pid.value or 0)
        if pid_val <= 0:
            return ""
        return _exe_basename_for_pid(pid_val)
    except Exception:
        return ""


def get_clipboard_source_app() -> Tuple[str, str]:
    """(exe_adi, gorunen_ad) ikilisi döndürür; bilinmiyorsa ('', '')."""
    exe = get_clipboard_source_exe()
    if not exe:
        return "", ""
    return exe, friendly_app_name(exe)


def parse_excluded_apps(raw: Any) -> Set[str]:
    """Virgül/noktalı virgül/satırla ayrılmış dışlanan exe listesini normalleştirir."""
    items: List[str] = []
    if isinstance(raw, str):
        items = re.split(r"[,;\r\n]+", raw)
    elif isinstance(raw, (list, tuple, set, frozenset)):
        for entry in raw:
            if isinstance(entry, str):
                items.extend(re.split(r"[,;\r\n]+", entry))
    result: Set[str] = set()
    for part in items:
        cleaned = os.path.basename(part.strip().replace("/", "\\")).lower()
        if not cleaned:
            continue
        result.add(cleaned)
        if not cleaned.endswith(".exe"):
            result.add(f"{cleaned}.exe")
        else:
            stem = cleaned[:-4]
            if stem:
                result.add(stem)
    return result


def is_app_excluded(
    exe: str,
    *,
    exclude_password_managers: bool = True,
    custom_excluded: Iterable[str] = (),
) -> bool:
    """Kaynak uygulamanın pano kaydından hariç tutulup tutulmadığını kontrol eder."""
    raw = os.path.basename(str(exe or "").strip().replace("/", "\\")).lower()
    if not raw:
        return False
    stem = raw[:-4] if raw.endswith(".exe") else raw
    exe_full = raw if raw.endswith(".exe") else f"{raw}.exe"
    if exclude_password_managers and (exe_full in PASSWORD_MANAGER_EXES or raw in PASSWORD_MANAGER_EXES):
        return True
    custom_set = custom_excluded if isinstance(custom_excluded, (set, frozenset)) else parse_excluded_apps(list(custom_excluded))
    return raw in custom_set or exe_full in custom_set or stem in custom_set


# --- Tür ve Dil Algılama -------------------------------------------------------------------

_RE_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RE_RGB_CALL = re.compile(r"^rgba?\(\s*([^)]+)\s*\)$", re.IGNORECASE)
_RE_HSL_CALL = re.compile(r"^hsla?\(\s*([^)]+)\s*\)$", re.IGNORECASE)
_RE_NUM_UNIT = re.compile(r"^([+-]?(?:\d+(?:\.\d+)?|\.\d+))(%|deg|rad|grad|turn)?$", re.IGNORECASE)
_RE_URL = re.compile(r"^(?:https?|ftp)://[^\s/$.?#][^\s]*$", re.IGNORECASE)

_RE_HTML_TAG = re.compile(
    r"^\s*<!DOCTYPE\s+html|"
    r"<(?:html|head|body|div|span|section|article|header|footer|nav|main|form|input|button|"
    r"script|style|table|thead|tbody|tr|td|th|ul|ol|li|p|h[1-6]|a|img|link|meta)\b[^>]*>",
    re.IGNORECASE,
)
_RE_HTML_PAIR = re.compile(r"<([a-zA-Z][a-zA-Z0-9-]*)(?:\s[^>]*)?>.*</\1>", re.DOTALL)

_SQL_PROSE_ARTICLES = frozenset({
    "the", "a", "an", "this", "that", "these", "those",
    "our", "your", "my", "its", "their", "his", "her",
    "all", "any", "some", "each", "every",
})

_RE_SQL_SELECT = re.compile(
    r"(?:^|[\n;(])\s*(SELECT)\s+(.+?)\s+(FROM)\s+([a-zA-Z_\"`\[\]][\w.\"`\[\]]*)",
    re.IGNORECASE | re.DOTALL,
)
_RE_SQL_EXTRA_CLAUSE = re.compile(
    r"(?:\b(?:WHERE|JOIN|GROUP\s+BY|ORDER\s+BY|LIMIT|HAVING|DISTINCT|UNION)\b|\*|;|\bAS\s+[a-zA-Z_]\w*|,)",
    re.IGNORECASE,
)
_RE_SQL_DML_DDL = re.compile(
    r"(?:(?:^|[\n;(])\s*(?:"
    r"INSERT\s+INTO\s+[a-zA-Z_\"`\[\]]\w*|"
    r"UPDATE\s+[a-zA-Z_\"`\[\]]\w*\s+SET\s+[a-zA-Z_\"`\[\]]\w*\s*=|"
    r"DELETE\s+FROM\s+(?!(?:the|a|an|this|that|our|your|my)\b)[a-zA-Z_\"`\[\]]\w*|"
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|INDEX|DATABASE|FUNCTION|PROCEDURE)\s+[a-zA-Z_\"`\[\]]\w*|"
    r"ALTER\s+TABLE\s+[a-zA-Z_\"`\[\]]\w*|"
    r"DROP\s+(?:TABLE|VIEW|INDEX|DATABASE)\s+(?:IF\s+EXISTS\s+)?[a-zA-Z_\"`\[\]]\w*|"
    r"WITH\s+[a-zA-Z_]\w*\s+AS\s*\()"
    r"|\b(?:INNER|LEFT|RIGHT|FULL)\s+JOIN\s+[a-zA-Z_\"`\[\]]\w*\s+ON\b)",
    re.IGNORECASE | re.DOTALL,
)

_RE_CSHARP = re.compile(
    r"(?:^\s*using\s+System(?:\.\w+)*\s*;|"
    r"\bnamespace\s+[\w.]+\s*[\{;]|"
    r"\b(?:public|private|protected|internal)\s+(?:static\s+|readonly\s+|async\s+|sealed\s+|abstract\s+)*(?:class|struct|interface|record|enum|void|Task(?:<[^>]+>)?|int|string|bool|decimal)\b|"
    r"\bConsole\.Write(?:Line)?\s*\(|"
    r"\{\s*get;\s*(?:private\s+|init\s+)?set;\s*\}|"
    r"\bIEnumerable<|\bList<|\bDictionary<)",
    re.MULTILINE,
)

_RE_PYTHON = re.compile(
    r"(?:^\s*(?:async\s+)?def\s+[a-zA-Z_]\w*\s*\([^)]*\)\s*(?:->[^:]+)?\s*:|"
    r"^\s*class\s+[a-zA-Z_]\w*(?:\s*\([^)]*\))?\s*:|"
    r"^\s*from\s+[a-zA-Z_][\w.]*\s+import\s+[a-zA-Z_*]|"
    r"^\s*import\s+[a-zA-Z_][\w.]*(?:\s+as\s+\w+)?(?:\s*,\s*[a-zA-Z_][\w.]*)*\s*$|"
    r"\bif\s+__name__\s*==\s*['\"]__main__['\"]\s*:|"
    r"^\s*elif\s+.+:|"
    r"^\s*except(?:\s+[\w.]+(?:\s+as\s+\w+)?)?\s*:|"
    r"^\s*@(?:dataclass|staticmethod|classmethod|property|pytest\b)|"
    r"^\s*(?:for\s+[a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*\s+in\s+[^\n:]+:|while\s+[^\n:]+:|with\s+[^\n:]+\s+as\s+[a-zA-Z_]\w*\s*:)\s*\n[ \t]+\S)",
    re.MULTILINE,
)

_RE_JSTS = re.compile(
    r"(?:\b(?:const|let|var)\s+[a-zA-Z_$][\w$]*(?:\s*:\s*[^=\n]+)?\s*=|"
    r"\b(?:async\s+)?function\s*[a-zA-Z_$]*\s*\(|"
    r"(?:\([^)\n]*\)|\b[a-zA-Z_$][\w$]*)\s*=>\s*\{|"
    r"\([^)\n]*\)\s*=>\s*(?:[a-zA-Z_$][\w$]*\s*[\(.+\-*/]|[\[\{'\"])|"
    r"\bconsole\.(?:log|warn|error|info|debug|table)\s*\(|"
    r"\bexport\s+(?:default\s+|const\s+|let\s+|function\s+|class\s+|interface\s+|type\s+)[a-zA-Z_$]|"
    r"\bimport\s+(?:\{[^}]+\}|[\w$]+)\s+from\s+['\"]|"
    r"\binterface\s+[A-Z]\w*\s*\{|"
    r"\btype\s+[A-Z]\w*\s*=|"
    r"\bdocument\.(?:querySelector|getElementById|createElement)\b|"
    r"\S\s*(?<!=)(?:===|!==)(?!=)\s*\S)",
)

_CSS_PROPS = (
    "display", "color", "background", "background-color", "font-size", "font-family",
    "font-weight", "padding", "margin", "border", "border-radius", "width", "height",
    "max-width", "min-height", "position", "top", "left", "right", "bottom", "z-index",
    "flex", "flex-direction", "justify-content", "align-items", "gap", "grid-template-columns",
    "opacity", "box-shadow", "transform", "transition", "overflow", "cursor", "line-height",
)
_RE_CSS_BLOCK = re.compile(
    r"(?:^|\n)\s*(?:@(?:media|keyframes|supports|layer|font-face|container|page|property)\b[^{]*\{|"
    r"[.#:\w\-\[\]='\",*>+~][.#:\w\-\[\]='\"\s,*>+~]{0,80}\{(?:[^{}]*\n)?[^}]*[a-zA-Z-]+\s*:\s*[^{};]+;[^}]*\})",
    re.IGNORECASE,
)
_RE_CSS_DECL = re.compile(
    r"(?:^|[\n;{])\s*(?:" + "|".join(re.escape(p) for p in _CSS_PROPS) + r"|--[a-zA-Z0-9_-]+)\s*:\s*[^;\n]{1,80};",
    re.IGNORECASE,
)

_RE_SHELL = re.compile(
    r"(?:^#!\s*/(?:usr/)?(?:local/)?bin/(?:env\s+)?(?:ba|z|da|k|c)?sh\b|"
    r"^\s*(?:Get|Set|New|Remove|Invoke|Write|Select|Start|Stop|Test|Import|Export|Format|Where|ForEach)-[A-Z][a-zA-Z]+\b|"
    r"\$env:[A-Za-z_]\w*|"
    r"^\s*(?:sudo\s+)?git\s+(?:status|add|commit|push|pull|fetch|checkout|switch|branch|merge|rebase|diff|log|grep|stash|clone|init|reset|cherry-pick|tag|remote|worktree|show|restore|rev-parse|config|clean|bisect|submodule)\b|"
    r"^\s*(?:sudo\s+)?(?:docker|kubectl|helm|npm|pnpm|yarn|pip|pip3|pytest|python|python3|"
    r"curl|wget|ssh|scp|rsync|chmod|chown|grep|rg|awk|sed|tar|unzip|mkdir|rm|cp|mv|ls)\s+"
    r"(?:--|-[a-zA-Z]|[/~.\\]|\S+\.\S+|(?:install|run|test|build|add|remove|exec|dev|start|ps|images|compose|logs|apply|get|describe|init|ci|freeze|list|show)\b)|"
    r"^\s*export\s+[A-Z_][A-Z0-9_]*=|"
    r"^\s*(?:echo|cat)\s+.*(?:\||>>?|\$[A-Za-z_{]|['\"`]))",
    re.MULTILINE,
)

_RE_BULLET_LINE = re.compile(r"^\s*(?:[-*•·▶▸▪]|\d+[.)])\s+")
_RE_GENERIC_BRACE_PREFIX = re.compile(
    r"(?:\b(?:fn|func|function|class|struct|enum|impl|trait|interface|if|else|for|while|switch|try|catch|namespace|module|package)\b|\)\s*(?:->\s*[\w<>:&*]+\s*)?)\s*\{",
)
_RE_CODE_SEMI_LINE = re.compile(
    r"(?:"
    r"^\s*(?:int|float|double|char|bool|void|auto|var|val|let|const|final|static|return|throw|yield|break|continue|using|import|package|struct|typedef|extern)\b.+;\s*$|"
    r"^\s*[a-zA-Z_][\w.:>\[\]]*\s*\([^()\n]*\)\s*;\s*$|"
    r"^\s*[a-zA-Z_][\w.:>\[\]]*\s*(?:[+\-*/%&|^]?=|:=)\s*\S.+;\s*$"
    r")",
)
_RE_GENERIC_INDENT_KW = re.compile(
    r"^\s*(?:def|class|function|fn|func|struct|enum|impl|if|elif|else|for|while|switch|case|try|catch|except|finally|with|return|const|let|var|import|from|export)\b(?=.*(?:\(|:|=\{|\{|;|->|=))",
)
_RE_GENERIC_SINGLE_CODE = re.compile(
    r"(?:^\s*#include\s+[<\"][^>\"]+[>\"]|^\s*(?:pub\s+)?(?:fn|func)\s+[a-zA-Z_]\w*\s*\()",
    re.MULTILINE,
)


def _is_valid_alpha(tok: str) -> bool:
    m = _RE_NUM_UNIT.match(tok.strip())
    if not m:
        return False
    val = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "%":
        return 0.0 <= val <= 100.0
    if unit == "":
        return 0.0 <= val <= 1.0
    return False


def _is_rgb_color(s: str) -> bool:
    m = _RE_RGB_CALL.match(s)
    if not m:
        return False
    body = m.group(1).strip()
    alpha_tok: Optional[str] = None
    if "/" in body:
        parts_slash = body.split("/")
        if len(parts_slash) != 2:
            return False
        body, alpha_tok = parts_slash[0].strip(), parts_slash[1].strip()
        channels = body.split()
    elif "," in body:
        channels = [c.strip() for c in body.split(",")]
        if len(channels) == 4:
            alpha_tok = channels.pop()
    else:
        channels = body.split()
    if len(channels) != 3:
        return False
    if alpha_tok is not None and not _is_valid_alpha(alpha_tok):
        return False
    for ch in channels:
        mc = _RE_NUM_UNIT.match(ch)
        if not mc:
            return False
        val = float(mc.group(1))
        unit = (mc.group(2) or "").lower()
        if unit == "%":
            if not (0.0 <= val <= 100.0):
                return False
        elif unit == "":
            if not (0.0 <= val <= 255.0):
                return False
        else:
            return False
    return True


def _is_hsl_color(s: str) -> bool:
    m = _RE_HSL_CALL.match(s)
    if not m:
        return False
    body = m.group(1).strip()
    alpha_tok: Optional[str] = None
    if "/" in body:
        parts_slash = body.split("/")
        if len(parts_slash) != 2:
            return False
        body, alpha_tok = parts_slash[0].strip(), parts_slash[1].strip()
        channels = body.split()
    elif "," in body:
        channels = [c.strip() for c in body.split(",")]
        if len(channels) == 4:
            alpha_tok = channels.pop()
    else:
        channels = body.split()
    if len(channels) != 3:
        return False
    if alpha_tok is not None and not _is_valid_alpha(alpha_tok):
        return False
    mh = _RE_NUM_UNIT.match(channels[0])
    ms = _RE_NUM_UNIT.match(channels[1])
    ml = _RE_NUM_UNIT.match(channels[2])
    if not (mh and ms and ml):
        return False
    h_unit = (mh.group(2) or "").lower()
    if h_unit not in ("", "deg", "rad", "grad", "turn"):
        return False
    for comp in (ms, ml):
        if (comp.group(2) or "") != "%":
            return False
        val = float(comp.group(1))
        if not (0.0 <= val <= 100.0):
            return False
    return True


def _is_color_text(s: str) -> bool:
    if _RE_HEX_COLOR.match(s):
        return True
    low = s.lower()
    if low.startswith(("rgb(", "rgba(")):
        return _is_rgb_color(s)
    if low.startswith(("hsl(", "hsla(")):
        return _is_hsl_color(s)
    return False


def _is_json_code(s: str) -> bool:
    if not ((s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]"))):
        return False
    try:
        parsed = json.loads(s)
    except Exception:
        return False
    if isinstance(parsed, dict):
        return True
    if isinstance(parsed, list):
        return any(isinstance(el, (dict, list)) for el in parsed) or len(parsed) >= 2
    return False


def _is_sql_code(s: str) -> bool:
    """Doğal dil cümlelerini dışlayarak güçlü SQL sorgusu sinyali arar."""
    lines = [ln for ln in s.splitlines() if ln.strip()]
    if lines and sum(1 for ln in lines if _RE_BULLET_LINE.match(ln)) >= max(1, len(lines) // 2):
        return False
    if _RE_SQL_DML_DDL.search(s):
        return True
    m = _RE_SQL_SELECT.search(s)
    if not m:
        return False
    kw_sel, cols, kw_from, tbl = m.group(1), m.group(2), m.group(3), m.group(4)
    tbl_clean = tbl.strip('"`[]').split(".")[-1].lower()
    if tbl_clean in _SQL_PROSE_ARTICLES:
        return False
    if kw_sel == "SELECT" and kw_from == "FROM":
        return True
    if _RE_SQL_EXTRA_CLAUSE.search(s) and len(cols.split()) <= 16:
        return True
    return False


def _looks_like_generic_code(s: str) -> bool:
    """Dil-bağımsız kod blokları için güçlü sözdizimi sinyalleri (doğal dili reddeder)."""
    lines = [ln for ln in s.splitlines() if ln.strip()]
    if not lines:
        return False
    bullet_cnt = sum(1 for ln in lines if _RE_BULLET_LINE.match(ln))
    has_middle_dot = " · " in s

    # 1. C/C++/Rust/Go önişlemci veya fonksiyon tanımları
    if _RE_GENERIC_SINGLE_CODE.search(s):
        return True

    # 2. Dengeli { } bloğu + kod başlığı veya blok içi noktalı virgüllü kod satırı
    open_b = s.count("{")
    if open_b >= 1 and open_b == s.count("}"):
        if _RE_GENERIC_BRACE_PREFIX.search(s):
            return True
        if any(_RE_CODE_SEMI_LINE.match(ln) for ln in lines):
            return True

    # Doğal dil madde listeleri veya '·' içeren metinler bundan sonra kod sayılmaz
    if bullet_cnt >= max(1, len(lines) // 2) or has_middle_dot:
        return False

    # 3. Satır sonu ';' ile gerçek kod deyimleri
    semi_code_lines = [ln for ln in lines if not _RE_BULLET_LINE.match(ln) and _RE_CODE_SEMI_LINE.match(ln)]
    if len(semi_code_lines) >= 2:
        return True
    if len(semi_code_lines) == 1 and (len(lines) == 1 or any(ln.startswith(("  ", "\t")) for ln in lines)):
        return True

    # 4. Girinti + kod anahtar kelimesi (çok satırlı blok)
    if len(lines) >= 2 and any(ln.startswith(("  ", "\t")) for ln in lines):
        if any(_RE_GENERIC_INDENT_KW.match(ln) for ln in lines):
            return True

    return False


def detect_kind_and_lang(text: str) -> Tuple[str, str]:
    """Metin içeriğine göre (kind, lang) ikilisi döndürür."""
    s = str(text or "").strip()
    if not s:
        return "text", ""
    if _is_color_text(s):
        return "hex", ""
    if "\n" not in s and _RE_URL.match(s):
        return "url", ""
    if _is_json_code(s):
        return "code", "JSON"
    if _RE_HTML_TAG.search(s) or _RE_HTML_PAIR.search(s):
        return "code", "HTML"
    if _is_sql_code(s):
        return "code", "SQL"
    if _RE_CSHARP.search(s):
        return "code", "C#"
    if _RE_PYTHON.search(s):
        return "code", "Python"
    if _RE_JSTS.search(s):
        return "code", "JS/TS"
    if _RE_CSS_BLOCK.search(s) or _RE_CSS_DECL.search(s):
        return "code", "CSS"
    if _RE_SHELL.search(s):
        return "code", "Shell"
    if _looks_like_generic_code(s):
        return "code", ""
    return "text", ""


def detect_kind(text: str) -> str:
    """Metin içeriğine göre tür tespiti: 'url', 'hex', 'code', 'text'."""
    return detect_kind_and_lang(text)[0]


def detect_code_lang(text: str) -> str:
    """Kod metni için basit dil tahmini: CSS, JSON, Python, JS/TS, HTML, SQL, Shell, C# veya ''."""
    kind, lang = detect_kind_and_lang(text)
    return lang if kind == "code" else ""


def fmt_clip_age(added: float, now: Optional[float] = None) -> str:
    """Türkçe sade zaman damgası: 'az önce', '2 dk önce', '1 sa önce', 'Dün'."""
    now = time.time() if now is None else now
    diff = max(0.0, now - float(added))
    if diff < 60:
        return "az önce"
    if diff < 3600:
        return f"{int(diff // 60)} dk önce"
    if diff < 86400:
        return f"{int(diff // 3600)} sa önce"
    days = int(diff // 86400)
    return "Dün" if days == 1 else f"{days} gün önce"


# --- Önbellek Yolları & Görsel Depolama ----------------------------------------------------

def get_image_cache_dir() -> Path:
    """Görsel önbellek dizini: üretimde %LOCALAPPDATA%\\Serit\\clip-images."""
    env_dir = os.environ.get("SERIT_CLIP_IMAGES_DIR")
    if env_dir:
        return Path(env_dir)
    if logpath.is_running_under_test():
        return Path(tempfile.gettempdir()) / "serit-test-clip-images"
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Serit" / IMAGE_CACHE_SUBDIR
    return Path.home() / "AppData" / "Local" / "Serit" / IMAGE_CACHE_SUBDIR


def _hash_qimage(image: QImage) -> Tuple[str, int, int]:
    """QImage için kararlı SHA-256 özeti ve (genişlik, yükseklik) döndürür."""
    conv = image.convertToFormat(QImage.Format.Format_RGBA8888)
    w = int(conv.width())
    h = int(conv.height())
    bpl = int(conv.bytesPerLine())
    expected_row = w * 4
    ptr = conv.constBits()
    raw = ptr.tobytes() if hasattr(ptr, "tobytes") else bytes(ptr)
    hasher = hashlib.sha256()
    hasher.update(f"{w}x{h}:".encode("ascii"))
    if bpl == expected_row:
        hasher.update(raw[: expected_row * h])
    else:
        for row in range(h):
            start = row * bpl
            hasher.update(raw[start : start + expected_row])
    return hasher.hexdigest()[:32], w, h


def _save_image_to_cache(image: QImage, cache_dir: Path) -> Tuple[str, str, int, int]:
    """Görseli <cache_dir>/<hash>.png olarak kaydeder; aynı hash zaten varsa yeniden yazmaz."""
    digest, w, h = _hash_qimage(image)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{digest}.png"
    if not target.exists():
        tmp = cache_dir / f"{digest}.{os.getpid()}.{threading.get_ident()}.tmp.png"
        ok = image.save(str(tmp), "PNG")
        if not ok or not tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise OSError(f"Görsel PNG olarak kaydedilemedi: {target}")
        if not target.exists():
            os.replace(tmp, target)
        else:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return str(target), digest, w, h


_CLIPBOARD_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="SeritClipboardSave",
)
_IMAGE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="SeritClipImage",
)
_STORES: weakref.WeakSet[ClipboardStore] = weakref.WeakSet()

# Modül düzeyi bastırma bayrağı: pano_yapistir tarafından yapılan kopyalar monitöre takılmasın.
_GLOBAL_SUPPRESS_LOCK = threading.Lock()
_GLOBAL_SUPPRESS_UNTIL: float = 0.0
_GLOBAL_SUPPRESS_TEXT: Optional[str] = None
_GLOBAL_SUPPRESS_IMAGE_HASH: Optional[str] = None


def suppress_next_capture(
    *,
    text: Optional[str] = None,
    image_hash: Optional[str] = None,
    ttl_s: float = 2.0,
) -> None:
    """Bir sonraki pano değişiminin geçmişe eklenmesini geçici olarak bastırır."""
    global _GLOBAL_SUPPRESS_UNTIL, _GLOBAL_SUPPRESS_TEXT, _GLOBAL_SUPPRESS_IMAGE_HASH
    with _GLOBAL_SUPPRESS_LOCK:
        _GLOBAL_SUPPRESS_UNTIL = time.monotonic() + max(0.1, float(ttl_s))
        _GLOBAL_SUPPRESS_TEXT = text
        _GLOBAL_SUPPRESS_IMAGE_HASH = image_hash


def _consume_global_suppression(
    *,
    text: Optional[str] = None,
    image_hash: Optional[str] = None,
) -> bool:
    global _GLOBAL_SUPPRESS_UNTIL, _GLOBAL_SUPPRESS_TEXT, _GLOBAL_SUPPRESS_IMAGE_HASH
    with _GLOBAL_SUPPRESS_LOCK:
        if _GLOBAL_SUPPRESS_UNTIL <= 0.0:
            return False
        now = time.monotonic()
        until = _GLOBAL_SUPPRESS_UNTIL
        exp_text = _GLOBAL_SUPPRESS_TEXT
        exp_hash = _GLOBAL_SUPPRESS_IMAGE_HASH
        if now > until:
            _GLOBAL_SUPPRESS_UNTIL = 0.0
            _GLOBAL_SUPPRESS_TEXT = None
            _GLOBAL_SUPPRESS_IMAGE_HASH = None
            return False
        matched = False
        if exp_text is None and exp_hash is None:
            matched = True
        elif exp_text is not None and text == exp_text:
            matched = True
        elif exp_hash is not None and (image_hash is None or image_hash == exp_hash):
            matched = True
        if matched:
            _GLOBAL_SUPPRESS_UNTIL = 0.0
            _GLOBAL_SUPPRESS_TEXT = None
            _GLOBAL_SUPPRESS_IMAGE_HASH = None
        return matched


def _real_ui_allowed() -> bool:
    """Canlı etki koruması: testlerde pano yazılmaz/okunmaz."""
    if os.environ.get("SERIT_ALLOW_REAL_UI") == "1":
        return True
    return not logpath.is_running_under_test()


def _is_sync_mode() -> bool:
    sync_env = os.environ.get("SERIT_CLIPBOARD_SYNC")
    if sync_env is not None:
        return sync_env == "1"
    if os.environ.get("SERIT_TEST") == "1":
        return True
    try:
        if logpath.is_running_under_test():
            return True
    except Exception:
        pass
    return False


def flush_clipboard(timeout: float = 2.0) -> None:
    """Flush pending clipboard writes for all stores."""
    for store in list(_STORES):
        try:
            store.flush(timeout=timeout)
        except Exception:
            pass


atexit.register(flush_clipboard)


def _normalize_item(raw: Any) -> Optional[Dict[str, Any]]:
    """Eski/yeni JSON pano kaydını ortak sözleşme alanlarıyla normalleştirir."""
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "text").lower()
    if kind not in ("text", "url", "hex", "code", "image"):
        kind = "text"
    text = str(raw.get("text") or "")
    image_path = str(raw.get("image_path") or "")
    try:
        image_w = max(0, int(raw.get("image_w") or 0))
    except (TypeError, ValueError):
        image_w = 0
    try:
        image_h = max(0, int(raw.get("image_h") or 0))
    except (TypeError, ValueError):
        image_h = 0
    preview = str(raw.get("preview") or "")
    if not preview:
        if kind == "image" and image_w > 0 and image_h > 0:
            preview = f"Görsel ({image_w}×{image_h})"
        else:
            preview = text.strip()[:PREVIEW_LEN].replace("\r\n", " ").replace("\n", " ")
    try:
        added = float(raw.get("added") or time.time())
    except (TypeError, ValueError):
        added = time.time()
    lang = str(raw.get("lang") or "")
    # Eski gevşek kuraldan yanlış "code" (lang="") olarak kaydedilmiş düz metinleri onar.
    if kind == "code" and not lang and text.strip():
        det_kind, det_lang = detect_kind_and_lang(text.strip())
        if det_kind != "code":
            kind = det_kind
            lang = ""
        elif det_lang:
            lang = det_lang
    entry: Dict[str, Any] = dict(raw)
    entry.update({
        "text": text,
        "preview": preview,
        "kind": kind,
        "added": added,
        "pinned": bool(raw.get("pinned", False)),
        "source": str(raw.get("source") or "clipboard"),
        "source_app": str(raw.get("source_app") or ""),
        "lang": lang,
        "image_path": image_path,
        "image_w": image_w,
        "image_h": image_h,
    })
    return entry


def normalize_max_items(value: Any, default: int = MAX_CLIPS) -> int:
    """Kapasite değerini güvenli tam sayıya çevirir."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(2000, num))


class ClipboardStore:
    """Pano geçmişi veri deposu: Kilitli, atomik JSON kayıt + görsel önbellek yönetimi."""

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        max_items: Optional[int] = None,
        image_cache_dir: Optional[Path | str] = None,
    ) -> None:
        self._explicit_path = path is not None
        self._path = Path(path) if path is not None else logpath.get_cache_file(CLIPBOARD_FILE_NAME)
        if image_cache_dir is not None:
            self._image_cache_dir = Path(image_cache_dir)
        elif self._explicit_path:
            self._image_cache_dir = self._path.parent / IMAGE_CACHE_SUBDIR
        else:
            self._image_cache_dir = get_image_cache_dir()
        self._max_items: int = normalize_max_items(max_items, MAX_CLIPS)
        self._paused: bool = False
        self._lock = threading.RLock()
        self._items: List[Dict[str, Any]] = []
        self._save_lock = threading.Lock()
        self._pending_items: Optional[List[Dict[str, Any]]] = None
        self._saving: bool = False
        _STORES.add(self)
        self._load()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def image_cache_dir(self) -> Path:
        return self._image_cache_dir

    @property
    def max_items(self) -> int:
        with self._lock:
            return self._max_items

    def set_max_items(self, limit: int) -> None:
        """Geçmiş kapasitesini günceller; fazla iğnesiz öğeleri kırpar (iğneliler kalır)."""
        new_limit = normalize_max_items(limit, MAX_CLIPS)
        with self._lock:
            self._max_items = new_limit
            removed = self._trim_to_capacity_locked()
            if removed:
                self._cleanup_removed_images_locked(removed)
                try:
                    self._save()
                except Exception:
                    pass

    def set_paused(self, paused: bool) -> None:
        """Duraklat modunu açar veya kapatır."""
        with self._lock:
            self._paused = bool(paused)

    def is_paused(self) -> bool:
        """Pano kaydı duraklatılmış mı?"""
        with self._lock:
            return self._paused

    def _is_inside_cache_dir(self, file_path: Path) -> bool:
        try:
            resolved_file = file_path.resolve()
            resolved_dir = self._image_cache_dir.resolve()
            return resolved_file.parent == resolved_dir or resolved_dir in resolved_file.parents
        except Exception:
            return False

    def _cleanup_removed_images_locked(self, removed: List[Dict[str, Any]]) -> None:
        """Kaldırılan öğelerin önbellekteki görsel dosyalarını artık referansı yoksa siler."""
        if not removed:
            return
        active_paths = {
            str(it.get("image_path") or "")
            for it in self._items
            if it.get("image_path")
        }
        for item in removed:
            img_path_str = str(item.get("image_path") or "")
            if not img_path_str or img_path_str in active_paths:
                continue
            p = Path(img_path_str)
            if self._is_inside_cache_dir(p):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    def _trim_to_capacity_locked(self) -> List[Dict[str, Any]]:
        """Kapasite üstündeki en eski iğnesiz öğeleri çıkarır; iğnelilere ASLA dokunmaz."""
        removed: List[Dict[str, Any]] = []
        while len(self._items) > self._max_items:
            eviction_idx = next(
                (
                    idx
                    for idx in range(len(self._items) - 1, -1, -1)
                    if not self._items[idx].get("pinned", False)
                ),
                None,
            )
            if eviction_idx is None:
                break
            removed.append(self._items.pop(eviction_idx))
        return removed

    def _load(self) -> None:
        with self._lock:
            if not self._path.exists():
                self._items = []
                return
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                    loaded: List[Dict[str, Any]] = []
                    for entry in raw["items"]:
                        norm = _normalize_item(entry)
                        if norm is not None:
                            loaded.append(norm)
                    self._items = loaded
                    self._trim_to_capacity_locked()
                else:
                    self._items = []
            except Exception:
                self._items = []

    def _write_disk(self, items: List[Dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        payload = {"version": 2, "items": items}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    def _bg_save_loop(self) -> None:
        while True:
            with self._save_lock:
                items = self._pending_items
                self._pending_items = None
                if items is None:
                    self._saving = False
                    break
            try:
                self._write_disk(items)
            except Exception:
                pass

    def _save(self, sync: Optional[bool] = None) -> None:
        """Atomically persist items to disk (async in background or sync in test)."""
        if sync is None:
            sync = _is_sync_mode()

        with self._lock:
            items_copy = [dict(it) for it in self._items]

        if sync:
            self._write_disk(items_copy)
            return

        with self._save_lock:
            self._pending_items = items_copy
            if not self._saving:
                self._saving = True
                _CLIPBOARD_EXECUTOR.submit(self._bg_save_loop)

    def flush(self, timeout: float = 2.0) -> None:
        """Wait until any pending background write has finished."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._save_lock:
                if not self._saving and self._pending_items is None:
                    return
            time.sleep(0.005)

    def add_text(
        self,
        text: str,
        source: str = "clipboard",
        *,
        source_app: str = "",
    ) -> bool:
        """Yeni kopyalanan metni ekle; aynı metin varsa başa taşı."""
        if not text or not isinstance(text, str):
            return False
        cleaned = text.strip()
        if not cleaned or len(text) > MAX_TEXT_LEN:
            return False

        with self._lock:
            if self._paused:
                return False
            # Varsa eskiyi kaldır (başa taşımak için) ve iğne durumunu koru
            existing = [it for it in self._items if it.get("kind") != "image" and it.get("text") == text]
            was_pinned = any(bool(it.get("pinned", False)) for it in existing)
            prev_app = next((str(it.get("source_app") or "") for it in existing if it.get("source_app")), "")
            self._items = [it for it in self._items if not (it.get("kind") != "image" and it.get("text") == text)]

            kind, lang = detect_kind_and_lang(cleaned)
            now = time.time()
            preview = cleaned[:PREVIEW_LEN].replace("\r\n", " ").replace("\n", " ")

            entry: Dict[str, Any] = {
                "text": text,
                "preview": preview,
                "kind": kind,
                "added": now,
                "pinned": was_pinned,
                "source": source,
                "source_app": str(source_app or prev_app or ""),
                "lang": lang,
                "image_path": "",
                "image_w": 0,
                "image_h": 0,
            }
            self._items.insert(0, entry)
            removed = self._trim_to_capacity_locked()
            self._cleanup_removed_images_locked(removed)
            try:
                self._save()
                return True
            except Exception:
                return False

    def add_image_record(
        self,
        image_path: str | Path,
        width: int,
        height: int,
        *,
        image_hash: str = "",
        source: str = "clipboard",
        source_app: str = "",
    ) -> bool:
        """Önbelleğe yazılmış görsel kaydını geçmişe ekler; aynı görsel varsa başa taşır."""
        path_str = str(image_path or "").strip()
        w = int(width or 0)
        h = int(height or 0)
        if not path_str or w <= 0 or h <= 0:
            return False

        with self._lock:
            if self._paused:
                return False
            norm_path = os.path.normcase(os.path.abspath(path_str))

            def _same_img(it: Dict[str, Any]) -> bool:
                if it.get("kind") != "image":
                    return False
                if image_hash and it.get("image_hash") == image_hash:
                    return True
                ip = str(it.get("image_path") or "")
                return bool(ip) and os.path.normcase(os.path.abspath(ip)) == norm_path

            existing = [it for it in self._items if _same_img(it)]
            was_pinned = any(bool(it.get("pinned", False)) for it in existing)
            prev_app = next((str(it.get("source_app") or "") for it in existing if it.get("source_app")), "")
            self._items = [it for it in self._items if not _same_img(it)]

            entry: Dict[str, Any] = {
                "text": "",
                "preview": f"Görsel ({w}×{h})",
                "kind": "image",
                "added": time.time(),
                "pinned": was_pinned,
                "source": source,
                "source_app": str(source_app or prev_app or ""),
                "lang": "",
                "image_path": path_str,
                "image_w": w,
                "image_h": h,
                "image_hash": str(image_hash or ""),
            }
            self._items.insert(0, entry)
            removed = self._trim_to_capacity_locked()
            self._cleanup_removed_images_locked(removed)
            try:
                self._save()
                return True
            except Exception:
                return False

    def add_image(
        self,
        image: QImage,
        source: str = "clipboard",
        *,
        source_app: str = "",
    ) -> bool:
        """QImage nesnesini önbelleğe PNG olarak kaydedip geçmişe ekler."""
        if not isinstance(image, QImage) or image.isNull() or image.width() <= 0 or image.height() <= 0:
            return False
        if self.is_paused():
            return False
        try:
            target, digest, w, h = _save_image_to_cache(image, self._image_cache_dir)
        except Exception:
            return False
        return self.add_image_record(
            target,
            w,
            h,
            image_hash=digest,
            source=source,
            source_app=source_app,
        )

    def remove_at(self, idx: int) -> bool:
        """Belirtilen indisteki öğeyi sil (varsa önbellek görselini de temizler)."""
        with self._lock:
            if 0 <= idx < len(self._items):
                removed = self._items.pop(idx)
                self._cleanup_removed_images_locked([removed])
                try:
                    self._save()
                    return True
                except Exception:
                    return False
            return False

    def remove(self, idx: int) -> bool:
        """remove_at için ortak sözleşme takma adı."""
        return self.remove_at(idx)

    def clear(self) -> bool:
        """Tüm iğnesiz öğeleri temizle; iğneliler kalır, düşen görseller silinir."""
        with self._lock:
            removed = [it for it in self._items if not it.get("pinned")]
            self._items = [it for it in self._items if it.get("pinned")]
            self._cleanup_removed_images_locked(removed)
            try:
                self._save()
                return True
            except Exception:
                return False

    def toggle_pin(self, idx: int) -> bool:
        """İğne durumunu tersine çevir."""
        with self._lock:
            if 0 <= idx < len(self._items):
                self._items[idx]["pinned"] = not self._items[idx].get("pinned", False)
                try:
                    self._save()
                    return True
                except Exception:
                    return False
            return False

    def items(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._items)

    def fast_count(self) -> int:
        """O(1) non-blocking item count for paint/tooltip hot paths."""
        return len(self._items)

    def get_text(self, idx: int) -> Optional[str]:
        with self._lock:
            if 0 <= idx < len(self._items):
                return self._items[idx].get("text")
            return None


class ClipboardMonitor(QObject):
    """Sistem panosunu (Ctrl+C) dinler ve ClipboardStore'a yazar."""

    changed = Signal()
    _SUPPRESS_TTL_S: float = 1.5

    def __init__(self, store: Optional[ClipboardStore] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.store = store or ClipboardStore()
        self._enabled: bool = True
        self._exclude_password_managers: bool = True
        self._excluded_apps: Set[str] = set()
        self._suppress_next = False
        self._suppress_text: Optional[str] = None
        self._suppress_image_hash: Optional[str] = None
        self._suppress_until: float = 0.0
        self._connected = False
        self._pending_image_futures: List[concurrent.futures.Future[Any]] = []
        self._img_lock = threading.Lock()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def is_enabled(self) -> bool:
        return self._enabled

    def set_paused(self, paused: bool) -> None:
        self.store.set_paused(bool(paused))

    def is_paused(self) -> bool:
        return self.store.is_paused()

    def set_exclude_password_managers(self, enabled: bool) -> None:
        self._exclude_password_managers = bool(enabled)

    def set_excluded_apps(self, raw: Any) -> None:
        self._excluded_apps = parse_excluded_apps(raw)

    def apply_settings(self, cfg: Optional[Dict[str, Any]]) -> None:
        """Ayarlar sözlüğünden tüm pano politikalarını canlı uygular."""
        if not isinstance(cfg, dict):
            return
        self.set_enabled(bool(cfg.get("clipboard_enabled", True)))
        self.set_paused(bool(cfg.get("clipboard_paused", False)))
        self.set_exclude_password_managers(bool(cfg.get("clipboard_exclude_password_managers", True)))
        self.set_excluded_apps(cfg.get("clipboard_excluded_apps", ""))
        if "clipboard_max_items" in cfg:
            self.store.set_max_items(normalize_max_items(cfg.get("clipboard_max_items"), MAX_CLIPS))

    def suppress_next(
        self,
        *,
        text: Optional[str] = None,
        image_hash: Optional[str] = None,
        ttl_s: Optional[float] = None,
    ) -> None:
        """Bir sonraki pano değişimini kendi kopyamız olarak işaretleyip bastırır."""
        ttl = self._SUPPRESS_TTL_S if ttl_s is None else max(0.1, float(ttl_s))
        self._suppress_next = True
        self._suppress_text = text
        self._suppress_image_hash = image_hash
        self._suppress_until = time.monotonic() + ttl

    def _clear_suppression(self) -> None:
        self._suppress_next = False
        self._suppress_text = None
        self._suppress_image_hash = None
        self._suppress_until = 0.0

    def _check_suppression(self, *, text: Optional[str] = None, image_hash: Optional[str] = None) -> bool:
        if _consume_global_suppression(text=text, image_hash=image_hash):
            self._clear_suppression()
            return True
        if not self._suppress_next:
            return False
        exp_text = self._suppress_text
        exp_hash = self._suppress_image_hash
        until = self._suppress_until
        self._clear_suppression()
        if time.monotonic() > until:
            return False
        if exp_text is None and exp_hash is None:
            return True
        if exp_text is not None and text == exp_text:
            return True
        if exp_hash is not None and (image_hash is None or image_hash == exp_hash):
            return True
        return False

    def start(self) -> None:
        """Pano dinleyicisini başlat."""
        if self._connected:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        clip = QGuiApplication.clipboard()
        if clip is not None:
            clip.dataChanged.connect(self._on_data_changed)
            self._connected = True

    def stop(self) -> None:
        if not self._connected:
            return
        clip = QGuiApplication.clipboard()
        if clip is not None:
            try:
                clip.dataChanged.disconnect(self._on_data_changed)
            except Exception:
                pass
        self._connected = False

    def flush_images(self, timeout: float = 5.0) -> None:
        """Arka planda çalışan görsel kaydetme işlerinin tamamlanmasını bekler."""
        with self._img_lock:
            futs = list(self._pending_image_futures)
        if futs:
            concurrent.futures.wait(futs, timeout=timeout)

    def _save_image_worker(self, img: QImage, source_app: str) -> None:
        try:
            target, digest, w, h = _save_image_to_cache(img, self.store.image_cache_dir)
            if self._check_suppression(image_hash=digest):
                return
            if self.store.add_image_record(target, w, h, image_hash=digest, source_app=source_app):
                self.changed.emit()
        except Exception:
            pass

    def _handle_image_capture(self, image: QImage, source_app: str) -> None:
        if image.isNull() or image.width() <= 0 or image.height() <= 0:
            return
        if self._suppress_next and self._suppress_text is None and self._suppress_image_hash is None:
            if time.monotonic() <= self._suppress_until:
                self._clear_suppression()
                return
        if _consume_global_suppression(text=None, image_hash=None):
            self._clear_suppression()
            return
        img_copy = image.copy()
        if _is_sync_mode():
            self._save_image_worker(img_copy, source_app)
            return
        fut = _IMAGE_EXECUTOR.submit(self._save_image_worker, img_copy, source_app)
        with self._img_lock:
            self._pending_image_futures = [f for f in self._pending_image_futures if not f.done()]
            self._pending_image_futures.append(fut)

    def _on_data_changed(self) -> None:
        if not _real_ui_allowed():
            return
        if not self._enabled or self.store.is_paused():
            return
        clip = QGuiApplication.clipboard()
        if clip is None:
            return
        # 1. Windows gizlilik bayrakları (şifre yöneticileri, 2FA, hassas alanlar).
        if _clipboard_is_private():
            if self._suppress_next and time.monotonic() > self._suppress_until:
                self._clear_suppression()
            return
        # 2. Kaynak uygulama tespiti + parola yöneticisi / kullanıcı dışlama listesi.
        source_exe, source_app = get_clipboard_source_app()
        if source_exe and is_app_excluded(
            source_exe,
            exclude_password_managers=self._exclude_password_managers,
            custom_excluded=self._excluded_apps,
        ):
            if self._suppress_next and time.monotonic() > self._suppress_until:
                self._clear_suppression()
            return
        # 3. İçerik okuma: metin veya görsel.
        text = clip.text()
        if text and text.strip():
            if self._check_suppression(text=text):
                return
            if self.store.add_text(text, source_app=source_app):
                self.changed.emit()
            return

        mime = clip.mimeData()
        if mime is not None and mime.hasImage():
            qimg = clip.image()
            if isinstance(qimg, QImage) and not qimg.isNull():
                self._handle_image_capture(qimg, source_app)

    def copy_to_system(self, text: str) -> bool:
        """Bir metni sistem panosuna geri yazar (kendi dinleyicisini susturarak)."""
        if not text:
            return False
        if not _real_ui_allowed():
            # Test modunda gerçek panoya dokunmadan başarılı say
            return True
        clip = QGuiApplication.clipboard()
        if clip is not None:
            self.suppress_next(text=text)
            clip.setText(text)
            return True
        return False

    def copy_image_to_system(self, image_path: str) -> bool:
        """Önbellekteki bir görseli sistem panosuna geri yazar (dinleyiciyi susturarak)."""
        if not image_path or not os.path.isfile(image_path):
            return False
        if not _real_ui_allowed():
            return True
        img = QImage(image_path)
        if img.isNull():
            return False
        clip = QGuiApplication.clipboard()
        if clip is not None:
            digest = Path(image_path).stem
            self.suppress_next(image_hash=digest)
            clip.setImage(img)
            return True
        return False
