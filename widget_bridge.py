"""
widget_bridge.py - Şerit Dock & Masaüstü Widget Ekosistemi Yerel IPC Köprüsü.

QLocalServer ve QLocalSocket tabanlı ultra-hafif yerel IPC mimarisi:
- Dış ağa kapalı, port dinlemez (Windows Local Named Pipe: \\\\.\\pipe\\serit_widget_bus).
- Rölantide 0 CPU, event-driven (Qt sinyal-yuva mekanizması).
- Şerit Dock (Server) -> Masaüstü Widget'ları (Client): Luma/kontrast, hava durumu, döviz, Hermes durumu.
- Masaüstü Widget'ları -> Şerit Dock: Yenileme istekleri, eylemler.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import time
from typing import Any, Callable, Dict, List, Optional, Union

from PySide6.QtCore import QByteArray, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

MAX_BUFFER_BYTES: int = 4 * 1024 * 1024  # 4 MB per-client framing buffer limit


def _json_default(obj: Any) -> Any:
    """Serialize non-JSON types (datetime/date/Path/set) cleanly for IPC wire packets."""
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (set, frozenset)):
        return list(obj)
    return str(obj)


def _encode_packet(msg_type: str, data: Any) -> bytes:
    """Encode a unified NDJSON IPC envelope safe for datetime/date/Path payloads."""
    packet = {
        "type": msg_type,
        "data": data,
        "msg_type": msg_type,
        "payload": data,
        "ts": time.time(),
    }
    return (json.dumps(packet, ensure_ascii=False, default=_json_default) + "\n").encode("utf-8")


def _parse_envelope(line: str) -> Optional[tuple[str, dict]]:
    """Parse and validate an incoming JSON IPC line into (msg_type, payload_dict)."""
    parsed = json.loads(line)
    if not isinstance(parsed, dict):
        return None
    msg_type = str(parsed.get("type") or parsed.get("msg_type") or "unknown")
    raw_payload = parsed.get("data") if "data" in parsed else parsed.get("payload", {})
    if raw_payload is None:
        payload: dict = {}
    elif isinstance(raw_payload, dict):
        payload = raw_payload
    else:
        payload = {"value": raw_payload}
    return msg_type, payload

def _normalize_pipe_name(name: str) -> str:
    """Windows Named Pipe yolunu QLocalServer/QLocalSocket adıyla uyumlu hale getirir."""
    for prefix in (r"\\.\pipe", "//./pipe", r"\.\pipe", "/pipe/"):
        if name.startswith(prefix):
            return name[len(prefix):].lstrip(r"\//")
    return name


normalize_pipe_name = _normalize_pipe_name


DEFAULT_BUS_NAME: str = "serit_widget_bus"


class WidgetBridgeServer(QObject):
    """Şerit Dock tarafında çalışan yerel IPC sunucusu."""

    client_connected = Signal(str)
    client_disconnected = Signal(str)
    message_received = Signal(str, dict)  # msg_type, payload

    MAX_BUFFER_BYTES = MAX_BUFFER_BYTES

    def __init__(
        self,
        server_name: str = DEFAULT_BUS_NAME,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.server_name = _normalize_pipe_name(server_name)
        self._server = QLocalServer(self)
        try:
            self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        except Exception:
            pass
        self._server.newConnection.connect(self._on_new_connection)
        self._clients: List[QLocalSocket] = []
        self._client_buffers: Dict[QLocalSocket, QByteArray] = {}
        self._client_ids: Dict[QLocalSocket, str] = {}
        self._client_seq: int = 0
        self._state_snapshot: Dict[str, Any] = {}
        self._is_listening: bool = False

    def start(self) -> bool:
        """Sunucuyu dinlemeye başlatır; bayat pipe varsa temizler."""
        if self._is_listening:
            return True

        # Eski kapanmamış artık soket adını kaldır
        QLocalServer.removeServer(self.server_name)

        ok = self._server.listen(self.server_name)
        self._is_listening = bool(ok)
        return self._is_listening

    def is_listening(self) -> bool:
        return self._is_listening

    def client_count(self) -> int:
        return len(self._clients)

    def update_snapshot(self, key: str, data: Any, broadcast: bool = True) -> None:
        """Ortak durum önbelleğini günceller ve isteğe bağlı olarak tüm istemcilere yayar."""
        self._state_snapshot[key] = data
        if broadcast and self._is_listening:
            self.broadcast(key, data)

    def get_snapshot(self) -> Dict[str, Any]:
        return dict(self._state_snapshot)

    def broadcast(self, msg_type: str, data: Any) -> int:
        """Tüm bağlı istemcilere JSON paketi gönderir; iletilen istemci sayısını döner."""
        if not self._clients:
            return 0

        raw_bytes = _encode_packet(msg_type, data)
        sent_count = 0
        dead_clients: List[QLocalSocket] = []

        for sock in list(self._clients):
            try:
                if sock.isValid() and sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
                    written = sock.write(raw_bytes)
                    if written > 0:
                        sock.flush()
                        sent_count += 1
                else:
                    dead_clients.append(sock)
            except Exception:
                dead_clients.append(sock)

        for dead in dead_clients:
            self._remove_client(dead)

        return sent_count

    def send_to(self, sock: QLocalSocket, msg_type: str, data: Any) -> bool:
        """Belirli bir istemciye tekil JSON paketi yollar."""
        if not sock.isValid() or sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            return False
        try:
            raw_bytes = _encode_packet(msg_type, data)
            written = sock.write(raw_bytes)
            sock.flush()
            return written > 0
        except Exception:
            return False

    def close(self) -> None:
        """Tüm istemci bağlantılarını ve sunucuyu kapatır."""
        for sock in list(self._clients):
            try:
                sock.disconnected.disconnect()
            except Exception:
                pass
            try:
                sock.readyRead.disconnect()
            except Exception:
                pass
            try:
                if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                    sock.abort()
                sock.close()
                sock.deleteLater()
            except Exception:
                pass
        self._clients.clear()
        self._client_buffers.clear()
        self._client_ids.clear()
        if self._server.isListening():
            self._server.close()
        QLocalServer.removeServer(self.server_name)
        self._is_listening = False

    # -------------------------------------------------------------------------
    # Dahili Olay İşleyicileri
    # -------------------------------------------------------------------------
    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue

            self._clients.append(sock)
            self._client_buffers[sock] = QByteArray()

            self._client_seq += 1
            desc = sock.socketDescriptor()
            client_id = f"client_{desc}" if desc not in (None, -1, 0) else f"client_{self._client_seq}"
            self._client_ids[sock] = client_id
            sock.disconnected.connect(lambda s=sock: self._remove_client(s))
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))

            self.client_connected.emit(client_id)

            # Yeni bağlanan istemciye anında mevcut durum snapshot'ını ilet
            if self._state_snapshot:
                self.send_to(sock, "snapshot", self._state_snapshot)

    def _remove_client(self, sock: QLocalSocket) -> None:
        if sock in self._clients:
            self._clients.remove(sock)
            self._client_buffers.pop(sock, None)
            client_id = self._client_ids.pop(sock, f"client_{sock.socketDescriptor()}")
            try:
                self.client_disconnected.emit(client_id)
                sock.deleteLater()
            except Exception:
                pass

    def _on_ready_read(self, sock: QLocalSocket) -> None:
        buf = self._client_buffers.get(sock)
        if buf is None:
            buf = QByteArray()
            self._client_buffers[sock] = buf

        try:
            buf.append(sock.readAll())
            if buf.size() > self.MAX_BUFFER_BYTES:
                try:
                    sock.abort()
                except Exception:
                    pass
                self._remove_client(sock)
                return
            while True:
                idx = buf.indexOf(b"\n")
                if idx < 0:
                    break
                line = buf.left(idx).data().decode("utf-8", errors="ignore").strip()
                buf.remove(0, idx + 1)
                if line:
                    try:
                        parsed = _parse_envelope(line)
                        if parsed is not None:
                            msg_type, payload = parsed
                            self.message_received.emit(msg_type, payload)
                    except Exception:
                        pass
        except Exception:
            pass


class WidgetBridgeClient(QObject):
    """Masaüstü Widget'ları (Pano, FX) tarafında çalışan istemci."""

    connected = Signal()
    disconnected = Signal()
    message_received = Signal(str, dict)  # msg_type, payload

    def __init__(
        self,
        server_name: str = DEFAULT_BUS_NAME,
        on_message: Optional[Callable[[str, dict], None]] = None,
        auto_reconnect: bool = True,
        reconnect_interval_ms: int = 2500,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.server_name = _normalize_pipe_name(server_name)
        self.auto_reconnect = auto_reconnect
        self._on_message_cb = on_message
        self._last_sent: Optional[Dict[str, Any]] = None

        self._socket = QLocalSocket(self)
        self._socket.connected.connect(self._on_connected)
        self._socket.disconnected.connect(self._on_disconnected)
        self._socket.readyRead.connect(self._on_ready_read)

        self._buffer = QByteArray()

        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setInterval(reconnect_interval_ms)
        self._reconnect_timer.timeout.connect(self._on_reconnect_tick)

        if on_message is not None:
            self.message_received.connect(on_message)

    @property
    def pipe_path(self) -> str:
        return f"\\\\.\\pipe\\{self.server_name}"

    def start(self) -> None:
        """Sunucuya bağlanmayı dener ve otomatik yeniden bağlanma zamanlayıcısını başlatır."""
        self.connect_to_server()
        if self.auto_reconnect and not self._reconnect_timer.isActive():
            self._reconnect_timer.start()

    def connect_to_server(self) -> None:
        if self._socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._socket.connectToServer(self.server_name)

    def is_connected(self) -> bool:
        return bool(self._socket.state() == QLocalSocket.LocalSocketState.ConnectedState)

    def send(self, msg_type: Union[str, Dict[str, Any]], data: Any = None) -> bool:
        """
        Şerit Dock sunucusuna mesaj yollar.
        Hem send(msg_type, data) hem de send({'msg_type': ..., 'payload': ...}) biçimini destekler.
        """
        if isinstance(msg_type, dict) and data is None:
            payload_dict = msg_type
            m_type = str(payload_dict.get("msg_type") or payload_dict.get("type", "unknown"))
            m_data = payload_dict.get("payload") if "payload" in payload_dict else payload_dict.get("data", {})
        else:
            m_type = str(msg_type)
            m_data = data if data is not None else {}

        packet = {
            "type": m_type,
            "data": m_data,
            "msg_type": m_type,
            "payload": m_data,
            "ts": time.time(),
        }
        self._last_sent = packet

        if not self.is_connected():
            return False
        try:
            raw_bytes = _encode_packet(m_type, m_data)
            written = self._socket.write(raw_bytes)
            self._socket.flush()
            return written > 0
        except Exception:
            return False

    def close(self) -> None:
        """İstemciyi kapatır ve yeniden bağlanmayı durdurur."""
        self._reconnect_timer.stop()
        if self._socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
            self._socket.disconnectFromServer()
            if self._socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                self._socket.abort()

    # -------------------------------------------------------------------------
    # Dahili Olay İşleyicileri
    # -------------------------------------------------------------------------
    def _on_connected(self) -> None:
        self._buffer.clear()
        self.connected.emit()

    def _on_disconnected(self) -> None:
        self.disconnected.emit()

    def _on_reconnect_tick(self) -> None:
        if not self.is_connected():
            self.connect_to_server()

    def _on_ready_read(self) -> None:
        try:
            self._buffer.append(self._socket.readAll())
            if self._buffer.size() > MAX_BUFFER_BYTES:
                self._buffer.clear()
                self._socket.abort()
                return
            while True:
                idx = self._buffer.indexOf(b"\n")
                if idx < 0:
                    break
                line = self._buffer.left(idx).data().decode("utf-8", errors="ignore").strip()
                self._buffer.remove(0, idx + 1)
                if line:
                    try:
                        parsed = _parse_envelope(line)
                        if parsed is not None:
                            msg_type, payload = parsed
                            self.message_received.emit(msg_type, payload)
                    except Exception:
                        pass
        except Exception:
            pass
