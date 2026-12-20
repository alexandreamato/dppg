# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for D-PPG Manager."""

import sys
import os

block_cipher = None

# Stripping symbols saves space on macOS and Linux. On Windows it damages the
# DLLs and the application stops at an "Error" box before it starts.
# Signing is optional and only for macOS: scripts/sign_macos.sh sets the
# identity. Without it the application is built unsigned, as in the CI.
CODESIGN_IDENTITY = os.environ.get('DPPG_CODESIGN_IDENTITY') or None
ENTITLEMENTS = 'packaging/entitlements.plist' if CODESIGN_IDENTITY else None

STRIP = sys.platform != 'win32'

# One source for the version: the bundle must never disagree with the code.
import re
with open(os.path.join('src', '__init__.py'), encoding='utf-8') as _f:
    APP_VERSION = re.search(r'__version__ = "([^"]+)"', _f.read()).group(1)

# Aggressive exclusions — Anaconda bundles too much
EXCLUDES = [
    # ML/AI
    'torch', 'torchvision', 'torchaudio', 'transformers', 'tensorflow',
    'keras', 'sklearn', 'scikit-learn',
    # Cloud/web
    'botocore', 'boto3', 'google', 'googleapiclient', 'google_auth_oauthlib',
    'google_auth_httplib2', 's3transfer', 'azure',
    # GUI frameworks (we use tkinter only)
    'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'wx', 'kivy',
    # Visualization (we only need matplotlib.backends.backend_agg)
    'bokeh', 'panel', 'holoviews', 'plotly', 'seaborn', 'altair', 'dash',
    # Testing/dev
    'pytest', 'IPython', 'jupyter', 'notebook', 'nbconvert', 'nbformat',
    'sphinx', 'docutils', 'jinja2', 'debugpy',
    # Data
    'pandas', 'dask', 'pyarrow', 'fastparquet', 'tables', 'h5py', 'xarray',
    # NLP/text
    'nltk', 'spacy', 'gensim',
    # Browser/web
    'playwright', 'selenium', 'flask', 'django', 'tornado', 'aiohttp',
    'httpx', 'requests_oauthlib',
    # Misc heavy
    'astropy', 'astropy_iers_data', 'sympy', 'numba', 'llvmlite',
    'cryptography', 'paramiko', 'fabric',
    'pygments', 'pyphen', 'emoji', 'conda',
    # Image (we only need PIL basics)
    'cv2', 'skimage', 'imageio',
    # No scipy submodule is excluded: scipy.optimize pulls in sparse, special,
    # spatial and fft, and without them the curve fit cannot be imported.
    # Unused matplotlib backends
    'matplotlib.backends.backend_qt5agg', 'matplotlib.backends.backend_qt5',
    'matplotlib.backends.backend_wxagg', 'matplotlib.backends.backend_wx',
    'matplotlib.backends.backend_gtk3agg', 'matplotlib.backends.backend_gtk3',
    'matplotlib.backends.backend_tkagg',
]

a = Analysis(
    ['dppg_manager.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[
        'numpy._core._exceptions',
        'numpy._core._methods',
        'numpy._core._dtype_ctypes',
        'numpy._core._internal',
        'scipy.optimize',
        'scipy.optimize._minpack',
        'scipy.optimize._lsq',
        'scipy.optimize._lsq.least_squares',
        'scipy.optimize._lsq.trf',
        'scipy._lib.messagestream',
        'sqlalchemy.dialects.sqlite',
        'PIL._tkinter_finder',
        # loaded by name when the address is rfc2217://...
        'serial.rfc2217',
        'serial.urlhandler.protocol_rfc2217',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)

# Filter out unwanted data files from COLLECT
UNWANTED_DATA = {'botocore', 'panel', 'googleapiclient', 'PyQt5', 'torch',
                 'transformers', 'nltk_data', 'bokeh', 'playwright',
                 'astropy_iers_data', 'astropy', 'pyarrow', 'pyphen',
                 'emoji', 'pandas', 'notebook', 'jupyter', 'IPython',
                 'plotly', 'seaborn', 'altair', 'dask', 'sympy'}

# Only whole packages are dropped, by the first folder of the path. Matching
# the name anywhere in the path once removed a file of the toolkit itself
# (ttk/notebook.tcl), and the packaged application could not open its window.
a.datas = [d for d in a.datas
           if d[0].replace('\\', '/').split('/')[0] not in UNWANTED_DATA]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DPPG Manager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=STRIP,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=CODESIGN_IDENTITY,
    entitlements_file=ENTITLEMENTS,
    icon='dppg.icns' if sys.platform == 'darwin' else 'dppg.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=STRIP,
    upx=False,
    upx_exclude=[],
    name='DPPG Manager',
)

if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='DPPG Manager.app',
        icon='dppg.icns',
        bundle_identifier='br.com.amato.dppg-manager',
        codesign_identity=CODESIGN_IDENTITY,
        entitlements_file=ENTITLEMENTS,
        info_plist={
            'CFBundleDisplayName': 'DPPG Manager',
            'CFBundleShortVersionString': APP_VERSION,
            'CFBundleVersion': APP_VERSION,
            'NSHighResolutionCapable': True,
            'NSHumanReadableCopyright': 'Dr. Alexandre Amato - Instituto Amato',
        },
    )
