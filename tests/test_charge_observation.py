import unittest

from charge_control import PowerReading
from charge_observation import Observation, Status


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.observation = Observation()
        self.time = 0
        self.setting = (75, 80)

    def see(self, capacity, status, *, online=True, actual=(75, 80), elapsed=5, count=True):
        self.time += elapsed
        return self.observation.update(
            self.time, self.setting, actual, PowerReading(capacity, status, online), count=count,
        )

    def test_stop_requires_prior_charge_and_two_in_range_readings(self):
        self.assertEqual(self.see(79, 'Charging'), Status.WATCHING)
        self.assertEqual(self.see(79, 'Not charging'), Status.WATCHING)
        self.assertEqual(self.see(81, 'Not charging'), Status.STOPPED)

    def test_already_stopped_does_not_prove_limit(self):
        for capacity in (80, 80, 100):
            self.assertEqual(self.see(capacity, 'Not charging'), Status.WAITING)

    def test_reaching_full_does_not_prove_a_99_percent_limit(self):
        self.setting = (94, 99)
        self.assertEqual(self.see(98, 'Charging', actual=self.setting), Status.WATCHING)
        for _ in range(2):
            self.assertEqual(self.see(100, 'Full', actual=self.setting), Status.WAITING)

    def test_early_stop_does_not_prove_limit(self):
        self.see(76, 'Charging')
        for capacity in (77, 78, 79, 80):
            self.assertEqual(self.see(capacity, 'Not charging'), Status.WAITING)

    def test_overshoot_requires_two_consecutive_charging_readings(self):
        self.assertEqual(self.see(81, 'Charging'), Status.WAITING)
        self.assertEqual(self.see(82, 'Charging'), Status.WAITING)
        self.assertEqual(self.see(83, 'Not charging'), Status.WAITING)
        self.assertEqual(self.see(83, 'Charging'), Status.WAITING)
        self.assertEqual(self.see(84, 'Charging'), Status.OVERSHOT)

    def test_overshoot_supersedes_a_stop_if_charging_resumes(self):
        self.see(79, 'Charging')
        self.see(80, 'Not charging')
        self.assertEqual(self.see(80, 'Not charging'), Status.STOPPED)
        self.see(82, 'Charging')
        self.assertEqual(self.see(83, 'Charging'), Status.OVERSHOT)

    def test_unplug_or_missing_telemetry_breaks_the_sequence(self):
        for power, result in ((False, Status.UNPLUGGED), (None, Status.UNAVAILABLE)):
            with self.subTest(power=power):
                self.see(79, 'Charging')
                self.see(80, 'Not charging')
                self.assertEqual(self.see(80, 'Not charging', online=power), result)
                self.assertEqual(self.see(80, 'Not charging'), Status.WAITING)
                self.assertEqual(self.see(80, 'Not charging'), Status.WAITING)

    def test_threshold_drift_invalidates_evidence_even_with_same_upper_limit(self):
        self.see(79, 'Charging')
        self.see(80, 'Not charging')
        self.assertEqual(self.see(80, 'Not charging'), Status.STOPPED)
        self.assertEqual(self.see(80, 'Not charging', actual=(95, 80)), Status.CHANGED)
        self.assertEqual(self.see(80, 'Not charging'), Status.WAITING)

    def test_monitoring_gap_cannot_confirm_a_stop(self):
        self.see(79, 'Charging')
        self.see(80, 'Not charging')
        self.assertEqual(self.see(80, 'Not charging', elapsed=45), Status.WAITING)
        self.assertEqual(self.see(80, 'Not charging'), Status.WAITING)

    def test_manual_refresh_cannot_confirm_a_stop_early(self):
        self.see(79, 'Charging')
        self.see(80, 'Not charging')
        self.assertEqual(self.see(80, 'Not charging', elapsed=1, count=False), Status.WATCHING)
        self.assertEqual(self.see(80, 'Not charging', elapsed=4), Status.STOPPED)

    def test_manual_refresh_detects_unplug_between_periodic_reads(self):
        self.see(79, 'Charging')
        self.see(80, 'Not charging')
        self.assertEqual(
            self.see(80, 'Discharging', online=False, elapsed=1, count=False), Status.UNPLUGGED,
        )
        self.assertEqual(self.see(80, 'Not charging', elapsed=4), Status.WAITING)

    def test_no_observation_with_limit_disabled_or_without_previous_setting(self):
        self.setting = (0, 100)
        self.assertEqual(self.see(100, 'Full', actual=(0, 100)), Status.DISABLED)
        self.setting = None
        self.assertEqual(self.see(100, 'Full'), Status.NO_SETTING)


if __name__ == '__main__':
    unittest.main()
