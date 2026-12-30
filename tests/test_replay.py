"""
Runs the real window against a simulated replay API, without the game.
Needs a Mac with requirements-macos.txt installed.
Run with: python -m unittest discover tests

The game folder, home folder and port are all temporary, so this never touches
an installed game, a running replay or your own League Director settings.
"""
import os
import ssl
import sys
import json
import time
import tempfile
import threading
import subprocess
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

if sys.platform != 'darwin':
    raise unittest.SkipTest('Only runs on macOS')
try:
    import PySide6
except ImportError:
    raise unittest.SkipTest('PySide6 is not installed')

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtWidgets import QApplication
from leaguedirector import api, macos
from leaguedirector.app import LeagueDirector

CONFIG = b'[General]\r\nEnableReplayApi=0\r\nHeight=1440\r\n'
GAME_PID = 4242
REPLAY_WINDOWS = {'render', 'particles', 'visible', 'timeline', 'recording', 'bindings'}


class ReplayServer(object):
    """
    Stands in for the API that the game serves while a replay is open. Like the
    game it uses HTTPS with a certificate that the system does not trust.
    """

    def __init__(self, directory):
        self.posts = []
        self.missing = False
        self.requests = 0
        self.recordingStarted = None
        self.froze = False
        self.data = {
            '/replay/game': {'processID': GAME_PID},
            '/replay/playback': {'length': 1800.0, 'time': 60.0, 'paused': True, 'speed': 1.0},
        }
        key, certificate = os.path.join(directory, 'key.pem'), os.path.join(directory, 'cert.pem')
        subprocess.run([
            '/usr/bin/openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-subj', '/CN=simulated replay', '-keyout', key, '-out', certificate,
        ], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, key)
        replay = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                replay.requests += 1
                replay.record()
                body = json.dumps(replay.data.get(self.path, {})).encode()
                self.send_response(404 if replay.missing else 200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                replay.posts.append((self.path, data))
                if self.path == '/replay/recording':
                    # Like the game, answer with the state from before the change
                    self.do_GET()
                    replay.data.setdefault(self.path, {}).update(data)
                    replay.recordingStarted = time.monotonic() if data['recording'] else None
                else:
                    replay.data.setdefault(self.path, {}).update(data)
                    self.do_GET()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        # Handshake on the request threads, otherwise stop() can deadlock with a client on this thread
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        self.url = 'https://127.0.0.1:{}'.format(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def record(self):
        # Play in real time from the start of the recording. The game stops
        # answering if it gets to the end time by itself.
        started, recording = self.recordingStarted, self.data.get('/replay/recording')
        if started is not None:
            recording['currentTime'] = recording['startTime'] + time.monotonic() - started
            self.froze = self.froze or recording['currentTime'] >= recording['endTime']

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None


class ReplayTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        applications = os.path.join(directory.name, 'Applications')
        self.config = os.path.join(applications, 'League of Legends.app', 'Contents', 'LoL', 'Config', 'game.cfg')
        os.makedirs(os.path.dirname(self.config))
        with open(self.config, 'wb') as f:
            f.write(CONFIG)
        self.replay = ReplayServer(directory.name)
        self.addCleanup(self.replay.stop)

        for patch in (
            mock.patch.dict(os.environ, HOME=directory.name),
            # Only find the temporary install, never a real one
            mock.patch.object(macos, 'APP_DIRECTORIES', (applications,)),
            mock.patch.object(macos.subprocess, 'check_output', return_value=b''),
            mock.patch.object(macos, 'findRunning'),
            # Don't ask for Input Monitoring or look for updates online
            mock.patch.object(macos.KeyboardHook, 'start'),
            mock.patch.object(LeagueDirector, 'checkUpdate', lambda self: setattr(self, 'updateAvailable', False)),
            mock.patch.object(api.Resource, 'host', self.replay.url),
            mock.patch.object(api.Resource, 'connected', False),
            mock.patch.object(api.Resource, 'network', None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

        # Skip __init__, which sets up logging and then runs until the app is closed
        self.director = LeagueDirector.__new__(LeagueDirector)
        self.director.app = QApplication.instance() or QApplication([])
        self.director.setup()
        self.addCleanup(self.closeDirector)

    def closeDirector(self):
        self.director.timerUpdate.stop()
        self.director.timerSave.stop()
        # Let requests finish first, their callbacks use the window
        replies = api.Resource.network.findChildren(QNetworkReply)
        self.waitFor(lambda: all(reply.isFinished() for reply in replies), 'Requests did not finish')
        self.director.window.close()
        self.director.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def waitFor(self, condition, message):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, message)
            self.director.app.processEvents()
            time.sleep(0.01)

    def visibleWindows(self):
        return {name for name, window in self.director.windows.items() if window.parent().isVisible()}

    def readConfig(self):
        with open(self.config, 'rb') as f:
            return f.read()

    def testTickingInstallEnablesReplayApi(self):
        installs = self.director.windows['connect'].list
        self.assertEqual([installs.item(i).text() for i in range(installs.count())], [self.config])
        self.assertEqual(installs.item(0).checkState(), Qt.Unchecked)
        self.assertEqual(self.readConfig(), CONFIG)

        installs.item(0).setCheckState(Qt.Checked)
        self.assertEqual(self.readConfig(), CONFIG.replace(b'EnableReplayApi=0', b'EnableReplayApi=1'))
        self.assertEqual(installs.item(0).checkState(), Qt.Checked)

        installs.item(0).setCheckState(Qt.Unchecked)
        self.assertEqual(self.readConfig(), CONFIG)

    def testConnectsAndDisconnects(self):
        self.assertEqual(self.visibleWindows(), {'connect'})

        self.waitFor(lambda: self.visibleWindows() == REPLAY_WINDOWS, 'Did not connect to the replay')
        self.waitFor(lambda: self.director.bindings.hook.pid == GAME_PID, 'Key bindings were not given the game')
        self.waitFor(lambda: self.director.api.playback.length == 1800.0, 'Playback was not updated')

        self.replay.stop()
        self.waitFor(lambda: self.visibleWindows() == {'connect'}, 'Did not notice the replay closing')

    def testChangesAreSentToReplay(self):
        self.waitFor(lambda: self.director.api.game.connected, 'Did not connect to the replay')
        self.director.api.render.set('fieldOfView', 55.0)
        change = ('/replay/render', {'fieldOfView': 55.0})
        self.waitFor(lambda: change in self.replay.posts, 'The change was not sent')

    def testRepeatedErrorsAreLoggedOnce(self):
        playback = self.director.api.playback
        for _ in range(2):
            self.replay.missing = False
            self.waitFor(lambda: playback.length == 1800.0 and playback.lastError is None, 'Did not connect')
            with self.assertLogs(level='ERROR') as logs:
                self.replay.missing = True
                self.waitFor(lambda: playback.lastError, 'The error was not noticed')
                requests = self.replay.requests
                self.waitFor(lambda: self.replay.requests >= requests + 15, 'Requests stopped')
            errors = [line for line in logs.output if '/replay/playback' in line]
            self.assertEqual(len(errors), 1, errors)

    def testRecordingIsStoppedBeforeTheGameEndsIt(self):
        window, recording = self.director.windows['recording'], self.director.api.recording
        self.waitFor(lambda: window.endTime.spin.maximum() == 1800.0, 'Did not connect to the replay')
        # A time from before the recording must not be mistaken for its end
        self.replay.data['/replay/recording'] = {'recording': False, 'currentTime': 500.0}
        for codec, start, end, stop in (('webm', 10.0, 10.5, 10.7), ('png', 10.0, 10.5, 10.5), ('webm', 1799.0, 1800.0, 1799.9)):
            with self.subTest(codec=codec, end=end):
                self.replay.posts.clear()
                window.codec.setCurrentText(codec)
                window.startTime.setValue(start)
                window.endTime.setValue(end)
                window.button.click()
                self.waitFor(lambda: recording.recording, 'Did not start recording')
                self.waitFor(lambda: recording.stopTime is None, 'Did not stop recording')
                posts = [data for path, data in self.replay.posts if path == '/replay/recording']
                self.assertEqual([data['recording'] for data in posts], [True, False])
                self.assertGreater(posts[0]['endTime'], stop + 50)
                self.assertEqual(posts[0]['enforceFrameRate'], codec == 'png')
                stopped = self.replay.data['/replay/recording']['currentTime']
                self.assertGreaterEqual(stopped, stop)
                self.assertLess(stopped, stop + 0.4)
                self.assertFalse(self.replay.froze)
                self.assertFalse(recording.timer.isActive())

    def testReplaySpeedKeys(self):
        self.waitFor(lambda: self.director.api.playback.speed == 1.0, 'Did not connect to the replay')
        for keyCode, character, speeds in ((30, ']', (2.0, 4.0, 8.0, 8.0)), (33, '[', (4.0, 2.0, 1.0, 0.5, 0.25, 0.25))):
            for speed in speeds:
                self.director.bindings.pressedInGame(macos.pressedSequences(keyCode, 0, character))
                self.assertEqual(self.director.api.playback.speed, speed)
        self.waitFor(lambda: self.replay.data['/replay/playback']['speed'] == 0.25, 'The speed was not sent')


if __name__ == '__main__':
    unittest.main()
