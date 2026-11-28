"""Şerit 2.0 — Windows 11 Sanal Masaüstleri (Workspaces) okuyucu ve geçişi.

Registry'deki VirtualDesktops GUID dizisinden sıfır maliyetle masaüstü sayısı ve
aktif indeksi çözümler; Ctrl+Win+Sol/Sağ ile masaüstleri arasında geçiş yapar.
"""

from __future__ import annotations

import os
import sys
import uuid
from typing import Any, Dict, List, Optional

_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"


def parse_desktop_registry(ids_blob: Optional[bytes], current_blob: Optional[bytes]) -> Dict[str, Any]:
    """16-byte GUID dizilerinden sanal masaüstü listesi ve aktif indeksi ayrıştırır."""
    ids: List[str] = []
    if isinstance(ids_blob, (bytes, bytearray)) and len(ids_blob) >= 16:
        usable = len(ids_blob) - (len(ids_blob) % 16)
        for off in range(0, usable, 16):
            chunk = bytes(ids_blob[off : off + 16])
            try:
                ids.append(str(uuid.UUID(bytes_le=chunk)))
            except Exception:
                ids.append(chunk.hex())

    current_id = ""
    if isinstance(current_blob, (bytes, bytearray)) and len(current_blob) >= 16:
        cur_chunk = bytes(current_blob[:16])
        try:
            current_id = str(uuid.UUID(bytes_le=cur_chunk))
        except Exception:
            current_id = cur_chunk.hex()

    if not ids:
        ids = [current_id or "default"]
        return {"count": 1, "current": 0, "ids": ids}

    current_idx = 0
    if current_id and current_id in ids:
        current_idx = ids.index(current_id)

    return {"count": len(ids), "current": current_idx, "ids": ids}


def get_workspaces() -> Dict[str, Any]:
    """Windows sanal masaüstü bilgisini döner: {'count': int, 'current': int, 'ids': List[str]}."""
    if sys.platform != "win32" or os.environ.get("SERIT_TEST") == "1":
        return {"count": 1, "current": 0, "ids": ["default"]}
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH) as key:
            try:
                ids_blob, _ = winreg.QueryValueEx(key, "VirtualDesktopIDs")
            except FileNotFoundError:
                ids_blob = b""
            try:
                cur_blob, _ = winreg.QueryValueEx(key, "CurrentVirtualDesktop")
            except FileNotFoundError:
                cur_blob = b""
        return parse_desktop_registry(ids_blob, cur_blob)
    except Exception:
        return {"count": 1, "current": 0, "ids": ["default"]}


def switch_workspace(delta: int) -> bool:
    """Sanal masaüstünü +1 (sağa) veya -1 (sola) kaydırır (Ctrl+Win+Ok)."""
    if sys.platform != "win32" or os.environ.get("SERIT_TEST") == "1":
        return False
    step = int(delta or 0)
    if step == 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        VK_CONTROL = 0x11
        VK_LWIN = 0x5B
        VK_LEFT = 0x25
        VK_RIGHT = 0x27
        KEYEVENTF_KEYUP = 0x0002
        arrow = VK_RIGHT if step > 0 else VK_LEFT
        for _ in range(abs(step)):
            user32.keybd_event(VK_CONTROL, 0, 0, 0)
            user32.keybd_event(VK_LWIN, 0, 0, 0)
            try:
                user32.keybd_event(arrow, 0, 0, 0)
                user32.keybd_event(arrow, 0, KEYEVENTF_KEYUP, 0)
            finally:
                user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
                user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def switch_to_workspace(target_index: int, current_index: Optional[int] = None) -> bool:
    """Hedef sanal masaüstü indeksine (0-tabanlı) geçer."""
    cur = int(current_index) if current_index is not None else int(get_workspaces().get("current", 0))
    diff = int(target_index) - cur
    if diff == 0:
        return False
    return switch_workspace(diff)
