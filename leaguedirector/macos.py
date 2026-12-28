"""
macOS specific support code.

Nothing in here depends on Qt, and the Apple frameworks are only imported when
they are used, so the logic can be unit tested on any platform.
"""
import os
import logging
import subprocess
import psutil

BUNDLE_ID = 'com.riotgames.leagueoflegends'
APP_DIRECTORIES = ('/Applications', '~/Applications')
APP_MANAGEMENT_HELP = (
    'macOS may be blocking changes to the League of Legends app. Open System Settings > '
    'Privacy & Security > App Management, allow League Director (or Terminal, if you '
    'started it from there), then restart League Director and try again.'
)


# ---------------------------------------------------------------------------
# Finding the game
# ---------------------------------------------------------------------------

def findInstalled(paths):
    """
    Look in the usual application folders, then ask Spotlight for any others.
    """
    for directory in APP_DIRECTORIES:
        directory = os.path.expanduser(directory)
        if os.path.isdir(directory):
            for name in os.listdir(directory):
                if name.startswith('League of Legends') and name.endswith('.app'):
                    paths.append(os.path.join(directory, name))
    try:
        query = 'kMDItemCFBundleIdentifier == "{}"'.format(BUNDLE_ID)
        output = subprocess.check_output(['/usr/bin/mdfind', query], timeout=5)
        paths.extend(line for line in output.decode().splitlines() if line)
    except (OSError, subprocess.SubprocessError) as error:
        logging.warning('Spotlight search for League of Legends failed: %s', error)


def findRunning(paths):
    """
    Find installs from the running client or game. Both live inside the main
    bundle, for example:
    /Applications/League of Legends.app/Contents/LoL/LeagueClient.app/...
    """
    for process in psutil.process_iter(attrs=['exe']):
        app, separator, _ = (process.info['exe'] or '').partition('/Contents/LoL/')
        if separator:
            paths.append(app)


def configFilePath(app):
    """
    Find game.cfg inside of an application bundle. Config is the one that the
    current client uses, the others are from older versions.
    """
    for parts in (('Config',), ('Game', 'Config'), ('DATA', 'CFG')):
        config = os.path.join(app, 'Contents', 'LoL', *parts, 'game.cfg')
        if os.path.isfile(config):
            return config


# ---------------------------------------------------------------------------
# Key bindings
# ---------------------------------------------------------------------------

# CGEventFlags -> modifier names used by QKeySequence on macOS, where Qt
# calls the command key "Ctrl" and the control key "Meta".
MODIFIER_FLAGS = {
    0x00100000: 'Ctrl',
    0x00040000: 'Meta',
    0x00080000: 'Alt',
    0x00020000: 'Shift',
}

# Virtual key codes that do not produce a printable character.
KEY_CODES = {
    36: 'Return', 48: 'Tab', 49: 'Space', 51: 'Backspace', 53: 'Esc', 76: 'Enter',
    114: 'Help', 115: 'Home', 116: 'PgUp', 117: 'Del', 119: 'End', 121: 'PgDown',
    123: 'Left', 124: 'Right', 125: 'Down', 126: 'Up',
    122: 'F1', 120: 'F2', 99: 'F3', 118: 'F4', 96: 'F5', 97: 'F6', 98: 'F7',
    100: 'F8', 101: 'F9', 109: 'F10', 103: 'F11', 111: 'F12', 105: 'F13',
    107: 'F14', 113: 'F15', 106: 'F16', 64: 'F17', 79: 'F18', 80: 'F19',
}


def parseSequence(sequence):
    """
    Split a portable QKeySequence string into (modifiers, key). The numpad
    modifier is dropped so that both sets of number keys are equivalent.
    """
    modifiers = set()
    found = True
    while found:
        found = False
        for name in ('Ctrl', 'Meta', 'Alt', 'Shift', 'Num'):
            prefix = name + '+'
            if sequence.startswith(prefix) and len(sequence) > len(prefix):
                sequence = sequence[len(prefix):]
                modifiers.add(name)
                found = True
    return frozenset(modifiers - {'Num'}), sequence.lower()


def pressedSequences(keyCode, flags, characters):
    """
    Return every (modifiers, key) that a key press could match.
    """
    modifiers = frozenset(name for flag, name in MODIFIER_FLAGS.items() if flags & flag)
    if keyCode in KEY_CODES:
        return {(modifiers, KEY_CODES[keyCode].lower())}
    if not characters or not characters.isprintable():
        return set()
    sequences = {(modifiers, characters.lower())}
    # Typing a symbol like + needs shift, but the binding is just called "+"
    if not characters.isalpha():
        sequences.add((modifiers - {'Shift'}, characters.lower()))
    return sequences


class KeyboardHook(object):
    """
    Watches for key presses while the game is the front most application and
    passes the possible key sequences to a callback.

    The event tap is attached to the main run loop, which Qt also runs on, so
    everything happens on the main thread. It only listens, so a slow callback
    can never hold up the users typing, and it needs the Input Monitoring
    permission rather than full Accessibility access.
    """

    def __init__(self, callback):
        self.callback = callback
        self.pid = None
        self.tap = None
        self.source = None
        self.failed = False
        self.requested = False

    def setPid(self, pid):
        self.pid = pid
        # Wait for a game before starting so that we don't ask for permission
        # until it is needed. This is called regularly, so it will also pick up
        # the permission being granted later.
        if pid and self.tap is None and not self.failed:
            try:
                self.start()
            except Exception:
                self.failed = True
                logging.exception('Key bindings will not work while the game has focus')

    def start(self):
        import Quartz
        if not Quartz.CGPreflightListenEventAccess():
            if not self.requested:
                self.requested = True
                logging.warning('Input Monitoring permission is needed to use key bindings in game')
                Quartz.CGRequestListenEventAccess()
            return
        tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,
            Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown),
            self.handleEvent,
            None
        )
        if tap is None:
            raise RuntimeError('Unable to create keyboard event tap')
        self.source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetMain(), self.source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self.tap = tap
        logging.info('Listening for key bindings in game')

    def stop(self):
        if self.tap is not None:
            import Quartz
            Quartz.CGEventTapEnable(self.tap, False)
            Quartz.CFRunLoopRemoveSource(Quartz.CFRunLoopGetMain(), self.source, Quartz.kCFRunLoopCommonModes)
            self.tap = None
            self.source = None

    def handleEvent(self, proxy, type, event, refcon):
        import Quartz
        try:
            if type in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                if self.tap is not None:
                    Quartz.CGEventTapEnable(self.tap, True)
            elif type == Quartz.kCGEventKeyDown and self.gameHasFocus():
                self.callback(pressedSequences(
                    Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode),
                    Quartz.CGEventGetFlags(event),
                    self.characters(event),
                ))
        except Exception:
            logging.exception('Failed to handle key press')
        return event

    def gameHasFocus(self):
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return bool(self.pid) and app is not None and app.processIdentifier() == self.pid

    def characters(self, event):
        from AppKit import NSEvent
        return NSEvent.eventWithCGEvent_(event).charactersIgnoringModifiers()
