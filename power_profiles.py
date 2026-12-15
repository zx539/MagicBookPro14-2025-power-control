"""Use the system PowerProfiles service shared with GNOME Settings."""

from dataclasses import dataclass

from gi.repository import Gio, GLib


SERVICE = 'org.freedesktop.UPower.PowerProfiles'
OBJECT = '/org/freedesktop/UPower/PowerProfiles'
PROPERTIES = 'org.freedesktop.DBus.Properties'
MODES = {'power-saver': '省电', 'balanced': '平衡', 'performance': '性能'}


@dataclass(frozen=True)
class Profiles:
    active: str
    available: frozenset[str]


class ProfileError(Exception):
    pass


def _read(bus: Gio.DBusConnection) -> Profiles:
    reply = bus.call_sync(
        SERVICE, OBJECT, PROPERTIES, 'GetAll', GLib.Variant('(s)', (SERVICE,)),
        GLib.VariantType.new('(a{sv})'), Gio.DBusCallFlags.NONE, 3000, None,
    )
    properties, = reply.unpack()
    active = properties.get('ActiveProfile')
    profiles = properties.get('Profiles')
    if not isinstance(active, str) or not active or not isinstance(profiles, list):
        raise ProfileError('系统没有返回有效的电源模式。')
    available = frozenset(
        row['Profile'] for row in profiles
        if isinstance(row, dict) and isinstance(row.get('Profile'), str) and row['Profile'] in MODES
    )
    return Profiles(active, available)


def system_profiles(requested: str | None = None) -> Profiles:
    """Read on refresh. Only a user request can issue a Set, followed by readback."""
    if requested is not None and requested not in MODES:
        raise ProfileError('未知的电源模式。')
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        current = _read(bus)
        if requested is None or current.active == requested:
            return current
        if requested not in current.available:
            raise ProfileError('系统当前不提供此模式，请刷新后重试。')
        bus.call_sync(
            SERVICE, OBJECT, PROPERTIES, 'Set',
            GLib.Variant('(ssv)', (SERVICE, 'ActiveProfile', GLib.Variant('s', requested))),
            GLib.VariantType.new('()'), Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            30000, None,
        )
        return _read(bus)
    except GLib.Error as exc:
        if exc.matches(Gio.dbus_error_quark(), Gio.DBusError.ACCESS_DENIED) or 'AccessDenied' in exc.message:
            raise ProfileError('系统拒绝了电源模式请求，请检查桌面会话权限。') from exc
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
            raise ProfileError('电源服务响应超时，请刷新确认当前模式。') from exc
        if requested is not None:
            raise ProfileError('无法确认切换结果，请刷新查看系统当前模式。') from exc
        raise ProfileError('无法读取电源模式，请检查系统电源服务（tuned-ppd）。') from exc
