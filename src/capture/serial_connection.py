"""Serial connection to the Vasoquant 1000.

Either a port of this computer (RS-232 cable or USB adapter) or a port of a
network device that speaks RFC 2217, the standard way of driving a remote
serial port: the address is then ``rfc2217://host:port`` and the line settings
(9600 baud, 8N2) are sent to the device by this program.

Same interface as TCPConnection, so the capture screen treats both alike.
Needs the pyserial package.
"""

import threading
from typing import Callable, List, Optional, Tuple

BAUD_RATE = 9600          # 8 data bits, no parity, TWO stop bits, no flow control


_NOT_A_CABLE = ("Bluetooth", "debug-console", "wlan-debug")


def rfc2217_url(host: str, port: int) -> str:
    return f"rfc2217://{host}:{port}"


def rfc2217_available() -> bool:
    try:
        import serial.rfc2217  # noqa: F401
        import serial.urlhandler.protocol_rfc2217  # noqa: F401
    except ImportError:
        return False
    return True


def serial_available() -> bool:
    try:
        import serial  # noqa: F401
    except ImportError:
        return False
    return True


def list_serial_ports() -> List[Tuple[str, str]]:
    """(device, description) of every serial port of this computer."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    # macOS lists ports that are never an RS-232 adapter; offering them first
    # would send the user to the wrong one.
    return sorted((p.device, p.description or "") for p in list_ports.comports()
                  if not any(word in p.device for word in _NOT_A_CABLE))


class SerialConnection:
    """Serial port opened at 9600 baud, 8N2, answering the device's polling."""

    READ_TIMEOUT = 0.5
    ACK = b'\x06'

    def __init__(self, port: str):
        self.port = port
        self.serial = None
        self.connected = False
        self.running = False
        self._receive_thread: Optional[threading.Thread] = None

        self.on_data: Optional[Callable[[bytes], None]] = None
        self.on_disconnect: Optional[Callable[[], None]] = None
        self.on_status: Optional[Callable[[str], None]] = None

    def _open(self):
        import serial
        line = dict(baudrate=BAUD_RATE, bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_TWO,
                    timeout=self.READ_TIMEOUT, xonxoff=False, rtscts=False, dsrdtr=False)
        if "://" in self.port:
            # the network port of pyserial refuses a write timeout
            return serial.serial_for_url(self.port, **line)
        return serial.Serial(port=self.port, write_timeout=2.0, **line)

    def connect(self):
        self.serial = self._open()
        self.connected = True
        self.running = True
        self._receive_thread = threading.Thread(target=self._receive_loop, daemon=True)
        self._receive_thread.start()

    def disconnect(self):
        self.running = False
        self.connected = False
        thread = self._receive_thread
        self._receive_thread = None
        if thread and thread.is_alive() and thread is not threading.current_thread():
            # The read returns within READ_TIMEOUT; closing the port under it
            # raises on some systems, so the thread is left to finish first.
            thread.join(timeout=self.READ_TIMEOUT + 1.0)
        port, self.serial = self.serial, None
        if port:
            try:
                port.close()
            except Exception:
                pass

    def send(self, data: bytes):
        port = self.serial
        if self.connected and port:
            port.write(data)

    def send_ack(self):
        self.send(self.ACK)

    def _receive_loop(self):
        while self.running:
            port = self.serial
            if port is None:
                break
            try:
                data = port.read(max(1, getattr(port, "in_waiting", 0) or 1))
                if not data:
                    continue                      # timeout: nothing arrived
                ack_error = None
                try:
                    port.write(self.ACK)          # answers the polling and each block
                except Exception as exc:
                    ack_error = exc               # the bytes already read are not lost
                if self.on_data:
                    try:
                        self.on_data(data)
                    except Exception as exc:
                        if self.on_status:
                            self.on_status(f"Erro ao processar dados: {exc}")
                if ack_error is not None:
                    raise ack_error
            except Exception:
                # Cable pulled out, adapter removed
                if self.running:
                    self.connected = False
                    self.running = False
                    if self.on_disconnect:
                        self.on_disconnect()
                break
