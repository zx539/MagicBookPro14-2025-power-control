from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import charge_control as control


class ControlTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.threshold_file = Path(temp) / 'charge_control_thresholds'
        self.threshold_file.write_text('95 80\n')
        self.enterContext(patch.object(control, 'THRESHOLDS', self.threshold_file))
        self.run_command = self.enterContext(patch.object(control.subprocess, 'run'))
        self.run_command.return_value = subprocess.CompletedProcess([], 0, stderr='')

    def test_read_unordered_but_printable_thresholds(self):
        self.assertEqual(control.read_thresholds(), (95, 80))

    def test_reject_malformed_readback(self):
        for payload in ('', '40 70 100', '20 105', '-1 70', 'not available'):
            with self.subTest(payload=payload):
                self.threshold_file.write_text(payload)
                with self.assertRaisesRegex(control.ChargeControlError, '无法识别'):
                    control.read_thresholds()

    def test_reads_ac_state_without_treating_unknown_as_unplugged(self):
        battery = self.threshold_file.parent
        ac = battery / 'online'
        (battery / 'capacity').write_text('80\n')
        (battery / 'status').write_text('Not charging\n')
        with patch.object(control, 'BATTERY', battery), patch.object(control, 'AC_ONLINE', ac):
            for raw, online in (('1\n', True), ('0\n', False), ('invalid\n', None)):
                with self.subTest(raw=raw):
                    ac.write_text(raw)
                    self.assertEqual(control.read_power(), control.PowerReading(80, 'Not charging', online))
            ac.unlink()
            (battery / 'capacity').write_text('101\n')
            self.assertEqual(control.read_power(), control.PowerReading(None, 'Not charging', None))

    def test_write_exact_pairs_and_verify_readback(self):
        for limit, payload in (
            (1, '0 1\n'), (70, '40 70\n'), (80, '75 80\n'), (83, '78 83\n'),
            (90, '70 90\n'), (99, '94 99\n'), (100, '0 100\n'),
        ):
            with self.subTest(limit=limit):
                def fake_write(args, *, input, **kwargs):
                    self.assertEqual(args, [
                        '/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/tee',
                        '--', str(self.threshold_file),
                    ])
                    self.assertEqual(input, payload)
                    self.threshold_file.write_text(input)
                    return subprocess.CompletedProcess(args, 0, stderr='')

                self.run_command.side_effect = fake_write
                self.apply_limit(limit)

    def test_successful_command_with_wrong_readback_is_not_success(self):
        with self.assertRaisesRegex(control.ChargeControlError, '读回 95/80'):
            self.apply_limit(90)

    def test_unavailable_readback_after_success(self):
        def remove_file(*args, **kwargs):
            self.threshold_file.unlink()
            return subprocess.CompletedProcess([], 0, stderr='')

        self.run_command.side_effect = remove_file
        with self.assertRaisesRegex(control.ChargeControlError, '无法验证读回值'):
            self.apply_limit(90)

    def apply_limit(self, limit):
        control.apply_thresholds(control.thresholds_for(limit))

    def test_invalid_percentage_never_requests_auth(self):
        for limit in (-1, 0, 101, 80.5, '80', True):
            with self.subTest(limit=limit):
                with self.assertRaisesRegex(control.ChargeControlError, '整数'):
                    self.apply_limit(limit)
        self.run_command.assert_not_called()

    def test_unordered_pair_never_requests_auth(self):
        with self.assertRaisesRegex(control.ChargeControlError, '阈值无效'):
            control.apply_thresholds((95, 80))
        self.run_command.assert_not_called()

    def test_read_only_sysfs_never_requests_auth(self):
        with patch.object(control.os, 'statvfs') as info:
            info.return_value.f_flag = control.os.ST_RDONLY
            with self.assertRaisesRegex(control.ChargeControlError, '只读'):
                self.apply_limit(90)
        self.run_command.assert_not_called()

    def test_handle_auth_and_write_failures(self):
        for code, message in ((126, '取消授权'), (127, '未获得管理员授权'), (1, 'Read-only file system')):
            with self.subTest(code=code):
                self.run_command.return_value = subprocess.CompletedProcess(
                    [], code, stderr='Read-only file system',
                )
                with self.assertRaisesRegex(control.ChargeControlError, message):
                    self.apply_limit(90)

    def test_missing_interface_never_requests_auth(self):
        self.threshold_file.unlink()
        with self.assertRaisesRegex(control.ChargeControlError, '找不到'):
            control.read_thresholds()
        with self.assertRaisesRegex(control.ChargeControlError, '不可用'):
            self.apply_limit(70)
        self.run_command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
