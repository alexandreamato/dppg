# D-PPG Manager

**Open-source, cross-platform software for the Elcat Vasoquant 1000 digital photoplethysmography device.**

*Dr. Alexandre Amato — [Instituto Amato de Medicina Avancada](https://software.amato.com.br)*

> **Research use only.** D-PPG Manager is research software. It has not been regularized as software as a medical device with ANVISA (RDC 657/2022), nor cleared or approved by any other regulatory agency, and it must not be used for diagnosis or clinical decision-making.
>
> **Not affiliated with ELCAT GmbH.** Vasoquant, vasoview and VASOSCREEN are names of ELCAT GmbH products, used here only to identify compatible hardware. This project contains no source code, binaries, documentation or graphics of the manufacturer, and the manufacturer has not endorsed it.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![Platform](https://img.shields.io/badge/Platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey)

---

## Overview

The Elcat Vasoquant 1000 is a digital photoplethysmography (D-PPG) device used for non-invasive venous function assessment. Its companion software runs only on Windows, and the manufacturer lists the device as end-of-life.

**D-PPG Manager** is an independent, open-source implementation that interoperates with the device's data-export protocol and reproduces the standard D-PPG parameters. It runs on macOS, Windows, and Linux.

### Key Features

- **Device data export** — receives exams exported by the Vasoquant 1000 through a serial cable (USB adapter) or a serial-to-WiFi bridge
- **5 standard parameters** — To, Th, Ti, Vo, Fo (agreement assessed against official Vasoscreen reports)
- **3 novel analyses** — exponential time constant (tau), bilateral asymmetry index, quantified tourniquet effect
- **Patient management** — SQLite database with exam history
- **PDF reports** — research reports with waveforms, parameter tables and radar charts
- **Exam comparison** — two exams of the same patient side by side (curves overlaid, change in To and Vo, grade before and after), on screen, as PDF or printed
- **Research-use notice** — shown in the app window, in the About dialog and on every PDF report
- **Standalone executable** — ~88 MB, no Python required

### Capturing an Exam

Every curve exported by the device appears as a row. The device does not say which limb
a curve belongs to, nor whether a tourniquet was on: the program **proposes** the channel
from the usual order of the measurements (chosen on the capture screen), giving the
sequence to the newest measurements and leaving older ones out. Selecting a row shows
its curve; one click files any block under another channel or leaves it out of the exam.
When the order alone cannot settle the filing (one measurement more or less than the
sequence, a gap in the numbers), the proposal is shown for confirmation before saving.
The converter address that worked is remembered for the next session.

The report can be saved as PDF or sent straight to a printer.

### Data Safety and Research Export

- **Safety copies.** Once a day, when the application starts, the database is copied to a
  `Backups` folder beside it (the last 14 copies are kept). *File → Make a safety copy*
  saves a verified copy anywhere. To restore, close the application and put a copy back
  in place of `dppg_manager.db`. The copies contain patient data.
- **Research table.** *File → Export all exams (CSV)* writes one row per stored curve,
  with the parameters computed by the running version, the grade and the analysis mode.
  Names and document numbers are left out unless asked for.
- **Evolution.** For a patient with more than one exam, the exam screen shows To, Vo and
  grade of every exam side by side.

### Diagnostic Parameters

| Parameter | Description | Unit |
|-----------|-------------|------|
| **To** | Venous refilling time | seconds |
| **Th** | Half-amplitude time | seconds |
| **Ti** | Initial inflow time (adaptive linear extrapolation) | seconds |
| **Vo** | Venous pump power | % |
| **Fo** | Venous pump capacity (curve integral) | %*s |
| **tau** | Exponential time constant (recovery curve fit) | seconds |

### Venous Function Classification

| Grade | To | Interpretation |
|-------|:--:|----------------|
| Normal | > 25 s | Normal venous function |
| Grade I | > 20 s up to 25 s | Mild insufficiency |
| Grade II | > 10 s up to 20 s | Moderate insufficiency |
| Grade III | <= 10 s | Severe insufficiency |

## Screenshots

*Coming soon*

## Download

Standalone executables — no Python required:

| Platform | Download | Size |
|----------|----------|------|
| **Windows** | [DPPG-Manager-Windows.zip](https://github.com/alexandreamato/dppg/releases/latest/download/DPPG-Manager-Windows.zip) | ~56 MB |
| **macOS** | [DPPG-Manager-macOS.zip](https://github.com/alexandreamato/dppg/releases/latest/download/DPPG-Manager-macOS.zip) | ~86 MB |

> **macOS**: from version 1.5.0 the application is signed and notarized (`scripts/sign_macos.sh`) and opens with a double click. For earlier versions, right-click the app and select "Open" on first launch.

See all releases: [github.com/alexandreamato/dppg/releases](https://github.com/alexandreamato/dppg/releases)

## Installation from Source

```bash
git clone https://github.com/alexandreamato/dppg.git
cd dppg
pip install -r requirements.txt
python3 dppg_manager.py
```

### Requirements

- Python 3.10+
- numpy >= 1.20
- scipy >= 1.7
- matplotlib >= 3.5
- reportlab >= 4.0
- sqlalchemy >= 2.0
- pyserial >= 3.5 (serial cable and RFC 2217 connections)
- pillow >= 9.0
- Pillow
- tkinter (included with Python)

### Building from Source

```bash
pip install pyinstaller
pyinstaller dppg_manager.spec --clean --noconfirm
```

The database is stored in `~/Documents/DPPG Manager/`.

### Running the Tests

```bash
pip install pytest pypdf
python -m pytest tests
```

The tests use synthetic signals only. Set `DPPG_MANAGER_DB=/path/to/file.db` to run the
application against a throwaway database instead of the real one.

The packaged application can check itself, which is how the release build verifies that
nothing it needs was left out of the bundle:

```bash
"dist/DPPG Manager.app/Contents/MacOS/DPPG Manager" --self-test   # macOS
python dppg_manager.py --self-test                                # from source
```

## Hardware Setup

The device exports exams through an RS-232 serial port, as if to a serial printer:
**9600 baud, 8 data bits, no parity, 2 stop bits (8N2), no flow control**.

These are the ways to bring that stream to the computer, chosen on the capture screen:

| Connection | Needs | Notes |
|------------|-------|-------|
| **Serial cable (USB)** | a USB-to-RS-232 adapter | pick the port; the software sets 9600 8N2 |
| **Network (WiFi / TCP)** | a serial-to-network bridge set as a transparent TCP server | the author uses a TGY Cyber WS1C, port 1100 |
| **Network (bridge calls)** | a bridge set as a transparent TCP client | the software listens on a port of the computer |
| **Network (RFC 2217)** | a bridge that speaks RFC 2217 | the software sets 9600 8N2 on the bridge |

Any brand of bridge works as long as it offers one of these three modes. The device's serial
output is a 3.5 mm stereo jack; its own cable ends in a female DB9 for a PC-style port.

A few seconds after connecting, the screen reports whether the device was detected, before
any exam is exported.

**[docs/CONEXAO.md](docs/CONEXAO.md)** explains how to replicate either setup: bridge
configuration, cabling, alternatives (Raspberry Pi with `socat` or `ser2net`) and a
troubleshooting table. It is written in Portuguese, with an English summary.

## How It Works

### Communication Protocol

The software receives data through the device's printer-emulation export protocol
(RS-232, 9600 baud, 8N2, or the same stream over a WiFi-to-serial bridge):

1. Device sends **DLE** (0x10) to check if "printer" is online
2. Software responds with **ACK** (0x06)
3. User exports exam on the device
4. Device transmits binary packet: one-byte label (the low byte of the measurement number) + raw PPG samples (4 Hz, 16-bit LE) + hardware-computed metadata. The device does not say which limb a curve belongs to: the capture screen files the curves by the usual sequence of measurements, and the user corrects by hand
5. Software responds with **ACK** to confirm receipt

### Signal Processing

The parameter definitions were derived from analysis of the original software and implemented independently; no code of the original software is included. Key points:

- The original calculations use **integer arithmetic**
- **Ti** uses adaptive linear extrapolation (3s or 6s window), not threshold crossing
- **Fo** is a true curve integral with trapezoidal correction, not Vo x Th

### Validation

The five standard parameters were validated against the official Vasoscreen
reports, with 95% confidence intervals. Agreement was assessed on the 37 captured
measurements for which the raw signal was available (reported 2023 to 2026); a
reference cohort of 226 reports from 57 patients (reported 2014 to 2026) was used
for the descriptive statistics.

| Mode | Mean Error (95% CI) | Grade Agreement (95% CI) |
|------|:----------:|:---------------:|
| Hardware-assisted | 1.5% (1.0–2.3) | 92% (79–97) |
| Software-only | 13.4% (11.2–15.9) | 46% (31–62) |

In hardware-assisted mode the software reads the device's own landmarks
(including the venous refilling time the firmware serializes in the export
metadata) and reproduces the official parameters; software-only mode
reconstructs the landmarks from the raw signal and is a contingency for data
that lack metadata. The full validation is reproducible from the released
scripts:

```bash
python3 validation/run_validation.py      # agreement + 95% CIs for every reported figure
python3 validation/to_recoverability.py   # shows the refilling-time endpoint is device/operator-supplied
```

> Patient-level signals are not distributed (ethics restriction); the scripts
> run against the institutional dataset and the de-identified reference values.

## Novel Analyses

### Exponential Time Constant (tau)

Fits `V(t) = A * exp(-t/tau) + C` to the recovery curve. Larger tau = slower refilling = better venous function.

### Bilateral Asymmetry Index

Quantifies inter-limb differences: `A = |P_left - P_right| / max(P_left, P_right) * 100%`

- \> 20% = significant asymmetry
- \> 40% = highly significant

### Quantified Tourniquet Effect

Expresses tourniquet response as percentage change:

- Positive (improvement) = superficial venous reflux
- Negative (worsening) = deep venous insufficiency

A change counts as significant only when the absolute To difference exceeds 3 s **and** the
relative change exceeds 15%. The same rule drives the diagnosis text, the on-screen panel
and the PDF.

### Comparison of Two Exams

The **Comparar** button on the exam screen overlays the curves of two exams of the same
patient, aligned at the peak, and lists the change in To and Vo and the grade before and
after for each limb and condition. A change in To is called relevant by the same rule as the
tourniquet (more than 3 s and more than 15%). This limit has **not** been validated for
follow-up: the day-to-day repeatability of the measurement was not studied.

## Project Structure

```
dppg/
├── dppg_manager.py              # Main application entry point
├── dppg_manager.spec             # PyInstaller build spec
├── requirements.txt              # Python dependencies
├── src/
│   ├── analysis.py               # Signal processing & parameter calculation
│   ├── models.py                 # Data models (PPGBlock, PPGParameters)
│   ├── protocol.py               # Vasoquant binary protocol parser
│   ├── config.py                 # Constants & configuration
│   ├── exporters.py              # CSV/JSON export
│   ├── gui/
│   │   ├── app.py                # Main GUI application
│   │   ├── exam_view.py          # Exam visualization
│   │   ├── capture_view.py       # Live data capture
│   │   ├── patient_list.py       # Patient management
│   │   ├── report_editor.py      # Report editing
│   │   └── widgets.py            # Custom widgets (ParametersTable, etc.)
│   ├── diagnosis/
│   │   ├── classifier.py         # Venous function grading
│   │   └── text_generator.py     # Automated diagnostic text
│   ├── report/
│   │   ├── pdf_generator.py      # PDF report generation
│   │   ├── chart_renderer.py     # Matplotlib charts for reports
│   │   └── templates.py          # Report text templates
│   └── db/
│       └── schema.py             # SQLAlchemy database schema
├── validation/                   # Reproducible validation harness
├── tests/                        # Automated tests (synthetic signals only)
└── dppg_reader.py                # Legacy standalone reader
```

## Citation

If you use this software in your research, please cite:

> Amato ACM. Open-source digital photoplethysmography software with bilateral asymmetry analysis for the Elcat Vasoquant 1000: interoperability and validation. 2026.

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.

## Author

**Dr. Alexandre Amato, MD, PhD**
Instituto Amato de Medicina Avancada
Sao Paulo, Brazil
[software.amato.com.br](https://software.amato.com.br)

## Disclaimer

THIS SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED. THE AUTHOR ASSUMES NO RESPONSIBILITY OR LIABILITY FOR ANY USE OR MISUSE OF THIS SOFTWARE.

This software is provided for research and educational purposes only. It is **not** a certified or registered medical device and has not been approved by any regulatory agency (ANVISA, FDA, CE, or equivalent). It must not be used as the sole basis for clinical decisions.

The author is not responsible for:
- Any clinical outcomes resulting from the use of this software
- Misuse, improper configuration, or use outside intended scope
- Data loss, equipment damage, or any direct or indirect damages
- Use of this software in jurisdictions where it may not comply with local regulations

Clinical decisions should always be made by qualified healthcare professionals using validated and certified diagnostic tools. Users assume all risk associated with the use of this software.
