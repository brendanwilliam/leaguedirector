import os
import re
import psutil
import platform
import logging
from leaguedirector import macos

def findWindowsInstalled(paths):
    """
    Find games install in the windows registry.
    """
    from PySide6.QtCore import QSettings
    settings = QSettings('HKEY_CURRENT_USER\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall', QSettings.NativeFormat);
    for key in settings.allKeys():
        if key.startswith('Riot Game league_of_legends') and key.endswith('InstallLocation'):
            paths.append(settings.value(key))

def findWindowsRunning(paths):
    """
    Find any running games on windows
    """
    for process in psutil.process_iter(attrs=['name', 'exe']):
        name = process.info['name'].lower()
        path = process.info['exe']
        if name == 'leagueclient.exe' and '\\RADS' in path:
            paths.append(path.split('\\RADS')[0])
        if name == 'leagueclient.exe' and '\\LeagueClient.exe' in path:
            paths.append(os.path.join(path.split('\\LeagueClient.exe')[0]))
        elif name in ('launcher.exe', 'singleplayertool.exe') and 'DevRoot' in path:
            paths.append(os.path.join(path.split('\\DevRoot')[0], 'DevRoot'))

def findWindowsCached(paths):
    """
    Search through the windows MUI cache which is another place windows
    will keep track of league of legends clients that have been started
    on this machine.
    """
    from PySide6.QtCore import QSettings
    settings = QSettings('HKEY_CURRENT_USER\\Software\\Classes\\Local Settings\\Software\\Microsoft\\Windows\\Shell\\MuiCache', QSettings.NativeFormat);
    for key in settings.allKeys():
        index = key.lower().find('league of legends.exe')
        if index > 0:
            paths.append(key[0:index])

def findInstalledGames():
    paths = []

    # Find running games on windows
    if platform.system() == 'Windows':
        findWindowsInstalled(paths)
        findWindowsRunning(paths)
        findWindowsCached(paths)
    elif platform.system() == 'Darwin':
        macos.findInstalled(paths)
        macos.findRunning(paths)
    
    # Make sure all paths are valid and formatted the same
    paths = [configFilePath(os.path.abspath(path)) for path in paths]

    # Remove nones + duplicates and sort
    return sorted(list(set([os.path.normcase(path) for path in paths if path is not None])))

def configFilePath(path):
    path = os.path.abspath(path)
    if platform.system() == 'Darwin':
        return macos.configFilePath(path)
    config = os.path.join(path, 'DATA', 'CFG', 'game.cfg')
    if os.path.isfile(config):
        return config
    config = os.path.join(path, 'Config', 'game.cfg')
    if os.path.isfile(config):
        return config
    config = os.path.join(path, 'Game', 'Config', 'game.cfg')
    if os.path.isfile(config):
        return config

def findReplayOption(lines):
    """
    Search the lines of a game.cfg for the [General] section and the
    EnableReplayApi option inside of it. Returns the index of both or None.
    """
    section = None
    for index, line in enumerate(lines):
        line = line.strip().lower()
        if line.startswith(b'['):
            if section is not None:
                break
            if line == b'[general]':
                section = index
        elif section is not None and re.match(rb'enablereplayapi\s*=', line):
            return section, index
    return section, None

def isGameEnabled(path):
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            lines = f.read().splitlines()
        _, option = findReplayOption(lines)
        if option is not None:
            return lines[option].split(b'=', 1)[1].strip().lower() in (b'true', b'1')
    return False

def setGameEnabled(path, enabled):
    """
    Change only the EnableReplayApi line, leaving the rest of the file alone.
    Raises OSError if the file can not be written.
    """
    if os.path.isfile(path):
        logging.info('Setting EnableReplayApi %s=%d', path, enabled)
        with open(path, 'r+b') as f:
            data = f.read()
            newline = b'\r\n' if b'\r\n' in data or not data else b'\n'
            value = b'EnableReplayApi=%d' % enabled
            lines = data.splitlines(keepends=True)
            section, option = findReplayOption(lines)
            if option is not None:
                ending = lines[option][len(lines[option].rstrip(b'\r\n')):]
                lines[option] = value + ending
            else:
                if lines and not lines[-1].endswith(b'\n'):
                    lines[-1] += newline
                if section is None:
                    section = len(lines)
                    lines.append(b'[General]' + newline)
                lines.insert(section + 1, value + newline)
            f.seek(0)
            f.write(b''.join(lines))
            f.truncate()
