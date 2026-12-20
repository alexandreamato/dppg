"""Capture view - data acquisition from the Vasoquant 1000 device."""

import queue
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from datetime import date, datetime
from typing import Optional, Callable, List

from ..db.operations import DatabaseOps
from ..db.schema import Exam, Patient
from ..analysis import hardware_metadata_usable, calculate_parameters
from ..derived import assess_quality, REPEAT
from ..capture.connection import TCPConnection, TCPListener, local_addresses
from ..capture.serial_connection import (SerialConnection, list_serial_ports,
                                         serial_available, rfc2217_available, rfc2217_url)
from ..capture.receiver import DataReceiver
from ..models import PPGBlock
from ..config import DEFAULT_HOST, DEFAULT_PORT, LABEL_DESCRIPTIONS
from .widgets import PPGCanvas

# The four channels of an exam, in the order they are usually recorded.
KIND_NETWORK = "Rede (WiFi / TCP)"
KIND_LISTEN = "Rede (conversor chama)"
KIND_RFC2217 = "Rede (RFC 2217)"
KIND_SERIAL = "Cabo serial (USB)"
# What is stored in the settings for each kind.
KIND_BY_SETTING = {"tcp": KIND_NETWORK, "listen": KIND_LISTEN,
                   "rfc2217": KIND_RFC2217, "serial": KIND_SERIAL}
KIND_HINT = {
    KIND_NETWORK: "o conversor é servidor TCP",
    KIND_LISTEN: "o conversor é cliente TCP",
    KIND_RFC2217: "o programa ajusta 9600 8N2 no conversor",
}
SILENCE_WARNING_MS = 6000     # the device polls about once a second

EXAM_CHANNELS = (0xE1, 0xE2, 0xDF, 0xE0)   # MID s/ Tq, MID c/ Tq, MIE s/ Tq, MIE c/ Tq
NOT_SAVED = "não salvar"

# The device does not say which limb a curve belongs to: the byte in the block
# header is only the low byte of the measurement number. What tells the curves
# apart is the order in which the measurements were made, so the program
# proposes the channels from the usual order and the user corrects by hand.
SEQUENCES = {
    "esq_dir": ("MIE s/ Tq, MIE c/ Tq, MID s/ Tq, MID c/ Tq", (0xDF, 0xE0, 0xE1, 0xE2)),
    "dir_esq": ("MID s/ Tq, MID c/ Tq, MIE s/ Tq, MIE c/ Tq", (0xE1, 0xE2, 0xDF, 0xE0)),
    "esq_dir_garrote_depois": ("MIE s/ Tq, MID s/ Tq, MIE c/ Tq, MID c/ Tq",
                               (0xDF, 0xE1, 0xE0, 0xE2)),
    "dir_esq_garrote_depois": ("MID s/ Tq, MIE s/ Tq, MID c/ Tq, MIE c/ Tq",
                               (0xE1, 0xDF, 0xE2, 0xE0)),
    "esq_dir_sem": ("MIE s/ Tq, MID s/ Tq (sem garrote)", (0xDF, 0xE1)),
    "dir_esq_sem": ("MID s/ Tq, MIE s/ Tq (sem garrote)", (0xE1, 0xDF)),
    "manual": ("nenhuma (associar à mão)", ()),
}
DEFAULT_SEQUENCE = "esq_dir"


def propose_channels(blocks, sequence):
    """Channel for each block, from the order in which they were measured.

    The newest measurements, as many as the sequence has steps, take its
    channels from the oldest to the newest; any older block is left out.
    Without measurement numbers the order of arrival is used, the device
    sending the newest first.
    """
    if all(b.exam_number for b in blocks):
        oldest_first = sorted(range(len(blocks)), key=lambda i: blocks[i].exam_number)
    else:
        oldest_first = list(range(len(blocks) - 1, -1, -1))
    proposal = [None] * len(blocks)
    if sequence:
        for channel, i in zip(sequence, oldest_first[-len(sequence):]):
            proposal[i] = channel
    return proposal

# How often the GUI thread collects what the network thread produced (ms).
POLL_INTERVAL_MS = 100


