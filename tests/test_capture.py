"""Connection and capture screen. The screen tests need a display and are skipped without one."""
import os
import socket
import sys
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
    b = PPGBlock(label, synthetic_samples(movements=8), number)
    b.hw_baseline, b.hw_peak_index, b.hw_amplitude = 2000, 72, 150
    b.hw_To_samples, b.hw_Th_samples, b.hw_Ti, b.hw_Fo_x100 = 100, 20, 12, 4500
    b.hw_end_index, b.hw_flags = 172, 0
    return b


def saved_as(view):
    return [view._assigned[id(b)] for b in view._pending_blocks]


def rows(view):
    return [view.blocks_tree.item(i, "values") for i in view.blocks_tree.get_children()]


def arrive(view, *numbers):
    """The device sends the newest measurement first; the header byte is the
    low byte of the measurement number and says nothing about the limb."""
    for number in numbers:
        view._add_block(block(number & 0xFF, number))


def test_blocks_are_filed_by_the_usual_sequence_of_measurements(screen):
    view, *_ = screen
    arrive(view, 1250, 1249, 1248, 1247)
    assert saved_as(view) == [0xE2, 0xE1, 0xE0, 0xDF]
    assert [r[6] for r in rows(view)] == ["MID c/ Tq", "MID s/ Tq", "MIE c/ Tq", "MIE s/ Tq"]
    assert rows(view)[0][1:6] == ("#1250", "sim", "25.0", "7.5", "Boa")
    assert view.blocks_hint.cget("text") == ""


def test_measurement_to_repeat_is_pointed_out_while_the_patient_is_there(screen):
    view, *_ = screen
    arrive(view, 11)
    weak = PPGBlock(10, synthetic_samples(amplitude=10, movements=8), 10)   # Vo 0.5%
    view._add_block(weak)
    assert [r[5] for r in rows(view)] == ["Boa", "Repetir"]
    assert "Medida a repetir (bloco 2)" in view.blocks_hint.cget("text")
    view.blocks_tree.selection_set("1")
    view._show_selected_block()
    assert "Sinal quase ausente" in view.preview_label.cget("text")
    view._assign_selected(None)                              # left out: nothing to warn about
    assert "Medida a repetir" not in view.blocks_hint.cget("text")


def test_header_byte_is_not_taken_for_a_limb(screen):
    view, *_ = screen
    for number in (301, 300):                               # 0x2D, 0x2C: no such channel
        view._add_block(block(0xE2, number))                # and a byte that used to mean one
    assert saved_as(view) == [0xE0, 0xDF]


def test_older_measurements_in_the_memory_are_left_out(screen):
    view, *_ = screen
    arrive(view, 15, 14, 13, 12, 11, 10)
    assert saved_as(view) == [0xE2, 0xE1, 0xE0, 0xDF, None, None]
    assert "2 bloco(s) fora do exame" in view.blocks_hint.cget("text")


def test_repeated_measurement_is_corrected_by_hand_and_stays_corrected(screen):
    view, db, patient, saved, _, answers = screen
    arrive(view, 14, 13, 12, 11, 10)                        # 11 failed and was done again as 12
    assert saved_as(view) == [0xE2, 0xE1, 0xE0, 0xDF, None]

    view.blocks_tree.selection_set("4")                     # 10 is the real first measurement
    view._assign_selected(0xDF)
    assert saved_as(view) == [0xE2, 0xE1, 0xE0, None, 0xDF]
    assert rows(view)[3][6] == "não salvar"

    arrive(view, 9)                                         # nothing is reshuffled after that
    assert saved_as(view) == [0xE2, 0xE1, 0xE0, None, 0xDF, None]

    answers["yes"] = True                                   # discard what was left out
    view._save_exam()
    (exam,) = db.list_exams(patient.id)
    assert sorted((c.label_byte, c.exam_number) for c in exam.channels) == [
        (0xDF, 10), (0xE0, 12), (0xE1, 13), (0xE2, 14)]
    assert view._pending_blocks == [] and saved == [exam]


