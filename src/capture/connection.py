"""TCP connection management for the Vasoquant 1000.

Extracted and adapted from dppg_reader.py.
"""

import socket
import platform
import threading
import time
from typing import Optional, Callable

from ..config import DEFAULT_HOST, DEFAULT_PORT


class TCPConnection:
    """Manages TCP connection to the Vasoquant 1000 via serial-WiFi converter."""

    SOCKET_TIMEOUT = 3.0
    CONNECT_TIMEOUT = 5.0

    # Protocol constants
    ACK = b'\x06'
    DLE = 0x10

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT):
        self.host = host
        self.port = port
        self.socket: Optional[socket.socket] = None
        self.connected = False
        self.running = False
        self._receive_thread: Optional[threading.Thread] = None

        # Callbacks
        self.on_data: Optional[Callable[[bytes], None]] = None
        self.on_disconnect: Optional[Callable[[], None]] = None
        self.on_status: Optional[Callable[[str], None]] = None

    def connect(self):
        """Connect to the device."""
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

        # Enable TCP keep-alive
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        try:
            if platform.system() == 'Darwin':
                self.socket.setsockopt(socket.IPPROTO_TCP, 0x10, 5)
            elif platform.system() == 'Linux':
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 5)
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 2)
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
        except (AttributeError, OSError):
            pass

        # Disable Nagle for faster responses
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        self.socket.settimeout(self.CONNECT_TIMEOUT)
        try:
            self.socket.connect((self.host, self.port))
        except Exception:
            self.socket.close()
            self.socket = None
            raise
        self.socket.settimeout(self.SOCKET_TIMEOUT)

        self.connected = True
        self.running = True

        # Start receive thread
        self._receive_thread = threading.Thread(target=self._receive_loop, daemon=True)
        self._receive_thread.start()

    def disconnect(self):
        """Disconnect from the device."""
        self.running = False
        self.connected = False
        sock, self.socket = self.socket, None
        if sock:
            try:
                # shutdown acorda o recv da thread na hora; só close pode
                # deixá-la presa até o timeout.
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except Exception:
                pass
        thread = self._receive_thread
        self._receive_thread = None
        if thread and thread.is_alive() and thread is not threading.current_thread():
            # Espera o último recv terminar para que nenhum dado chegue ao
            # receptor depois do flush feito por quem desconectou.
            thread.join(timeout=self.SOCKET_TIMEOUT + 0.5)

    def send(self, data: bytes):
        """Send data to the device."""
        sock = self.socket
        if self.connected and sock:
            sock.sendall(data)

    def send_ack(self):
        """Send ACK response."""
        self.send(self.ACK)

    def _receive_loop(self):
        """Background thread: receive data from socket."""
        while self.running:
            sock = self.socket
            if sock is None:
                break
            try:
                data = sock.recv(1024)
                if data:
                    # Auto-ACK: respond to DLE polling and data blocks
                    ack_error = None
                    if self.connected:
                        try:
                            sock.sendall(self.ACK)
                        except OSError as exc:
                            ack_error = exc  # os bytes já recebidos não se perdem

                    if self.on_data:
                        try:
                            self.on_data(data)
                        except Exception as exc:  # erro de quem consome, não da conexão
                            if self.on_status:
                                self.on_status(f"Erro ao processar dados: {exc}")
                    if ack_error is not None:
                        raise ack_error
                else:
                    # Connection closed (by the device, or by disconnect())
                    was_running = self.running
                    self.connected = False
                    self.running = False
                    if was_running and self.on_disconnect:
                        self.on_disconnect()
                    break
            except socket.timeout:
                continue
            except Exception:
                if self.running:
                    self.connected = False
                    self.running = False
                    if self.on_disconnect:
                        self.on_disconnect()
                break
