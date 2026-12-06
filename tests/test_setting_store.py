from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import charge_control as control
from setting_store import SettingStore, apply_and_remember


class SettingStoreTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.state = root / 'state' / 'last-setting'
        self.store = SettingStore(self.state)
        self.driver = root / 'driver'
        self.driver.write_text('95 80\n')
        self.enterContext(patch.object(control, 'THRESHOLDS', self.driver))
        self.run_command = self.enterContext(patch.object(control.subprocess, 'run'))

    def write_to_driver(self, argv, *, input, **kwargs):
        self.driver.write_text(input)
        return subprocess.CompletedProcess(argv, 0, stderr='')

    def test_only_verified_write_is_restored_after_reopening(self):
        self.assertIsNone(self.store.load())
        self.run_command.assert_not_called()
        self.run_command.side_effect = self.write_to_driver
        self.assertIsNone(apply_and_remember((75, 80), self.store))
        self.driver.write_text('95 80\n')
        reopened = SettingStore(self.state)
        self.assertEqual(reopened.load(), (75, 80))
        self.assertEqual(control.read_thresholds(), (95, 80))
        self.run_command.assert_called_once()
        self.assertIsNone(apply_and_remember(reopened.load(), reopened))
        self.assertEqual(control.read_thresholds(), (75, 80))

    def test_mismatch_neither_retries_nor_replaces_last_setting(self):
        self.store.save((40, 70))
        self.run_command.return_value = subprocess.CompletedProcess([], 0, stderr='')
        with self.assertRaisesRegex(control.ChargeControlError, '请求写入 78/83，驱动读回 95/80'):
            apply_and_remember((78, 83), self.store)
        self.run_command.assert_called_once()
        self.assertEqual(self.store.load(), (40, 70))
        self.assertEqual(control.read_thresholds(), (95, 80))

    def test_disk_failure_after_matching_readback_is_reported_separately(self):
        self.state.parent.write_text('not a directory')
        self.run_command.side_effect = self.write_to_driver
        self.assertIsNotNone(apply_and_remember((75, 80), self.store))
        self.assertEqual(control.read_thresholds(), (75, 80))

    def test_invalid_state_is_ignored(self):
        self.state.parent.mkdir()
        for content in ('95 80\n', '80\n', '1 101\n', '70 100\n'):
            with self.subTest(content=content):
                self.state.write_text(content)
                self.assertIsNone(self.store.load())
        self.run_command.assert_not_called()

    def test_xdg_state_home_and_relative_path_fallback(self):
        with patch.dict('os.environ', {'XDG_STATE_HOME': '/tmp/state-home'}):
            self.assertEqual(SettingStore.for_user().path, Path('/tmp/state-home/honor-battery-limit/last-setting'))
        with patch.dict('os.environ', {'XDG_STATE_HOME': 'relative'}):
            self.assertEqual(SettingStore.for_user().path, Path.home() / '.local/state/honor-battery-limit/last-setting')


if __name__ == '__main__':
    unittest.main()
