"""Sending a PDF to a printer.

macOS and Linux print through CUPS (`lp`), which lets the printer and the number
of copies be chosen. Windows hands the file to the program registered for PDF,
which prints it on the default printer.
"""
import os
import subprocess
import sys
from typing import List, Optional

_C_LOCALE = {**os.environ, "LC_ALL": "C", "LANG": "C"}  # lpstat answers in English


def can_choose_printer() -> bool:
    return sys.platform != "win32"


def list_printers() -> List[str]:
    """Names of the printers CUPS knows about (empty on Windows or on error)."""
    if not can_choose_printer():
        return []
    try:
        out = subprocess.run(["lpstat", "-e"], capture_output=True, text=True,
                             env=_C_LOCALE, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def default_printer() -> Optional[str]:
    if not can_choose_printer():
        return None
    try:
        out = subprocess.run(["lpstat", "-d"], capture_output=True, text=True,
                             env=_C_LOCALE, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    # "system default destination: NAME"; "no system default destination" otherwise
    if ":" not in out:
        return None
    return out.split(":", 1)[1].strip() or None


def print_pdf(path: str, printer: Optional[str] = None, copies: int = 1) -> None:
    """Queue the PDF for printing. Raises RuntimeError with the reason on failure."""
    if sys.platform == "win32":
        try:
            os.startfile(path, "print")  # noqa: S606  (Windows only)
        except OSError as exc:
            raise RuntimeError(
                "O Windows não tem um programa configurado para imprimir PDF "
                f"({exc}). Gere o PDF e imprima pelo leitor de PDF.") from exc
        return

    command = ["lp", "-n", str(max(1, int(copies)))]
    if printer:
        command += ["-d", printer]
    command.append(path)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Não foi possível chamar o sistema de impressão: {exc}") from exc
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "A impressora recusou o trabalho.")


def open_file(path: str) -> None:
    """Open a file (or show a folder) with the program the system uses for it."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606  (Windows only)
    elif sys.platform == "darwin":
        subprocess.run(["open", path], check=False, timeout=15)
    else:
        subprocess.run(["xdg-open", path], check=False, timeout=15)
