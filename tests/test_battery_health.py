from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import charge_control as control


class BatteryHealthTests(unittest.TestCase):
    def setUp(self):
        self.battery = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(control, 'BATTERY', self.battery))

    def record(self, **readings):
        for name, value in readings.items():
            (self.battery / name).write_text(f'{value}\n')

    def test_reports_full_charge_health_not_current_charge(self):
        self.record(capacity=80, charge_full=5550000, charge_full_design=5885000, cycle_count=63)
        health = control.read_health()
        self.assertAlmostEqual(health.percent, 94.3, places=1)
        self.assertEqual(health.cycles, 63)

    def test_falls_back_to_energy_in_matching_units(self):
        self.record(charge_full=5550000, energy_full=63000000, energy_full_design=70000000, cycle_count=0)
        self.assertEqual(control.read_health(), control.BatteryHealth(90.0, 0))

    def test_never_compares_full_charge_to_design_energy(self):
        self.record(charge_full=5550000, energy_full_design=70000000, cycle_count=63)
        self.assertEqual(control.read_health(), control.BatteryHealth(None, 63))

    def test_invalid_or_missing_readings_do_not_display_zero(self):
        self.assertEqual(control.read_health(), control.BatteryHealth(None, None))
        self.record(charge_full=0, charge_full_design=5885000, energy_full=40, energy_full_design=0, cycle_count=-1)
        self.assertEqual(control.read_health(), control.BatteryHealth(None, None))
        self.record(charge_full='unknown', cycle_count='not supported')
        self.assertEqual(control.read_health(), control.BatteryHealth(None, None))

    def test_retains_measured_ratio_above_design_and_handles_unknown_cycles(self):
        self.record(charge_full=102, charge_full_design=100)
        self.assertEqual(control.read_health(), control.BatteryHealth(102.0, None))


if __name__ == '__main__':
    unittest.main()