class CaptureView(ttk.Frame):
    """Capture view for acquiring data from the device.

    Tk is not thread-safe, so the network thread never touches a widget: it
    only puts events on a queue, and the GUI thread drains the queue on a timer.
    """

    def __init__(self, parent, db: DatabaseOps, **kwargs):
        super().__init__(parent, **kwargs)
        self.db = db
        self.connection: Optional[TCPConnection] = None
        self.receiver = DataReceiver()
        self.receiver.on_block = lambda block: self._events.put(("block", block))

        # Callbacks
        self.on_back: Optional[Callable] = None
        self.on_exam_saved: Optional[Callable[[Exam], None]] = None

        self._pending_blocks: List[PPGBlock] = []
        self._heard = None          # connection the device has already spoken on
        self._early_alive = None    # same, heard before the connection was adopted
        self._alive_job = None
        # Channel each pending block will be saved as (None = left out of the
        # exam), and its parameters, both keyed by id(block).
        self._assigned = {}
        self._params = {}
        self._quality = {}
        # After the first correction by hand the program stops proposing
        self._by_hand = False
        self._events: "queue.Queue" = queue.Queue()
        self._connecting = False
        self._closing = False
        self._poll_job = None

        self._build_ui()
        self._poll_job = self.after(POLL_INTERVAL_MS, self._poll_events)

    def _build_ui(self):
        # Top bar
        top = ttk.Frame(self)
        top.pack(fill=tk.X, padx=10, pady=5)

        ttk.Button(top, text="< Voltar", command=self._go_back).pack(side=tk.LEFT)

        ttk.Label(top, text="Captura de Dados", font=("Helvetica", 14, "bold")).pack(side=tk.LEFT, padx=20)

        # Connection frame
        conn_frame = ttk.LabelFrame(self, text="Conexão", padding=10)
        conn_frame.pack(fill=tk.X, padx=10, pady=5)

        # Ways of reaching the device: through a serial-to-network bridge (it
        # waits for us, it calls us, or it speaks RFC 2217) or with a serial
        # cable plugged into this computer.
        self.kind_var = tk.StringVar(
            value=KIND_BY_SETTING.get(self.db.get_setting("conn_type"), KIND_NETWORK))
        kind = ttk.Combobox(conn_frame, textvariable=self.kind_var, state="readonly", width=22,
                            values=[KIND_NETWORK, KIND_LISTEN, KIND_RFC2217, KIND_SERIAL])
        kind.grid(row=0, column=0, padx=(0, 10))
        kind.bind("<<ComboboxSelected>>", lambda e: self._show_connection_fields())

        self.network_fields = ttk.Frame(conn_frame)
        ttk.Label(self.network_fields, text="IP:").pack(side=tk.LEFT)
        self.ip_var = tk.StringVar(value=self.db.get_setting("conn_ip", DEFAULT_HOST))
        ttk.Entry(self.network_fields, textvariable=self.ip_var, width=15).pack(side=tk.LEFT, padx=5)
        ttk.Label(self.network_fields, text="Porta:").pack(side=tk.LEFT, padx=(10, 0))
        self.port_var = tk.StringVar(value=self.db.get_setting("conn_port", str(DEFAULT_PORT)))
        ttk.Entry(self.network_fields, textvariable=self.port_var, width=8).pack(side=tk.LEFT, padx=5)
        self.network_hint = ttk.Label(self.network_fields, foreground="gray")
        self.network_hint.pack(side=tk.LEFT, padx=8)

        self.listen_fields = ttk.Frame(conn_frame)
        ttk.Label(self.listen_fields, text="Porta deste computador:").pack(side=tk.LEFT)
        self.listen_port_var = tk.StringVar(
            value=self.db.get_setting("conn_listen_port", str(DEFAULT_PORT)))
        ttk.Entry(self.listen_fields, textvariable=self.listen_port_var,
                  width=8).pack(side=tk.LEFT, padx=5)
        ttk.Label(self.listen_fields, text=KIND_HINT[KIND_LISTEN],
                  foreground="gray").pack(side=tk.LEFT, padx=8)

        self.serial_fields = ttk.Frame(conn_frame)
        ttk.Label(self.serial_fields, text="Porta serial:").pack(side=tk.LEFT)
        self.serial_var = tk.StringVar(value=self.db.get_setting("conn_serial_port"))
        self.serial_combo = ttk.Combobox(self.serial_fields, textvariable=self.serial_var,
                                         width=28)
        self.serial_combo.pack(side=tk.LEFT, padx=5)
        ttk.Button(self.serial_fields, text="Atualizar", width=9,
                   command=self._refresh_serial_ports).pack(side=tk.LEFT)
        ttk.Label(self.serial_fields, text="9600 baud, 8N2",
                  foreground="gray").pack(side=tk.LEFT, padx=8)

        self.connect_btn = ttk.Button(conn_frame, text="Conectar", command=self._toggle_connection)
        self.connect_btn.grid(row=0, column=2, padx=20)

        self.status_label = ttk.Label(conn_frame, text="Desconectado", foreground="red")
        self.status_label.grid(row=0, column=3, padx=10)
        self._show_connection_fields()

        # Log
        log_frame = ttk.LabelFrame(self, text="Log de Comunicação", padding=5)
        log_frame.pack(fill=tk.X, padx=10, pady=5)

        self.log_text = scrolledtext.ScrolledText(log_frame, height=5, font=("Courier", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.tag_config("info", foreground="blue")
        self.log_text.tag_config("block", foreground="purple")
        self.log_text.tag_config("error", foreground="red")

        # Blocks: one row per curve received, and the channel it will be saved as
        blocks_frame = ttk.LabelFrame(self, text="Blocos Recebidos", padding=5)
        blocks_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        # Curve of the selected block, to tell a good measurement from a failed
        # one. Fixed width, so the table cannot squeeze it.
        right = ttk.Frame(blocks_frame, width=440)
        right.pack(side=tk.RIGHT, fill=tk.Y, padx=(10, 0))
        right.pack_propagate(False)
        self.preview_label = ttk.Label(right, text="Selecione um bloco para ver a curva",
                                       font=("Helvetica", 10), wraplength=430, justify="left")
        self.preview_label.pack(anchor="w")
        self.preview = PPGCanvas(right, height=200)
        self.preview.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(blocks_frame)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        sequence_row = ttk.Frame(left)
        sequence_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(sequence_row, text="Sequência habitual das medidas:").pack(side=tk.LEFT)
        chosen = self.db.get_setting("capture_sequence", DEFAULT_SEQUENCE)
        if chosen not in SEQUENCES:
            chosen = DEFAULT_SEQUENCE
        self.sequence_var = tk.StringVar(value=SEQUENCES[chosen][0])
        self.sequence_combo = ttk.Combobox(
            sequence_row, textvariable=self.sequence_var, state="readonly", width=40,
            values=[title for title, _ in SEQUENCES.values()])
        self.sequence_combo.pack(side=tk.LEFT, padx=6)
        self.sequence_combo.bind("<<ComboboxSelected>>", lambda e: self._sequence_changed())

        columns = ("n", "exam", "sent", "to", "vo", "quality", "save")
        self.blocks_tree = ttk.Treeview(left, columns=columns, show="headings",
                                        height=6, selectmode="browse")
        for col, title, width, anchor in (
                ("n", "Bloco", 45, "center"), ("exam", "Nº", 55, "center"),
                ("sent", "Metadados", 80, "center"), ("to", "To (s)", 55, "center"),
                ("vo", "Vo (%)", 55, "center"), ("quality", "Qualidade", 75, "center"),
                ("save", "Salvar como", 110, "center")):
            self.blocks_tree.heading(col, text=title)
            self.blocks_tree.column(col, width=width, anchor=anchor)
        self.blocks_tree.tag_configure("left_out", foreground="#999999")
        self.blocks_tree.pack(fill=tk.BOTH, expand=True)
        self.blocks_tree.bind("<<TreeviewSelect>>", lambda e: self._show_selected_block())
        # Keys 1-4 file the selected block under a channel, 0 or Delete leaves it out
        for key, label in zip("1234", EXAM_CHANNELS):
            self.blocks_tree.bind(f"<Key-{key}>", lambda e, lb=label: self._assign_selected(lb))
        for key in ("<Key-0>", "<Delete>", "<BackSpace>"):
            self.blocks_tree.bind(key, lambda e: self._assign_selected(None))

        ttk.Label(left, text="Salvar o bloco selecionado como (teclas 1 a 4; 0 = não salvar):").pack(anchor="w", pady=(6, 2))
        assign = ttk.Frame(left)
        assign.pack(fill=tk.X)
        self._assign_buttons = []
        for label in EXAM_CHANNELS:
            b = ttk.Button(assign, text=LABEL_DESCRIPTIONS[label], width=8,
                           command=lambda lb=label: self._assign_selected(lb))
            b.pack(side=tk.LEFT, padx=2)
            self._assign_buttons.append(b)
        b = ttk.Button(assign, text="Não salvar", width=10,
                       command=lambda: self._assign_selected(None))
        b.pack(side=tk.LEFT, padx=(10, 2))
        self._assign_buttons.append(b)

        self.blocks_hint = ttk.Label(left, text="", foreground="#b35900", wraplength=600,
                                     justify="left")
        self.blocks_hint.pack(fill=tk.X, pady=(4, 0))

        # Save section
        save_frame = ttk.LabelFrame(self, text="Salvar Exame", padding=10)
        save_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(save_frame, text="Paciente:").grid(row=0, column=0, sticky='w')
        self.patient_var = tk.StringVar()
        self.patient_combo = ttk.Combobox(save_frame, textvariable=self.patient_var, width=35,
                                          state="readonly")
        self.patient_combo.grid(row=0, column=1, padx=5, sticky='w')
        self._refresh_patients()

        ttk.Button(save_frame, text="Novo Paciente...",
                   command=self._new_patient).grid(row=0, column=2, padx=5)

        ttk.Label(save_frame, text="Data do exame:").grid(row=0, column=3, padx=(15, 0))
        self.date_var = tk.StringVar(value=date.today().strftime("%d/%m/%Y"))
        ttk.Entry(save_frame, textvariable=self.date_var, width=11).grid(row=0, column=4, padx=5)

        ttk.Button(save_frame, text="Salvar Exame",
                   command=self._save_exam).grid(row=0, column=5, padx=15)

        ttk.Button(save_frame, text="Limpar",
                   command=self._clear_clicked).grid(row=0, column=6)

    def _log(self, msg, tag="info"):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{ts}] {msg}\n", tag)
        self.log_text.see(tk.END)

    # ================================================================
    # Connection
    # ================================================================

    def _show_connection_fields(self):
        kind = self.kind_var.get()
        wanted = {KIND_SERIAL: self.serial_fields,
                  KIND_LISTEN: self.listen_fields}.get(kind, self.network_fields)
        for fields in (self.network_fields, self.listen_fields, self.serial_fields):
            if fields is not wanted:
                fields.grid_forget()
        wanted.grid(row=0, column=1)
        self.network_hint.config(text=KIND_HINT.get(kind, ""))
        if kind == KIND_SERIAL:
            self._refresh_serial_ports()

    def _port_number(self, text):
        """A TCP port typed by the user, or None (with the reason logged)."""
        try:
            port = int(text.strip())
            if not 0 < port < 65536:
                raise ValueError
        except ValueError:
            self._log("Porta inválida: use um número entre 1 e 65535.", "error")
            return None
        return port

    def _refresh_serial_ports(self):
        ports = [device for device, _ in list_serial_ports()]
        self.serial_combo['values'] = ports
        if not self.serial_var.get() and ports:
            self.serial_var.set(ports[0])

    def _new_connection(self):
        """The connection the fields describe, or None (with the reason logged)."""
        if self.kind_var.get() == KIND_SERIAL:
            if not serial_available():
                self._log("Conexão serial indisponível: instale o pacote pyserial.", "error")
                return None
            port = self.serial_var.get().strip()
            if not port:
                self._log("Escolha a porta serial (com o adaptador USB conectado, "
                          "clique em Atualizar).", "error")
                return None
            self._log(f"Abrindo {port} (9600 baud, 8N2)...")
            return SerialConnection(port)

        if self.kind_var.get() == KIND_LISTEN:
            port = self._port_number(self.listen_port_var.get())
            if port is None:
                return None
            connection = TCPListener(port)
            connection.remember = {"conn_type": "listen", "conn_listen_port": str(port)}
            connection.on_peer = lambda peer: self._events.put(("peer", (connection, peer)))
            return connection

        host = self.ip_var.get().strip()
        port = self._port_number(self.port_var.get())
        if port is None:
            return None
        if not host:
            self._log("Informe o IP do conversor.", "error")
            return None
        if self.kind_var.get() == KIND_RFC2217:
            if not rfc2217_available():
                self._log("RFC 2217 indisponível: instale o pacote pyserial.", "error")
                return None
            self._log(f"Conectando a {host}:{port} por RFC 2217 (9600 baud, 8N2)...")
            connection = SerialConnection(rfc2217_url(host, port))
            connection.remember = {"conn_type": "rfc2217", "conn_ip": host,
                                   "conn_port": str(port)}
            return connection
        self._log(f"Conectando a {host}:{port}...")
        return TCPConnection(host, port)

    def _toggle_connection(self):
        if self._connecting:
            return
        if self.connection and self.connection.connected:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        connection = self._new_connection()
        if connection is None:
            return
        self._connecting = True
        self.connect_btn.config(state=tk.DISABLED)
        self.status_label.config(text="Conectando...", foreground="orange")

        heard = []

        def on_data(data):
            # The first byte from the device (it polls about once a second)
            # tells cabling and serial settings are right.
            if not heard:
                heard.append(True)
                self._events.put(("alive", connection))
            self.receiver.feed(data)

        connection.on_data = on_data
        announce = getattr(connection, "on_peer", None)
        if announce:
            def on_peer(peer):
                heard.clear()          # a bridge that calls again is checked again
                # Each call is a stream of its own: what the last one left
                # unfinished must not be completed with bytes of the next.
                self.receiver.flush_buffer()
                announce(peer)
            connection.on_peer = on_peer
        connection.on_disconnect = lambda: self._events.put(("lost", connection))
        connection.on_status = lambda msg: self._events.put(("error", msg))

        # Connecting can block for seconds (timeout); doing it here would
        # freeze the window.
        def worker():
            try:
                connection.connect()
            except Exception as exc:
                self._events.put(("connect_failed", str(exc)))
            else:
                self._events.put(("connected", connection))
                # A tela pode ter sido fechada enquanto conectava; nesse caso
                # ninguém mais vai ler a fila, e a conexão ficaria aberta.
                if self._closing:
                    connection.disconnect()

        threading.Thread(target=worker, daemon=True).start()

    def connect_if_known(self):
        """Connect straight away when an address has already worked before.

        The usual session is: open this screen, export from the device. Having
        to press Connect first is one step that is easy to forget.
        """
        if self.connection or self._connecting:
            return
        if self.kind_var.get() == KIND_SERIAL:
            known = self.serial_var.get() in [d for d, _ in list_serial_ports()]
        elif self.kind_var.get() == KIND_LISTEN:
            known = self.db.get_setting("conn_type") == "listen"
        else:
            known = bool(self.db.get_setting("conn_ip"))
        if known:
            self._toggle_connection()

    def _warn_silence(self, connection):
        """Connected for a while and not one byte: say what to check."""
        self._alive_job = None
        if self._closing or connection is not self.connection or self._heard is connection:
            return
        if isinstance(connection, TCPListener) and not connection.peer:
            self.status_label.config(text="Aguardando o conversor", foreground="orange")
            self._log("O conversor ainda não chamou. Confira no conversor: modo cliente TCP, "
                      "o IP deste computador e a porta acima; e se o firewall deste "
                      "computador deixa o programa receber conexões. Veja docs/CONEXAO.md.",
                      "error")
            return
        self.status_label.config(text="Conectado - sem sinal do aparelho", foreground="orange")
        self._log("Nenhum sinal do aparelho ainda. Confira: aparelho ligado, cabo, "
                  "9600 baud com 8 bits, sem paridade e 2 bits de parada, sem controle "
                  "de fluxo. Veja docs/CONEXAO.md.", "error")

    def _remember_connection(self, connection):
        """An address that worked is the one to offer next time."""
        try:
            if getattr(connection, "remember", None):
                self.db.set_settings(connection.remember)
            elif isinstance(connection, SerialConnection):
                self.db.set_settings({"conn_type": "serial",
                                      "conn_serial_port": connection.port})
            else:
                self.db.set_settings({"conn_type": "tcp", "conn_ip": connection.host,
                                      "conn_port": str(connection.port)})
        except Exception as exc:
            self._log(f"Não foi possível guardar o endereço: {exc}", "error")

    def _disconnect(self, log=True):
        connection, self.connection = self.connection, None
        if connection:
            connection.disconnect()
        self.receiver.flush_buffer()
        self._drain_events()
        self.connect_btn.config(text="Conectar")
        self.status_label.config(text="Desconectado", foreground="red")
        if connection and log:
            self._log("Desconectado")

    # ================================================================
    # Events coming from the network thread
    # ================================================================

    def _poll_events(self):
        self._poll_job = None
        if self._closing:
            return
        try:
            self._drain_events()
        finally:
            # An error while handling one event must not stop the screen
            # from hearing the device for the rest of the session.
            self._poll_job = self.after(POLL_INTERVAL_MS, self._poll_events)

    def _drain_events(self):
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                return
            if kind == "block":
                self._add_block(payload)
            elif kind == "connected":
                self._connecting = False
                if self._closing:
                    payload.disconnect()
                    continue
                if not payload.connected:
                    # O aparelho aceitou e fechou em seguida: o aviso de perda
                    # chegou antes deste evento e não pode ser ignorado.
                    payload.disconnect()
                    self.connect_btn.config(text="Conectar", state=tk.NORMAL)
                    self.status_label.config(text="Desconectado", foreground="red")
                    self._log("Conexão perdida logo após conectar", "error")
                    continue
                self.connection = payload
                if self._early_alive is payload:
                    # the device spoke before the screen had the connection
                    self._events.put(("alive", payload))
                self._early_alive = None
                self._remember_connection(payload)
                self.connect_btn.config(text="Desconectar", state=tk.NORMAL)
                if isinstance(payload, TCPListener):
                    here = " ou ".join(local_addresses()) or "o IP deste computador"
                    self.status_label.config(text="Aguardando o conversor", foreground="orange")
                    self._log(f"Aguardando o conversor chamar. No conversor: modo cliente "
                              f"TCP, servidor {here}, porta {payload.port}.")
                else:
                    self.status_label.config(text="Conectado", foreground="green")
                    self._log("Conectado - aguardando o aparelho...")
                self._alive_job = self.after(SILENCE_WARNING_MS, self._warn_silence, payload)
            elif kind == "alive":
                if payload is self.connection:
                    self.status_label.config(text="Conectado - aparelho detectado",
                                             foreground="green")
                    self._log("Aparelho detectado. Exporte o exame no aparelho.")
                    self._heard = payload
                elif self.connection is None:
                    self._early_alive = payload
            elif kind == "peer":
                connection, peer = payload
                if connection is self.connection:
                    if peer:
                        self.status_label.config(text="Conectado", foreground="green")
                        self._log(f"Conversor conectado ({peer}) - aguardando o aparelho...")
                        if self._alive_job:
                            self.after_cancel(self._alive_job)
                        self._heard = None
                        self._alive_job = self.after(SILENCE_WARNING_MS, self._warn_silence,
                                                     connection)
                    else:
                        self.status_label.config(text="Aguardando o conversor",
                                                 foreground="orange")
                        self._log("O conversor desconectou; aguardando chamar de novo.")
            elif kind == "connect_failed":
                self._connecting = False
                self.connect_btn.config(text="Conectar", state=tk.NORMAL)
                self.status_label.config(text="Desconectado", foreground="red")
                self._log(f"Erro: {payload}", "error")
            elif kind == "lost":
                if payload is self.connection:
                    self._disconnect(log=False)
                    self._log("Conexão perdida", "error")
            elif kind == "error":
                self._log(payload, "error")

    def _add_block(self, block: PPGBlock):
        if block.exam_number and any(
                other.exam_number == block.exam_number and other.samples == block.samples
                for other in self._pending_blocks):
            self._log(f"Medida #{block.exam_number} recebida de novo, igual à que já "
                      "está na lista: ignorada.")
            return
        self._pending_blocks.append(block)
        self._params[id(block)] = calculate_parameters(block)
        self._quality[id(block)] = assess_quality(block, self._params[id(block)])
        self._assigned[id(block)] = None
        self._propose()
        self._refresh_block_list(select=len(self._pending_blocks) - 1)
        mode = "" if _has_hw_metadata(block) else " | sem metadados"
        self._log(f"Bloco: medida "
                  f"{'#' + str(block.exam_number) if block.exam_number else 'sem número'}"
                  f" | {len(block.samples)} amostras{mode}", "block")

    def _sequence(self):
        for key, (title, channels) in SEQUENCES.items():
            if title == self.sequence_var.get():
                return key, channels
        return DEFAULT_SEQUENCE, SEQUENCES[DEFAULT_SEQUENCE][1]

    def _propose(self):
        """File the pending blocks by the usual sequence, unless corrected by hand."""
        if self._by_hand:
            return
        proposal = propose_channels(self._pending_blocks, self._sequence()[1])
        for block, channel in zip(self._pending_blocks, proposal):
            self._assigned[id(block)] = channel

    def _sequence_changed(self):
        self.db.set_setting("capture_sequence", self._sequence()[0])
        self._by_hand = False
        self._propose()
        self._refresh_block_list()

    # ================================================================
    # Patients / saving
    # ================================================================

    def _refresh_patients(self):
        patients = self.db.list_patients()
        self._patients_map = {}
        values = []
        for p in patients:
            display = f"{p.full_name} (ID: {p.id})"
            values.append(display)
            self._patients_map[display] = p.id
        self.patient_combo['values'] = values

    def select_patient(self, patient):
        """Pre-select a patient in the combo box."""
        display = f"{patient.full_name} (ID: {patient.id})"
        if display in self._patients_map:
            self.patient_var.set(display)

    def _new_patient(self):
        from .patient_form import PatientFormDialog

        def on_save(patient):
            self._refresh_patients()
            self.select_patient(patient)
        PatientFormDialog(self, self.db, on_save=on_save)

    def _refresh_block_list(self, select: Optional[int] = None):
        if select is None:
            select = self._selected_index()
        self.blocks_tree.delete(*self.blocks_tree.get_children())
        left_out = 0
        for idx, block in enumerate(self._pending_blocks):
            params = self._params.get(id(block))
            label = self._assigned.get(id(block))
            tags = ()
            if label is None:
                tags, left_out = ("left_out",), left_out + 1
            sent = "sim" if _has_hw_metadata(block) else "não *"
            self.blocks_tree.insert("", tk.END, iid=str(idx), tags=tags, values=(
                idx + 1,
                f"#{block.exam_number}" if block.exam_number else "-",
                sent,
                f"{params.To:.1f}" if params else "-",
                f"{params.Vo:.1f}" if params else "-",
                self._quality[id(block)].verdict,
                LABEL_DESCRIPTIONS[label] if label is not None else NOT_SAVED,
            ))
        if self._pending_blocks:
            select = min(select if select is not None else 0, len(self._pending_blocks) - 1)
            self.blocks_tree.selection_set(str(select))
            self.blocks_tree.see(str(select))

        hints = []
        missing = [LABEL_DESCRIPTIONS[lb] for lb in EXAM_CHANNELS
                   if lb not in self._assigned.values()]
        if self._pending_blocks and missing:
            hints.append("Sem bloco para: " + ", ".join(missing) + ".")
        if left_out:
            hints.append(f"{left_out} bloco(s) fora do exame (em cinza). O aparelho não "
                         "informa o membro: confira pela ordem das medidas (coluna Nº).")
        to_repeat = [str(i + 1) for i, b in enumerate(self._pending_blocks)
                     if self._assigned.get(id(b)) is not None
                     and self._quality[id(b)].verdict == REPEAT]
        if to_repeat:
            hints.append("Medida a repetir (bloco " + ", ".join(to_repeat) + "): selecione "
                         "o bloco para ver o motivo.")
        if any(not _has_hw_metadata(b) for b in self._pending_blocks):
            hints.append("* sem metadados utilizáveis do aparelho.")
        self.blocks_hint.config(text=" ".join(hints))
        self._show_selected_block()

    def _selected_index(self) -> Optional[int]:
        selection = self.blocks_tree.selection()
        return int(selection[0]) if selection else None

    def _show_selected_block(self):
        idx = self._selected_index()
        if idx is None or idx >= len(self._pending_blocks):
            self.preview.clear()
            self.preview_label.config(text="Selecione um bloco para ver a curva")
            return
        block = self._pending_blocks[idx]
        params = self._params.get(id(block))
        # The block's own label is only the low byte of the measurement
        # number: the curve is titled by where it will be saved.
        label = self._assigned.get(id(block))
        self.preview.plot_block(
            block, params,
            title=LABEL_DESCRIPTIONS[label] if label is not None else "fora do exame")
        detail = (f"To {params.To:.1f} s · Vo {params.Vo:.1f}%" if params
                  else "parâmetros não calculados")
        quality = self._quality[id(block)]
        self.preview_label.config(
            text=f"Bloco {idx + 1} ({len(block.samples)} amostras): {detail}\n"
                 f"Qualidade: {quality.verdict}. {quality.summary()}")

    def _assign_selected(self, label: Optional[int]):
        """File the selected block under a channel, or leave it out of the exam."""
        idx = self._selected_index()
        if idx is None:
            return
        block = self._pending_blocks[idx]
        self._by_hand = True
        if label is not None:
            # One curve per channel: whoever had this channel gives it up.
            for other in self._pending_blocks:
                if other is not block and self._assigned.get(id(other)) == label:
                    self._assigned[id(other)] = None
        self._assigned[id(block)] = label
        self._refresh_block_list(select=idx)

    def _save_exam(self):
        if not self._pending_blocks:
            messagebox.showwarning("Sem dados", "Nenhum bloco recebido para salvar.", parent=self)
            return

        patient_display = self.patient_var.get()
        patient_id = self._patients_map.get(patient_display)
        if not patient_id:
            messagebox.showwarning("Paciente", "Selecione um paciente.", parent=self)
            return

        from .patient_form import parse_date
        exam_date = parse_date(self.date_var.get())
        if exam_date is None:
            messagebox.showwarning("Data inválida", "Data do exame no formato DD/MM/AAAA.",
                                   parent=self)
            return
        if exam_date > date.today():
            messagebox.showwarning("Data inválida", "A data do exame está no futuro.",
                                   parent=self)
            return

        # Each block goes in under the channel chosen in the list.
        chosen = [b for b in self._pending_blocks if self._assigned.get(id(b)) is not None]
        if not chosen:
            messagebox.showwarning(
                "Sem blocos",
                "Nenhum bloco está marcado para salvar. Selecione um bloco e escolha "
                "o canal em \"Salvar o bloco selecionado como\".", parent=self)
            return
        blocks = [b.with_label(self._assigned[id(b)]) for b in chosen]
        if not self._confirm_proposal(chosen):
            return
        # Kept alive until the end: what is not in here arrived afterwards.
        present = list(self._pending_blocks)
        known = {id(b) for b in present}

        without_hw = [b.label_desc for b in blocks if not _has_hw_metadata(b)]
        if without_hw and not messagebox.askyesno(
                "Sem metadados do aparelho",
                "Estes canais chegaram sem metadados do aparelho, ou com metadados que "
                "não batem com a curva:\n  "
                + ", ".join(without_hw) + "\n\n"
                "Eles serão analisados no modo somente software, que concorda bem "
                "menos com o laudo do aparelho. Reexportar o exame costuma resolver.\n\n"
                "Salvar mesmo assim?", parent=self):
            return

        try:
            exam = self.db.save_exam_with_blocks(patient_id, blocks, exam_date)
        except Exception as e:
            self._log(f"Erro ao salvar: {e}", "error")
            messagebox.showerror("Erro", f"O exame não foi salvo:\n{e}", parent=self)
            return

        self._log(f"Exame salvo: {len(blocks)} canais")

        for b in chosen:
            self._forget(b)
        self._drain_events()            # blocks that arrived while saving
        self._refresh_block_list()

        new_arrivals = [b for b in self._pending_blocks if id(b) not in known]
        if new_arrivals:
            messagebox.showinfo(
                "Salvo",
                f"Exame salvo com {len(blocks)} canais.\n\n"
                f"Chegaram mais {len(new_arrivals)} bloco(s) enquanto salvava; "
                "eles continuam na lista.", parent=self)
            return
        left_out = len(self._pending_blocks)
        if left_out and not messagebox.askyesno(
                "Salvo",
                f"Exame salvo com {len(blocks)} canais.\n\n"
                f"Ficaram {left_out} bloco(s) fora do exame. Descartá-los?", parent=self):
            return
        if not left_out:
            messagebox.showinfo("Salvo", f"Exame salvo com {len(blocks)} canais.", parent=self)
        self._drain_events()
        if any(id(b) not in known for b in self._pending_blocks):
            # A block arrived with the notice open: only the ones the user
            # agreed to discard go away.
            for b in present:
                self._forget(b)
            self._refresh_block_list()
            return
        self._clear_blocks(log=False, drain=False)

        if self.on_exam_saved:
            self.on_exam_saved(exam)

    def _confirm_proposal(self, chosen: List[PPGBlock]) -> bool:
        """Show the proposed filing when the order of the measurements cannot settle it.

        The device says nothing about the limb. With exactly the measurements
        of the sequence, in a row, the order is enough; otherwise (one more,
        one less, a gap in the numbers) the proposal may be wrong and is shown
        before anything is saved. Not asked after a correction by hand: the
        filing has been looked at.
        """
        if self._by_hand:
            return True
        expected = len(self._sequence()[1])
        numbers = sorted(b.exam_number for b in chosen if b.exam_number)
        reasons = []
        if len(self._pending_blocks) > expected:
            reasons.append("há mais blocos recebidos do que medidas na sequência")
        if len(chosen) < expected:
            reasons.append(f"a sequência tem {expected} medidas e só {len(chosen)} "
                           "será(ão) salva(s)")
        if len(numbers) != len(chosen) or any(b - a != 1 for a, b in zip(numbers, numbers[1:])):
            reasons.append("a numeração das medidas não é seguida")
        if not reasons:
            return True
        lines = []
        for b in sorted(self._pending_blocks, key=lambda b: b.exam_number or 0):
            label = self._assigned.get(id(b))
            number = f"#{b.exam_number}" if b.exam_number else "sem número"
            lines.append(f"  {number}: "
                         f"{LABEL_DESCRIPTIONS[label] if label is not None else NOT_SAVED}")
        return messagebox.askyesno(
            "Confira a associação",
            "O aparelho não informa o membro nem o garrote: a associação abaixo é uma "
            "proposta pela ordem das medidas, e aqui " + "; ".join(reasons) + ".\n\n"
            + "\n".join(lines) + "\n\nEstá certa? (Não: volta para corrigir na lista.)",
            parent=self)

    def _forget(self, block: PPGBlock):
        self._pending_blocks = [b for b in self._pending_blocks if b is not block]
        self._assigned.pop(id(block), None)
        self._params.pop(id(block), None)
        self._quality.pop(id(block), None)

    def _clear_clicked(self):
        self._drain_events()
        if self._pending_blocks and not messagebox.askyesno(
                "Limpar blocos",
                f"Descartar {len(self._pending_blocks)} bloco(s) recebido(s) e não "
                "salvo(s)?", default="no", icon="warning", parent=self):
            return
        self._clear_blocks()

    def _clear_blocks(self, log=True, drain=True):
        if drain:
            self._drain_events()
        self._pending_blocks.clear()
        self._assigned.clear()
        self._params.clear()
        self._quality.clear()
        self._by_hand = False
        self.receiver.clear()
        self._refresh_block_list()
        if log:
            self._log("Blocos limpos")

    def confirm_leave(self) -> bool:
        """Ask before throwing away received blocks. Also used on window close."""
        self._drain_events()
        return not self._pending_blocks or messagebox.askyesno(
            "Blocos não salvos",
            f"Há {len(self._pending_blocks)} bloco(s) recebido(s) e não salvo(s).\n"
            "Sair e descartá-los?", parent=self)

    def _go_back(self):
        if not self.confirm_leave():
            return
        self._disconnect()
        if self.on_back:
            self.on_back()

    def destroy(self):
        self._closing = True
        if self._alive_job is not None:
            try:
                self.after_cancel(self._alive_job)
            except tk.TclError:
                pass
            self._alive_job = None
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        connection, self.connection = self.connection, None
        if connection:
            connection.disconnect()
        # Uma conexão que ficou pronta e ainda não tinha sido adotada pela tela.
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "connected":
                payload.disconnect()
        super().destroy()


def _has_hw_metadata(block: PPGBlock) -> bool:
    """Whether the block will be analysed with the device's own values."""
    return hardware_metadata_usable(block) and bool(block.hw_To_samples)
