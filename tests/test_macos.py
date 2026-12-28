"""
Tests for the parts of the macOS support that don't need Qt or a Mac.
Run with: python -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from leaguedirector import enable, macos

CONFIG = b'\r\n[FloatingText]\r\nGold_Enabled=1\r\n\r\n[General]\r\nEnableReplayApi=0\r\nHeight=1440\r\n\r\n[HUD]\r\nMovement Mode=0\r\n'
COMMAND, CONTROL, OPTION, SHIFT = 0x100000, 0x40000, 0x80000, 0x20000


class ConfigTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = os.path.join(directory.name, 'League of Legends.app')

    def write(self, *parts, data=CONFIG):
        path = os.path.join(self.app, 'Contents', 'LoL', *parts, 'game.cfg')
        os.makedirs(os.path.dirname(path))
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def testPrefersCurrentLocation(self):
        self.write('DATA', 'CFG')
        path = self.write('Config')
        self.assertEqual(macos.configFilePath(self.app), path)

    def testMissing(self):
        self.assertIsNone(macos.configFilePath(self.app))

    def testToggleOnlyChangesOneLine(self):
        path = self.write('Config')
        self.assertFalse(enable.isGameEnabled(path))
        enable.setGameEnabled(path, True)
        self.assertTrue(enable.isGameEnabled(path))
        self.assertEqual(self.read(path), CONFIG.replace(b'ReplayApi=0', b'ReplayApi=1'))
        enable.setGameEnabled(path, False)
        self.assertEqual(self.read(path), CONFIG)

    def testAddsMissingOption(self):
        for data in (b'', b'[HUD]\nA=1\n', b'[General]', b'[General]\nA=1\n[HUD]\nEnableReplayApi=0\n'):
            with self.subTest(data=data):
                path = os.path.join(os.path.dirname(self.app), 'game.cfg')
                with open(path, 'wb') as f:
                    f.write(data)
                enable.setGameEnabled(path, True)
                self.assertTrue(enable.isGameEnabled(path))

    def testFindInstalledAndRunning(self):
        path = self.write('Config')
        running = self.app + '/Contents/LoL/LeagueClient.app/Contents/MacOS/LeagueClient'
        processes = [SimpleNamespace(info={'exe': exe}) for exe in (running, None, '', '/bin/sh')]
        with mock.patch.object(macos, 'APP_DIRECTORIES', (os.path.dirname(self.app),)), \
             mock.patch.object(macos.psutil, 'process_iter', return_value=processes), \
             mock.patch.object(macos.subprocess, 'check_output', side_effect=OSError), \
             mock.patch('platform.system', return_value='Darwin'):
            self.assertEqual(enable.findInstalledGames(), [path])


class SequenceTest(unittest.TestCase):
    def matches(self, binding, *press):
        return macos.parseSequence(binding) in macos.pressedSequences(*press)

    def testMatches(self):
        self.assertTrue(self.matches('Space', 49, 0, ' '))
        self.assertTrue(self.matches('Shift+Space', 49, SHIFT, ' '))
        self.assertTrue(self.matches('Backspace', 51, 0, '\x7f'))
        self.assertTrue(self.matches('\\', 42, 0, '\\'))
        self.assertTrue(self.matches('+', 24, SHIFT, '+'))
        self.assertTrue(self.matches('+', 69, 0, '+'))
        self.assertTrue(self.matches('Ctrl++', 24, COMMAND | SHIFT, '+'))
        self.assertTrue(self.matches('Ctrl+-', 27, COMMAND, '-'))
        self.assertTrue(self.matches('Ctrl+Z', 6, COMMAND, 'z'))
        self.assertTrue(self.matches('Ctrl+Shift+Z', 6, COMMAND | SHIFT, 'Z'))
        self.assertTrue(self.matches('Meta+Alt+K', 40, CONTROL | OPTION, 'k'))
        self.assertTrue(self.matches('Num+5', 87, 0, '5'))

    def testDoesNotMatch(self):
        self.assertFalse(self.matches('Space', 49, SHIFT, ' '))
        self.assertFalse(self.matches('Ctrl+Z', 6, COMMAND | SHIFT, 'Z'))
        self.assertFalse(self.matches('Ctrl+Z', 6, CONTROL, 'z'))
        self.assertFalse(self.matches('Z', 6, COMMAND, 'z'))
        self.assertEqual(macos.pressedSequences(200, 0, ''), set())


class KeyboardHookTest(unittest.TestCase):
    def setUp(self):
        self.quartz = mock.MagicMock()
        self.quartz.kCGEventKeyDown = 10
        self.quartz.kCGEventTapDisabledByTimeout = 0xFFFFFFFE
        self.quartz.kCGEventTapDisabledByUserInput = 0xFFFFFFFF
        self.quartz.CGEventGetIntegerValueField.return_value = 49
        self.quartz.CGEventGetFlags.return_value = 0
        self.appkit = mock.MagicMock()
        self.front = self.appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        self.front.processIdentifier.return_value = 123
        self.appkit.NSEvent.eventWithCGEvent_().charactersIgnoringModifiers.return_value = ' '
        patch = mock.patch.dict(sys.modules, {'Quartz': self.quartz, 'AppKit': self.appkit})
        patch.start()
        self.addCleanup(patch.stop)
        self.pressed = []
        self.hook = macos.KeyboardHook(self.pressed.append)

    def testWaitsForGameAndPermission(self):
        self.hook.setPid(0)
        self.quartz.CGPreflightListenEventAccess.assert_not_called()
        self.quartz.CGPreflightListenEventAccess.return_value = False
        self.hook.setPid(123)
        self.hook.setPid(123)
        self.quartz.CGRequestListenEventAccess.assert_called_once()
        self.quartz.CGEventTapCreate.assert_not_called()
        self.quartz.CGPreflightListenEventAccess.return_value = True
        self.hook.setPid(123)
        self.hook.setPid(123)
        self.quartz.CGEventTapCreate.assert_called_once()

    def testOnlyForwardsWhenGameHasFocus(self):
        self.hook.setPid(123)
        self.hook.handleEvent(None, 10, 'event', None)
        self.assertEqual(self.pressed, [{(frozenset(), 'space')}])
        self.front.processIdentifier.return_value = 456
        self.hook.handleEvent(None, 10, 'event', None)
        self.assertEqual(len(self.pressed), 1)

    def testRecoversWhenDisabled(self):
        self.hook.setPid(123)
        self.quartz.CGEventTapEnable.reset_mock()
        self.hook.handleEvent(None, 0xFFFFFFFE, None, None)
        self.quartz.CGEventTapEnable.assert_called_once_with(self.hook.tap, True)

    def testFailureDoesNotEscape(self):
        self.quartz.CGEventTapCreate.return_value = None
        with self.assertLogs(level='ERROR'):
            self.hook.setPid(123)
        self.hook.setPid(123)
        self.quartz.CGEventTapCreate.assert_called_once()


if __name__ == '__main__':
    unittest.main()
