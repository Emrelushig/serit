"""Şerit 2.0 — Windows sistem mikrofonu (WASAPI Capture Endpoint) durumu ve susturma.

SERIT_TEST=1 iken hiçbir gerçek COM/ses donanımına dokunmaz.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional


def _get_default_capture_endpoint():
    """Varsayılan ses giriş (mikrofon) IAudioEndpointVolume arayüzünü döner."""
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    try:
        from pycaw.constants import EDataFlow, ERole
        e_capture = int(EDataFlow.eCapture.value)
        e_console = int(ERole.eConsole.value)
    except Exception:
        e_capture = 1  # eCapture
        e_console = 0  # eConsole

    enumerator = AudioUtilities.GetDeviceEnumerator()
    dev = enumerator.GetDefaultAudioEndpoint(e_capture, e_console)
    iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return iface.QueryInterface(IAudioEndpointVolume)


def get_mic_state(endpoint=None) -> Dict[str, Any]:
    """Aktif mikrofon durumunu döner: {'available': bool, 'muted': bool, 'level': int}."""
    if endpoint is None and (sys.platform != "win32" or os.environ.get("SERIT_TEST") == "1"):
        return {"available": False, "muted": False, "level": 0}
    try:
        ep = endpoint if endpoint is not None else _get_default_capture_endpoint()
        if ep is None:
            return {"available": False, "muted": False, "level": 0}
        muted = bool(ep.GetMute())
        scalar = float(ep.GetMasterVolumeLevelScalar())
        level = max(0, min(100, int(round(scalar * 100.0))))
        return {"available": True, "muted": muted, "level": level}
    except Exception:
        return {"available": False, "muted": False, "level": 0}


def set_mic_mute(muted: bool, endpoint=None) -> Optional[bool]:
    """Varsayılan mikrofonun susturma durumunu ayarlar. Başarısız veya testteyse None döner."""
    if endpoint is None and (sys.platform != "win32" or os.environ.get("SERIT_TEST") == "1"):
        return None
    try:
        ep = endpoint if endpoint is not None else _get_default_capture_endpoint()
        if ep is None:
            return None
        target = bool(muted)
        ep.SetMute(1 if target else 0, None)
        return target
    except Exception:
        return None


def toggle_mic_mute(endpoint=None) -> Optional[bool]:
    """Varsayılan mikrofonu tersine çevirir ve yeni muted durumunu döner."""
    st = get_mic_state(endpoint=endpoint)
    if not st.get("available"):
        return None
    return set_mic_mute(not bool(st.get("muted")), endpoint=endpoint)