def test_block_filed_under_the_wrong_channel_can_be_moved(screen):
    view, db, patient, saved, _, _ = screen
    arrive(view, 11, 10)
    assert saved_as(view) == [0xE0, 0xDF]
    view.blocks_tree.selection_set("0")
    view._assign_selected(0xDF)                            # takes the channel from block 2
    assert saved_as(view) == [0xDF, None]
    view.blocks_tree.selection_set("1")
    view._assign_selected(0xE1)
    assert saved_as(view) == [0xDF, 0xE1]
    view._save_exam()
    (exam,) = db.list_exams(patient.id)
    assert sorted((c.label_byte, c.exam_number) for c in exam.channels) == [(0xDF, 11), (0xE1, 10)]
    assert {c.label_byte: c.label_desc for c in exam.channels} == {0xDF: "MIE s/ Tq",
                                                                  0xE1: "MID s/ Tq"}


def test_blocks_left_out_stay_when_the_user_says_so(screen):
    view, db, patient, saved, _, answers = screen
    arrive(view, 11, 10)
    view.blocks_tree.selection_set("1")
    view._assign_selected(None)
    answers["yes"] = False                                  # do not discard
    view._save_exam()
    assert [b.exam_number for b in view._pending_blocks] == [10]
    assert saved == [] and len(db.list_exams(patient.id)) == 1


def test_nothing_marked_to_save(screen):
    view, db, patient, _, shown, _ = screen
    view._add_block(block(0xE1, 10))
    view._assign_selected(None)
    view._save_exam()
    assert db.list_exams(patient.id) == [] and "Nenhum bloco está marcado" in shown[-1]


def test_usual_sequence_can_be_changed_and_is_remembered(screen):
    from src.gui.capture_view import SEQUENCES, propose_channels
    view, db, *_ = screen
    arrive(view, 13, 12, 11, 10)
    view.sequence_var.set(SEQUENCES["dir_esq_sem"][0])
    view._sequence_changed()
    assert saved_as(view) == [0xDF, 0xE1, None, None]       # the two newest, right leg first
    assert db.get_setting("capture_sequence") == "dir_esq_sem"

    view.sequence_var.set(SEQUENCES["manual"][0])
    view._sequence_changed()
    assert saved_as(view) == [None] * 4
    view.blocks_tree.selection_set("0")
    view._assign_selected(0xE0)
    assert saved_as(view) == [0xE0, None, None, None]

    # Without measurement numbers the order of arrival decides, newest first
    unnumbered = [block(0, None), block(0, None)]
    assert propose_channels(unnumbered, (0xDF, 0xE1)) == [0xE1, 0xDF]


def test_block_arriving_during_the_save_is_kept(screen):
    view, db, patient, saved, shown, _ = screen
    view._add_block(block(0xE2, 10))
    view._events.put(("block", block(0xE1, 11)))            # still in the queue
    view._save_exam()
    assert [b.exam_number for b in view._pending_blocks] == [11]
    assert saved == [] and "Chegaram mais 1" in shown[-1]


def test_address_that_worked_is_remembered(screen, tmp_path):
    view, db, *_ = screen

    class Live:
        connected, host, port = True, "10.0.0.7", 2101

        def disconnect(self):
            pass

    view._events.put(("connected", Live()))
    view._drain_events()
    assert (db.get_setting("conn_ip"), db.get_setting("conn_port")) == ("10.0.0.7", "2101")
    from src.gui.capture_view import CaptureView
    again = CaptureView(view.master, db)
    assert (again.ip_var.get(), again.port_var.get()) == ("10.0.0.7", "2101")
    again.destroy()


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


