"""Capture view - data acquisition from the Vasoquant 1000 device."""

import queue
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from datetime import date, datetime
from typing import Optional, Callable, List

from ..db.operations import DatabaseOps
from ..db.schema import Exam, Patient
from ..analysis import hardware_metadata_usable
from ..capture.connection import TCPConnection
from ..capture.receiver import DataReceiver
from ..models import PPGBlock
from ..config import DEFAULT_HOST, DEFAULT_PORT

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

        ttk.Label(conn_frame, text="IP:").grid(row=0, column=0)
        self.ip_var = tk.StringVar(value=self.db.get_setting("conn_ip", DEFAULT_HOST))
        ttk.Entry(conn_frame, textvariable=self.ip_var, width=15).grid(row=0, column=1, padx=5)

        ttk.Label(conn_frame, text="Porta:").grid(row=0, column=2, padx=(10, 0))
        self.port_var = tk.StringVar(value=self.db.get_setting("conn_port", str(DEFAULT_PORT)))
        ttk.Entry(conn_frame, textvariable=self.port_var, width=8).grid(row=0, column=3, padx=5)

        self.connect_btn = ttk.Button(conn_frame, text="Conectar", command=self._toggle_connection)
        self.connect_btn.grid(row=0, column=4, padx=20)

        self.status_label = ttk.Label(conn_frame, text="Desconectado", foreground="red")
        self.status_label.grid(row=0, column=5, padx=10)

        # Log
        log_frame = ttk.LabelFrame(self, text="Log de Comunicação", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.log_text = scrolledtext.ScrolledText(log_frame, height=8, font=("Courier", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.tag_config("info", foreground="blue")
        self.log_text.tag_config("block", foreground="purple")
        self.log_text.tag_config("error", foreground="red")

        # Blocks list
        blocks_frame = ttk.LabelFrame(
            self, text="Blocos Recebidos (selecione para salvar só alguns)", padding=5)
        blocks_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.blocks_listbox = tk.Listbox(blocks_frame, height=6, font=("Courier", 10),
                                         selectmode=tk.EXTENDED)
        self.blocks_listbox.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)

        sb = ttk.Scrollbar(blocks_frame, orient=tk.VERTICAL, command=self.blocks_listbox.yview)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.blocks_listbox.config(yscrollcommand=sb.set)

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
                   command=self._clear_blocks).grid(row=0, column=6)

    def _log(self, msg, tag="info"):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{ts}] {msg}\n", tag)
        self.log_text.see(tk.END)

    # ================================================================
    # Connection
    # ================================================================

    def _toggle_connection(self):
        if self._connecting:
            return
        if self.connection and self.connection.connected:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        host = self.ip_var.get().strip()
        try:
            port = int(self.port_var.get().strip())
            if not 0 < port < 65536:
                raise ValueError
        except ValueError:
            self._log("Porta inválida: use um número entre 1 e 65535.", "error")
            return
        if not host:
            self._log("Informe o IP do conversor.", "error")
            return

        self._log(f"Conectando a {host}:{port}...")
        self._connecting = True
        self.connect_btn.config(state=tk.DISABLED)
        self.status_label.config(text="Conectando...", foreground="orange")

        connection = TCPConnection(host, port)
        connection.on_data = self.receiver.feed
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
        self._drain_events()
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
                self.connect_btn.config(text="Desconectar", state=tk.NORMAL)
                self.status_label.config(text="Conectado", foreground="green")
                self._log("Conectado - aguardando dados...")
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
        self._pending_blocks.append(block)
        self.blocks_listbox.insert(
            tk.END, self._block_line(len(self._pending_blocks), block))
        mode = "" if _has_hw_metadata(block) else " | sem metadados"
        self._log(f"Bloco: {block.label_desc} | {len(block.samples)} amostras | "
                  f"{'#' + str(block.exam_number) if block.exam_number else 'sem num'}{mode}",
                  "block")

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

    @staticmethod
    def _block_line(idx: int, block: PPGBlock) -> str:
        exam_str = f"#{block.exam_number} " if block.exam_number else ""
        mode = "" if _has_hw_metadata(block) else "  [sem metadados]"
        return f"Bloco {idx}: {exam_str}{block.label_desc} - {len(block.samples)} amostras{mode}"

    def _refresh_block_list(self):
        self.blocks_listbox.delete(0, tk.END)
        for idx, block in enumerate(self._pending_blocks, 1):
            self.blocks_listbox.insert(tk.END, self._block_line(idx, block))

    def _save_exam(self):
        if not self._pending_blocks:
            messagebox.showwarning("Sem dados", "Nenhum bloco recebido para salvar.", parent=self)
            return

        patient_display = self.patient_var.get()
        patient_id = self._patients_map.get(patient_display)
        if not patient_id:
            messagebox.showwarning("Paciente", "Selecione um paciente.", parent=self)
            return

        try:
            exam_date = datetime.strptime(self.date_var.get().strip(), "%d/%m/%Y").date()
        except ValueError:
            messagebox.showwarning("Data inválida", "Data do exame no formato DD/MM/AAAA.",
                                   parent=self)
            return
        if exam_date > date.today():
            messagebox.showwarning("Data inválida", "A data do exame está no futuro.",
                                   parent=self)
            return

        # Get selected blocks or all
        selection = self.blocks_listbox.curselection()
        if selection:
            blocks = [self._pending_blocks[i] for i in selection]
        else:
            blocks = list(self._pending_blocks)

        # One exam holds one curve per channel; two would silently hide one.
        seen = set()
        repeated = sorted({b.label_desc for b in blocks
                           if b.label_byte in seen or seen.add(b.label_byte)})
        if repeated:
            messagebox.showwarning(
                "Canais repetidos",
                "Há mais de um bloco para: " + ", ".join(repeated) + ".\n\n"
                "Selecione na lista apenas um bloco por canal e salve de novo.",
                parent=self)
            return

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

        # Only what was saved leaves the list. Blocks that were not selected, or
        # that arrived while saving, stay here to be saved as another exam.
        saved = {id(b) for b in blocks}
        self._pending_blocks = [b for b in self._pending_blocks if id(b) not in saved]
        self._drain_events()
        self._refresh_block_list()

        remaining = len(self._pending_blocks)
        if remaining:
            messagebox.showinfo(
                "Salvo",
                f"Exame salvo com {len(blocks)} canais.\n\n"
                f"Ainda há {remaining} bloco(s) não salvo(s) na lista.", parent=self)
            return
        messagebox.showinfo("Salvo", f"Exame salvo com {len(blocks)} canais.", parent=self)
        self._drain_events()
        if self._pending_blocks:  # chegou um bloco enquanto o aviso estava aberto
            self._refresh_block_list()
            return

        if self.on_exam_saved:
            self.on_exam_saved(exam)

    def _clear_blocks(self, log=True):
        self._drain_events()
        self._pending_blocks.clear()
        self.receiver.clear()
        self.blocks_listbox.delete(0, tk.END)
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
