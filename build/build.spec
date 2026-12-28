import sys
import os
import platform
sys.path.insert(0, os.path.join(SPECPATH, os.pardir))
from leaguedirector import __version__
sys.modules['FixTk'] = None

a = Analysis(['../leaguedirector/app.py'],
    binaries = [],
    datas = [('../resources', 'resources')],
    hiddenimports = [],
    hookspath = [],
    runtime_hooks = [],
    excludes = ['FixTk', 'tcl', 'tk', '_tkinter', 'tkinter', 'Tkinter', 'lib2to3', '_bootlocale'],
    win_no_prefer_redirects = False,
    win_private_assemblies = False,
    cipher = None,
    noarchive = False
)
pyz = PYZ(a.pure, a.zipped_data, cipher=None)
exe = EXE(pyz, a.scripts, [],
    exclude_binaries = True,
    name = 'LeagueDirector',
    debug = False,
    bootloader_ignore_signals = False,
    strip = False,
    upx = True,
    console = False,
    icon = '../resources/icon.ico'
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas,
    strip = False,
    upx = True,
    name = 'LeagueDirector'
)
if platform.system() == 'Darwin':
    app = BUNDLE(coll,
        icon = '../resources/icon.icns',
        name = 'LeagueDirector.app',
        bundle_identifier = 'com.github.brendanwilliam.leaguedirector',
        version = __version__,
        info_plist = {
            'CFBundleDisplayName': 'League Director',
            'NSHighResolutionCapable': True,
            'NSDocumentsFolderUsageDescription': 'League Director keeps its settings, sequences and recordings in Documents/LeagueDirector.',
        },
    )
