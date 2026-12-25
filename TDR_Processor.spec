# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files

datas = [
    ('dashboard_api.py', '.'),
    ('dashboard.html', '.'),
    ('locales.json', '.'),
    ('assets', 'assets'),
    ('desktop_ui/logo.png', 'desktop_ui'),
    ('dashboard_web', 'dashboard_web'),
    ('tdr_dashboard.pbix', '.'),
]
datas += collect_data_files('tkinterdnd2')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[
        'dashboard_api',
        'watchdog',
        'watchdog.events',
        'watchdog.observers',
        'utils.watcher',
        'schedule',
        'ttkbootstrap',
        'keyring',
        'keyring.backends.Windows',
        'pystray',
        'PIL',
        'PIL.Image',
        'PIL.ImageDraw',
        'PIL.ImageFont',
        'tkinterdnd2',
        'plyer',
        'plyer.platforms.win.notification',
        'pythonjsonlogger',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib',
        'streamlit',
        'plotly',
        'scipy',
    ],
    noarchive=False,
    optimize=0,
)
# Only local times and fixed UTC are used. These 1,200 time-zone files would be
# unpacked and virus-scanned at every start.
a.datas = [
    item for item in a.datas
    if not item[0].replace('\\', '/').startswith(('_tcl_data/tzdata/', 'pytz/zoneinfo/', 'tzdata/zoneinfo/'))
]
pyz = PYZ(a.pure)
# Shown by the bootloader while the application is still unpacking.
splash = Splash(
    'desktop_ui/splash.png',
    binaries=a.binaries,
    datas=a.datas,
    always_on_top=False,
)

exe = EXE(
    pyz,
    splash,
    splash.binaries,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='TDR_Processor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
