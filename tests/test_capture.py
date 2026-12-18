"""Connection and capture screen. The screen tests need a display and are skipped without one."""
import os
import socket
import threading
import time
from datetime import date

import pytest

from src.capture.connection import TCPConnection
from src.db.operations import DatabaseOps
from src.models import PPGBlock
from conftest import synthetic_samples


def serve(handler):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def run():
        conn, _ = server.accept()
        try:
            handler(conn)
        finally:
            conn.close()
            server.close()
    threading.Thread(target=run, daemon=True).start()
    return server.getsockname()[1]


def wait_for(condition, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_bytes_are_delivered_even_if_the_ack_cannot_be_sent():
    received, lost = [], []
    port = serve(lambda conn: (conn.sendall(b"\x10abc"), time.sleep(0.3)))
    connection = TCPConnection("127.0.0.1", port)
    connection.on_data = received.append
    connection.on_disconnect = lambda: lost.append(True)
    connection.connect()

    class NoSend:  # a socket whose send side is gone
        def __init__(self, sock):
            self._sock = sock

        def recv(self, n):
            return self._sock.recv(n)

        def sendall(self, data):
            raise OSError("send failed")

        def __getattr__(self, name):
            return getattr(self._sock, name)

    connection.socket = NoSend(connection.socket)
    assert wait_for(lambda: lost)
    assert b"".join(received) == b"\x10abc"
    connection.disconnect()


def test_consumer_error_is_reported_and_does_not_drop_the_connection():
    status, got = [], []

    def on_data(data):
        got.append(data)
        if len(got) == 1:
            raise ValueError("boom")

    port = serve(lambda conn: (conn.sendall(b"a"), time.sleep(0.2), conn.sendall(b"b"),
                               time.sleep(0.2)))
    connection = TCPConnection("127.0.0.1", port)
    connection.on_data = on_data
    connection.on_status = status.append
    connection.connect()
    assert wait_for(lambda: len(got) == 2)
    assert any("boom" in s for s in status)
    connection.disconnect()


# ---------------------------------------------------------------- screen

@pytest.fixture
def screen(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    from tkinter import messagebox
    from src.gui.capture_view import CaptureView
    shown = []
    for name in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda *a, **k: shown.append(a[1]))
    answers = {"yes": True}
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: answers["yes"])
    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    view = CaptureView(root, db)
    view.select_patient(patient)
    saved = []
    view.on_exam_saved = saved.append
    yield view, db, patient, saved, shown, answers
    view.destroy()
    root.destroy()
    db.close()


def block(label, number):
    b = PPGBlock(label, synthetic_samples(), number)
    b.hw_baseline, b.hw_peak_index, b.hw_amplitude = 2000, 72, 150
    b.hw_To_samples, b.hw_Th_samples, b.hw_Ti, b.hw_Fo_x100 = 100, 20, 12, 4500
    b.hw_end_index, b.hw_flags = 172, 0
    return b


def test_saving_a_selection_keeps_the_other_blocks(screen):
    view, db, patient, saved, shown, _ = screen
    for i, label in enumerate([0xE2, 0xE1, 0xE2, 0xE1]):   # two exams in a row
        view._add_block(block(label, 10 + i))
    view.blocks_listbox.selection_set(0, 1)
    view._save_exam()
    assert [b.exam_number for b in view._pending_blocks] == [12, 13]
    assert view.blocks_listbox.size() == 2
    assert saved == [] and "Ainda há 2" in shown[-1]       # stays on the screen
    view._save_exam()                                       # no selection: the rest
    assert view._pending_blocks == [] and len(saved) == 1
    assert [len(e.channels) for e in db.list_exams(patient.id)] == [2, 2]


def test_block_arriving_during_the_save_is_kept(screen):
    view, db, patient, saved, _, _ = screen
    view._add_block(block(0xE2, 10))
    view._events.put(("block", block(0xE1, 11)))            # still in the queue
    view._save_exam()
    assert [b.exam_number for b in view._pending_blocks] == [11]
    assert saved == []


def test_leaving_asks_about_unsaved_blocks(screen):
    view, _, _, _, _, answers = screen
    assert view.confirm_leave()                             # nothing pending
    view._events.put(("block", block(0xE2, 10)))            # not even drained yet
    answers["yes"] = False
    assert not view.confirm_leave()
    answers["yes"] = True
    assert view.confirm_leave()


def test_connection_closed_right_after_connecting_is_not_shown_as_connected(screen):
    view, *_ = screen

    class Dead:
        connected = False

        def disconnect(self):
            pass

    view._events.put(("connected", Dead()))
    view._drain_events()
    assert view.connection is None
    assert view.status_label.cget("text") == "Desconectado"