def test_report_is_printed_from_a_temporary_file_that_is_removed(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    from tkinter import messagebox
    from src.gui import report_editor
    from src.report import printing
    shown = []
    for name in ("showinfo", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda *a, **k: shown.append(a[1]))
    monkeypatch.setattr(printing, "can_choose_printer", lambda: True)
    monkeypatch.setattr(report_editor.PrintDialog, "ask", classmethod(lambda cls, p: ("Sala_1", 2)))
    sent = []

    def fake_print(path, printer, copies):
        with open(path, "rb") as f:
            sent.append((path, printer, copies, f.read(5)))
    monkeypatch.setattr(printing, "print_pdf", fake_print)

    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    exam = db.save_exam_with_blocks(patient.id, [block(0xE1, 10)], date(2026, 1, 2))
    view = report_editor.ReportEditorView(root, db)
    view.load_exam(exam, patient, {0xE1: db.channel_to_block(exam.channels[0])})
    view.diagnosis_text.insert("end", " Texto novo.")
    view._print_report()

    (path, printer, copies, head), = sent
    assert (printer, copies, head) == ("Sala_1", 2, b"%PDF-")
    # Patient data is not left behind. Windows reads the file later, on its
    # own, so there it is removed when the application closes instead.
    assert os.path.exists(path) == (sys.platform == "win32")
    assert "Texto novo." in db.get_exam(exam.id).diagnosis_text   # texts saved first
    assert "Sala_1" in shown[-1]

    def refuse(path, printer, copies):
        raise RuntimeError("printer is offline")
    monkeypatch.setattr(printing, "print_pdf", refuse)
    view._print_report()
    assert "offline" in shown[-1]
    view.destroy()
    root.destroy()
    db.close()


# ---- other screens ---------------------------------------------------------

@pytest.fixture
def tkroot():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    yield root
    root.destroy()


def test_patient_list_sorts_by_the_clicked_heading(tkroot, tmp_path):
    from src.gui.patient_list import PatientListView
    db = DatabaseOps(str(tmp_path / "t.db"))
    ana = db.add_patient("Ávila", "Ana")
    bia = db.add_patient("Borges", "Bia")
    caio = db.add_patient("Castro", "Caio")
    db.save_exam_with_blocks(bia.id, [block(0xE1, 1)], date(2026, 5, 1))
    db.save_exam_with_blocks(caio.id, [block(0xE1, 2)], date(2025, 1, 1))
    db.save_exam_with_blocks(caio.id, [block(0xE1, 3)], date(2025, 2, 1))
    view = PatientListView(tkroot, db)

    def names():
        return [view.tree.item(i, "values")[0].split(",")[0] for i in view.tree.get_children()]

    assert names() == ["Ávila", "Borges", "Castro"]          # accent does not push Á to the end
    view._sort_by("last_exam")
    assert names() == ["Borges", "Castro", "Ávila"]          # latest first
    view._sort_by("n_exams")
    assert names() == ["Castro", "Borges", "Ávila"]
    view._sort_by("n_exams")
    assert names() == ["Ávila", "Borges", "Castro"]
    assert view.tree.heading("n_exams")["text"].endswith("▲")

    opened = []
    view.on_open_patient = opened.append
    view.search_var.set("cas")
    view._open_first_match()
    assert [p.id for p in opened] == [caio.id]
    view.destroy()
    db.close()


def test_exam_screen_shows_asymmetry_and_tourniquet_side_by_side(tkroot, tmp_path):
    from src.gui.exam_view import ExamView
    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    exam = db.save_exam_with_blocks(
        patient.id, [block(lb, i) for i, lb in enumerate([0xE1, 0xE2, 0xDF, 0xE0])],
        date(2026, 1, 2))
    view = ExamView(tkroot, db)
    view.load_exam(exam, patient)
    panel = view.advanced_panel
    assert "Assimetria Bilateral" in panel._asymmetry_text.get("1.0", "end")
    assert "Efeito do Garrote" in panel._tourniquet_text.get("1.0", "end")
    assert "MIE: To" in panel.text() and "MID: To" in panel.text()
    view.destroy()
    db.close()


def test_dates_typed_by_hand():
    from src.gui.patient_form import parse_date
    assert parse_date("02/03/1970") == date(1970, 3, 2)
    assert parse_date("2/3/70") == date(1970, 3, 2)
    assert parse_date("02031970") == date(1970, 3, 2)
    assert parse_date("02-03-1970") == parse_date("02.03.1970") == date(1970, 3, 2)
    assert parse_date("1970-03-02") == date(1970, 3, 2)
    assert parse_date("1/1/05") == date(2005, 1, 1)
    assert parse_date("31/12/99") == date(1999, 12, 31)      # not 2099
    for bad in ("", "31/02/2020", "abc", "12/2020", "1/1/1/1", "00/01/2020"):
        assert parse_date(bad) is None


def test_registering_the_same_person_twice_asks_first(tkroot, tmp_path, monkeypatch):
    from tkinter import messagebox
    from src.gui.patient_form import PatientFormDialog
    db = DatabaseOps(str(tmp_path / "t.db"))
    db.add_patient("Conceição", "João", date_of_birth=date(1960, 1, 1))
    asked = []
    answer = {"yes": False}
    monkeypatch.setattr(messagebox, "askyesno",
                        lambda *a, **k: asked.append(a[1]) or answer["yes"])
    monkeypatch.setattr(PatientFormDialog, "grab_set", lambda self: None)
    monkeypatch.setattr(PatientFormDialog, "wait_window", lambda self, *a: None, raising=False)

    def fill(last, first, dob=""):
        form = PatientFormDialog(tkroot, db)
        form.last_name.insert(0, last)
        form.first_name.insert(0, first)
        form.dob.insert(0, dob)
        form._save()
        if form.winfo_exists():
            form.destroy()

    fill("conceicao", "JOAO")                                # same person, typed without accents
    assert len(asked) == 1 and len(db.list_patients()) == 1
    fill("Conceição", "João", "05/05/1980")                  # namesake born on another day
    assert len(asked) == 1 and len(db.list_patients()) == 2
    answer["yes"] = True
    fill("Conceição", "João", "01/01/1960")
    assert len(asked) == 2 and len(db.list_patients()) == 3
    db.close()


def test_evolution_lists_every_exam_oldest_first(tkroot, tmp_path):
    from src.gui.evolution_view import EvolutionDialog, evolution_rows
    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    db.save_exam_with_blocks(patient.id, [block(0xE1, 2), block(0xDF, 3)], date(2026, 6, 1))
    db.save_exam_with_blocks(patient.id, [block(0xE1, 1)], date(2025, 6, 1))
    rows = evolution_rows(db, patient.id)
    assert [r["date"] for r in rows] == [date(2025, 6, 1), date(2026, 6, 1)]
    assert sorted(rows[1]["channels"]) == [0xDF, 0xE1]

    dialog = EvolutionDialog(tkroot, db, patient)
    lines = [dialog.tree.item(i, "values") for i in dialog.tree.get_children()]
    assert [l[0] for l in lines] == ["01/06/2025", "01/06/2026", "Variação"]
    assert lines[0][1].startswith("25.0 s") and lines[0][3] == "—"   # MIE missing in 2025
    assert lines[2][1] == "To igual" and lines[2][3] == "—"
    dialog.destroy()
    db.close()


# ---- serial cable ----------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")
def test_serial_port_answers_the_polling_and_delivers_a_whole_block():
    """A pseudo-terminal stands for the cable: the test plays the device."""
    pytest.importorskip("serial")
    import termios
    import tty
    from conftest import raw_block
    from src.capture.receiver import DataReceiver
    from src.capture.serial_connection import SerialConnection

    device, cable = os.openpty()
    tty.setraw(device)
    blocks = []
    receiver = DataReceiver()
    receiver.on_block = blocks.append
    connection = SerialConnection(os.ttyname(cable))
    connection.on_data = receiver.feed
    connection.connect()
    try:
        # two stop bits and no flow control really reached the port
        flags = termios.tcgetattr(connection.serial.fileno())
        assert flags[2] & termios.CSTOPB and not flags[0] & termios.IXON

        os.write(device, b"\x10")                             # polling
        assert wait_for(lambda: _readable(device)) and os.read(device, 16) == b"\x06"

        wire = raw_block(0xE1)
        for i in range(0, len(wire), 37):                     # arrives in pieces
            os.write(device, wire[i:i + 37])
            time.sleep(0.005)
        assert wait_for(lambda: blocks), "the block never arrived"
        assert blocks[0].label_byte == 0xE1 and blocks[0].hw_To_samples
    finally:
        connection.disconnect()
        os.close(device)
        os.close(cable)
    assert not connection.connected


def _readable(fd):
    import select
    return bool(select.select([fd], [], [], 0)[0])


def test_serial_cable_pulled_out_is_reported():
    pytest.importorskip("serial")
    from src.capture.serial_connection import SerialConnection

    class Port:
        in_waiting = 0

        def read(self, n):
            raise OSError("device disconnected")

        def write(self, data):
            pass

        def close(self):
            pass

    lost = []
    connection = SerialConnection("COM9")
    connection._open = lambda: Port()
    connection.on_disconnect = lambda: lost.append(True)
    connection.connect()
    assert wait_for(lambda: lost) and not connection.connected
    connection.disconnect()


def test_capture_screen_switches_between_network_and_serial(screen, monkeypatch):
    from src.gui import capture_view
    view, db, *_ = screen
    monkeypatch.setattr(capture_view, "list_serial_ports",
                        lambda: [("/dev/cu.usbserial-1", "USB Serial")])
    assert view.kind_var.get() == capture_view.KIND_NETWORK
    assert view.network_fields.winfo_manager() == "grid"
    assert view.serial_fields.winfo_manager() == ""

    view.kind_var.set(capture_view.KIND_SERIAL)
    view._show_connection_fields()
    assert view.serial_fields.winfo_manager() == "grid"
    assert view.network_fields.winfo_manager() == ""
    assert view.serial_var.get() == "/dev/cu.usbserial-1"     # the only port is offered

    opened = []

    class FakeSerial(capture_view.SerialConnection):
        def connect(self):
            opened.append(self.port)
            self.connected = True

        def disconnect(self):
            self.connected = False

    monkeypatch.setattr(capture_view, "SerialConnection", FakeSerial)
    view._toggle_connection()
    assert wait_for(lambda: (view._drain_events(), view.connection)[1] is not None)
    assert opened == ["/dev/cu.usbserial-1"]
    assert (db.get_setting("conn_type"), db.get_setting("conn_serial_port")) == (
        "serial", "/dev/cu.usbserial-1")

    # the device speaks: the screen says so
    view.connection.on_data(b"\x10")
    view._drain_events()
    assert "aparelho detectado" in view.status_label.cget("text")

    again = capture_view.CaptureView(view.master, db)        # next session
    assert again.kind_var.get() == capture_view.KIND_SERIAL
    assert again.serial_fields.winfo_manager() == "grid"
    again.destroy()


def test_silent_connection_tells_what_to_check(screen):
    view, *_ = screen

    class Live:
        connected, host, port = True, "10.0.0.7", 2101

        def disconnect(self):
            self.connected = False

    live = Live()
    view._events.put(("connected", live))
    view._drain_events()
    view._warn_silence(live)                                  # what the timer calls
    assert "sem sinal do aparelho" in view.status_label.cget("text")
    assert "2 bits de parada" in view.log_text.get("1.0", "end")


# ---- other bridges: the bridge calls, and RFC 2217 ---------------------------

def test_bridge_that_calls_the_program_is_answered_and_may_call_again():
    import socket
    from conftest import raw_block
    from src.capture.connection import TCPListener
    from src.capture.receiver import DataReceiver

    blocks, peers = [], []
    receiver = DataReceiver()
    receiver.on_block = blocks.append
    listener = TCPListener(0, "127.0.0.1")
    listener.on_data = receiver.feed
    listener.on_peer = peers.append
    listener.connect()
    try:
        for label in (0xE1, 0xDF):                            # second call after a drop
            bridge = socket.create_connection(("127.0.0.1", listener.port), timeout=3)
            bridge.settimeout(3)
            bridge.sendall(b"\x10")
            assert bridge.recv(16) == b"\x06"
            bridge.sendall(raw_block(label))
            assert wait_for(lambda: blocks and blocks[-1].label_byte == label)
            bridge.close()
            assert wait_for(lambda: peers and peers[-1] is None)
        assert peers == ["127.0.0.1", None, "127.0.0.1", None]
        assert listener.connected                             # still waiting for calls
    finally:
        listener.disconnect()
    assert not listener.connected


def test_port_already_taken_is_an_error_not_a_silent_wait():
    import socket
    from src.capture.connection import TCPListener
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen(1)
    listener = TCPListener(taken.getsockname()[1], "127.0.0.1")
    try:
        with pytest.raises(OSError):
            listener.connect()
        assert not listener.connected
    finally:
        taken.close()


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")
def test_rfc2217_sets_the_line_of_the_remote_port_and_carries_the_exam():
    """A small RFC 2217 server over a pseudo-terminal stands for the bridge."""
    serial = pytest.importorskip("serial")
    import socket
    import termios
    import threading
    import tty
    import serial.rfc2217
    from conftest import raw_block
    from src.capture.receiver import DataReceiver
    from src.capture.serial_connection import SerialConnection, rfc2217_url

    device, cable = os.openpty()
    tty.setraw(device)

    class PortWithoutModemLines(serial.Serial):               # a pseudo-terminal has none
        cts = dsr = ri = cd = False

        def _update_rts_state(self):
            pass

        def _update_dtr_state(self):
            pass

        def _update_break_state(self):
            pass

    remote = PortWithoutModemLines(os.ttyname(cable), 19200, timeout=0.05)  # wrong on purpose
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    stop = threading.Event()

    def bridge():
        client, _ = server.accept()
        client.settimeout(0.05)
        lock = threading.Lock()

        class Writer:
            def write(self, data):
                with lock:
                    client.sendall(data)

        manager = serial.rfc2217.PortManager(remote, Writer())
        while not stop.is_set():
            try:
                data = client.recv(1024)
                if not data:
                    break
                out = b"".join(manager.filter(data))
                if out:
                    remote.write(out)
            except socket.timeout:
                pass
            except OSError:
                break
            back = remote.read(remote.in_waiting or 1)
            if back:
                with lock:
                    client.sendall(b"".join(manager.escape(back)))
        client.close()

    thread = threading.Thread(target=bridge, daemon=True)
    thread.start()

    blocks = []
    receiver = DataReceiver()
    receiver.on_block = blocks.append
    connection = SerialConnection(rfc2217_url("127.0.0.1", server.getsockname()[1]))
    connection.on_data = receiver.feed
    connection.connect()
    try:
        # the program, not the user, put the remote port at 9600 baud with two stop bits
        assert wait_for(lambda: remote.baudrate == 9600 and remote.stopbits == 2)
        assert termios.tcgetattr(remote.fileno())[2] & termios.CSTOPB

        os.write(device, b"\x10")
        assert wait_for(lambda: _readable(device)) and os.read(device, 16) == b"\x06"
        wire = raw_block(0xE0)
        # 0xFF is the escape byte of the protocol: samples that contain it must survive
        assert wire and connection.connected
        os.write(device, wire)
        assert wait_for(lambda: blocks, timeout=5), "the block never arrived"
        assert blocks[0].label_byte == 0xE0 and blocks[0].hw_To_samples
    finally:
        connection.disconnect()
        stop.set()
        thread.join(timeout=2)
        remote.close()
        server.close()
        os.close(device)


def test_capture_screen_offers_every_kind_of_bridge(screen, monkeypatch):
    from src.gui import capture_view
    view, db, *_ = screen

    view.kind_var.set(capture_view.KIND_LISTEN)
    view._show_connection_fields()
    assert view.listen_fields.winfo_manager() == "grid"
    assert view.network_fields.winfo_manager() == ""
    view.listen_port_var.set("0")
    view._toggle_connection()
    assert "Porta inválida" in view.log_text.get("1.0", "end")

    monkeypatch.setattr(capture_view, "local_addresses", lambda: ["192.168.0.10"])
    import socket
    free = socket.socket()
    free.bind(("", 0))
    port = free.getsockname()[1]
    free.close()
    view.listen_port_var.set(str(port))
    view._toggle_connection()
    assert wait_for(lambda: (view._drain_events(), view.connection)[1] is not None)
    assert view.status_label.cget("text") == "Aguardando o conversor"
    assert f"servidor 192.168.0.10, porta {port}" in view.log_text.get("1.0", "end")
    assert (db.get_setting("conn_type"), db.get_setting("conn_listen_port")) == (
        "listen", str(port))
    view._warn_silence(view.connection)                       # nobody called yet
    assert "modo cliente TCP" in view.log_text.get("1.0", "end")

    bridge = socket.create_connection(("127.0.0.1", port), timeout=3)
    bridge.settimeout(3)
    bridge.sendall(b"\x10")
    assert bridge.recv(16) == b"\x06"
    assert wait_for(lambda: (view._drain_events(),
                             "aparelho detectado" in view.status_label.cget("text"))[1])
    bridge.close()
    assert wait_for(lambda: (view._drain_events(),
                             view.status_label.cget("text") == "Aguardando o conversor")[1])
    view._toggle_connection()                                 # stop listening
    assert view.connection is None

    # RFC 2217: same address fields, another way of talking
    view.kind_var.set(capture_view.KIND_RFC2217)
    view._show_connection_fields()
    assert view.network_fields.winfo_manager() == "grid"
    assert "9600 8N2" in view.network_hint.cget("text")
    opened = []

    class Fake(capture_view.SerialConnection):
        def connect(self):
            opened.append(self.port)
            self.connected = True

        def disconnect(self):
            self.connected = False

    monkeypatch.setattr(capture_view, "SerialConnection", Fake)
    view.ip_var.set("10.0.0.9")
    view.port_var.set("2217")
    view._toggle_connection()
    assert wait_for(lambda: (view._drain_events(), view.connection)[1] is not None)
    assert opened == ["rfc2217://10.0.0.9:2217"]
    assert db.get_setting("conn_type") == "rfc2217"
    again = capture_view.CaptureView(view.master, db)
    assert again.kind_var.get() == capture_view.KIND_RFC2217
    again.destroy()


# ------------------------------------------------- second external review

def test_preview_is_titled_by_where_the_block_will_be_saved(screen):
    view, *_ = screen
    arrive(view, 226)                       # header byte 0xE2 means nothing about the limb
    view.blocks_tree.selection_set("0")
    view._show_selected_block()
    assert view.preview._title == "MIE s/ Tq"
    view._assign_selected(None)
    assert view.preview._title == "fora do exame"


def test_the_same_measurement_exported_twice_is_listed_once(screen):
    view, *_ = screen
    arrive(view, 13, 12, 11, 10)
    arrive(view, 13)
    assert [b.exam_number for b in view._pending_blocks] == [13, 12, 11, 10]
    assert saved_as(view) == [0xE2, 0xE1, 0xE0, 0xDF]


def test_clear_asks_before_discarding_unsaved_blocks(screen):
    view, _, _, _, _, answers = screen
    arrive(view, 13, 12)
    answers["yes"] = False
    view._clear_clicked()
    assert len(view._pending_blocks) == 2
    answers["yes"] = True
    view._clear_clicked()
    assert view._pending_blocks == []


def test_block_arriving_after_a_correction_by_hand_survives_the_save(screen, monkeypatch):
    from tkinter import messagebox
    view, db, patient, saved, shown, _ = screen
    arrive(view, 10)
    view.blocks_tree.selection_set("0")
    view._assign_selected(0xE1)             # from here on nothing is proposed
    late = block(11, 11)

    def notice(*a, **k):                    # arrives while the "saved" notice is open
        shown.append(a[1])
        view._events.put(("block", late))
    monkeypatch.setattr(messagebox, "showinfo", notice)
    view._save_exam()
    assert view._pending_blocks == [late] and saved == []
    assert len(db.list_exams(patient.id)) == 1


def test_filing_is_shown_for_confirmation_when_the_order_cannot_settle_it(screen, monkeypatch):
    from tkinter import messagebox
    view, db, patient, saved, _, _ = screen
    asked = []
    monkeypatch.setattr(messagebox, "askyesno",
                        lambda title, text, **k: asked.append((title, text)) or False)
    arrive(view, 14, 13, 12, 11, 10)        # one more than the sequence: which was repeated?
    view._save_exam()
    (title, text), = asked
    assert title == "Confira a associação" and "mais blocos" in text
    assert "#10: não salvar" in text and "#14: MID c/ Tq" in text
    assert db.list_exams(patient.id) == [] and len(view._pending_blocks) == 5

    view._clear_blocks()
    asked.clear()
    arrive(view, 13, 12, 11, 10)            # exactly the sequence, numbers in a row
    monkeypatch.setattr(messagebox, "askyesno",
                        lambda title, text, **k: asked.append(title) or True)
    view._save_exam()
    assert asked == [] and len(db.list_exams(patient.id)) == 1


def test_device_heard_before_the_screen_adopted_the_connection_is_not_forgotten(screen):
    view, *_ = screen

    class Link:
        connected = True
        host, port = "127.0.0.1", 1100

        def disconnect(self):
            self.connected = False
    link = Link()
    view._events.put(("alive", link))       # the reader was faster than the worker
    view._events.put(("connected", link))
    view._drain_events()
    assert view.status_label.cget("text") == "Conectado - aparelho detectado"


def test_an_error_in_one_event_does_not_stop_the_polling(screen, monkeypatch):
    view, *_ = screen
    monkeypatch.setattr(view, "_drain_events", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        view._poll_events()
    assert view._poll_job is not None


def test_a_call_that_drops_mid_block_does_not_leak_into_the_next_call(screen):
    import socket
    from conftest import raw_block
    from src.gui.capture_view import KIND_LISTEN
    view, *_ = screen
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    view.kind_var.set(KIND_LISTEN)
    view.listen_port_var.set(str(port))
    view._connect()
    assert wait_for(lambda: (view._drain_events(), view.connection)[1] is not None)

    whole = raw_block(0xE1)
    first = socket.create_connection(("127.0.0.1", port), timeout=3)
    first.sendall(whole[:200])              # header and part of the samples, then gone
    time.sleep(0.2)
    first.close()
    assert wait_for(lambda: view.connection.peer is None)
    second = socket.create_connection(("127.0.0.1", port), timeout=3)
    second.sendall(whole)
    assert wait_for(lambda: (view._drain_events(), len(view._pending_blocks))[1] >= 1)
    second.close()
    time.sleep(0.2)
    view._drain_events()
    (only,) = view._pending_blocks
    assert only.samples == synthetic_samples()
    view._disconnect()
