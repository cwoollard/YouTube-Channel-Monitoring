import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'wifi-watchdog.sh'


class WifiWatchdogTest(unittest.TestCase):
    """Runs the real script with every system command replaced by a stub."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'calls.log'
        self.reboot_file = self.root / 'state' / 'last-reboot'
        for name in ('nmcli', 'modprobe', 'systemctl', 'sleep', 'sync'):
            self.stub(name, f'echo "{name} $*" >> "{self.log}"')
        self.stub('ip', 'echo "default via 192.0.2.1 dev wlan0"')
        self.replies()

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o755)

    def replies(self, *hosts):
        """Make ping succeed only for these addresses."""
        tests = ''.join(f'[ "$last" = "{h}" ] && exit 0\n' for h in hosts)
        self.stub('ping', f'for last; do :; done\n{tests}exit 1')

    def check(self):
        """Run one check and return the system commands it issued."""
        self.log.write_text('')
        env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}',
               'RUNTIME_DIRECTORY': str(self.root / 'run'), 'STATE_DIRECTORY': str(self.root / 'state')}
        result = subprocess.run(['bash', str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text()

    def test_does_nothing_when_online(self):
        self.replies('192.0.2.1')
        self.assertEqual(self.check(), '')

    def test_public_address_counts_when_router_ignores_ping(self):
        self.replies('8.8.8.8')
        self.assertEqual(self.check(), '')

    def test_escalates_then_reboots_once(self):
        runs = [self.check() for _ in range(9)]
        self.assertEqual(runs[0], '')
        for i in (1, 2, 5):
            self.assertIn('device connect wlan0', runs[i])
            self.assertNotIn('modprobe', runs[i])
        for i in (3, 4):
            self.assertIn('modprobe -r brcmfmac\n', runs[i])
            self.assertIn('device connect wlan0', runs[i])
        self.assertEqual([i for i, r in enumerate(runs) if 'systemctl reboot' in r], [6])
        self.assertIn('device connect wlan0', runs[7])

    def test_recovery_resets_the_count(self):
        for _ in range(3):
            self.check()
        self.replies('192.0.2.1')
        self.assertEqual(self.check(), '')
        self.replies()
        self.assertEqual(self.check(), '')

    def test_reboot_limit_survives_reboot_and_expires(self):
        self.reboot_file.parent.mkdir()
        for age, expected in ((60, False), (30000, True)):
            with self.subTest(age=age):
                (self.root / 'run').mkdir(exist_ok=True)
                (self.root / 'run' / 'failures').write_text('6')
                self.reboot_file.write_text(str(int(time.time()) - age))
                self.assertEqual('systemctl reboot' in self.check(), expected)

    def test_does_not_reboot_if_time_cannot_be_recorded(self):
        self.reboot_file.mkdir(parents=True)
        self.assertFalse(any('systemctl reboot' in self.check() for _ in range(8)))


if __name__ == '__main__':
    unittest.main()
