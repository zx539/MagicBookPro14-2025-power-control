import unittest
from unittest.mock import patch

from gi.repository import Gio, GLib

from power_profiles import ProfileError, system_profiles


def reply(active, choices=('balanced', 'power-saver', 'performance')):
    return GLib.Variant('(a{sv})', ({
        'ActiveProfile': GLib.Variant('s', active),
        'Profiles': GLib.Variant('aa{sv}', [
            {'Profile': GLib.Variant('s', name)} for name in choices
        ]),
    },))


class PowerProfileTests(unittest.TestCase):
    def setUp(self):
        bus = self.enterContext(patch.object(Gio, 'bus_get_sync')).return_value
        self.call = bus.call_sync

    def test_refresh_tracks_desktop_changes_without_writing(self):
        self.call.side_effect = [reply('balanced'), reply('performance')]
        self.assertEqual(system_profiles().active, 'balanced')
        self.assertEqual(system_profiles().active, 'performance')
        self.assertEqual([item.args[3] for item in self.call.call_args_list], ['GetAll', 'GetAll'])

    def test_switch_requests_the_desktop_profile_and_reads_back(self):
        self.call.side_effect = [reply('balanced'), GLib.Variant('()', ()), reply('power-saver')]
        self.assertEqual(system_profiles('power-saver').active, 'power-saver')
        write = self.call.call_args_list[1].args
        self.assertEqual(write[3], 'Set')
        self.assertEqual(write[4].unpack(), (
            'org.freedesktop.UPower.PowerProfiles', 'ActiveProfile', 'power-saver',
        ))

    def test_readback_wins_when_switch_did_not_take_effect(self):
        self.call.side_effect = [reply('balanced'), GLib.Variant('()', ()), reply('balanced')]
        self.assertEqual(system_profiles('performance').active, 'balanced')
        self.assertEqual(self.call.call_count, 3)

    def test_unsupported_and_already_active_modes_do_not_write(self):
        self.call.return_value = reply('balanced', ('balanced', 'power-saver'))
        self.assertNotIn('performance', system_profiles('balanced').available)
        with self.assertRaises(ProfileError):
            system_profiles('performance')
        with self.assertRaises(ProfileError):
            system_profiles('balanced-battery')
        self.assertEqual(self.call.call_count, 2)

    def test_permission_error_is_reported(self):
        denied = GLib.Error.new_literal(Gio.dbus_error_quark(), 'denied', Gio.DBusError.ACCESS_DENIED)
        self.call.side_effect = [reply('balanced'), denied]
        with self.assertRaisesRegex(ProfileError, '拒绝'):
            system_profiles('power-saver')

    def test_incomplete_response_is_unavailable(self):
        self.call.return_value = GLib.Variant('(a{sv})', ({},))
        with self.assertRaisesRegex(ProfileError, '有效'):
            system_profiles()
