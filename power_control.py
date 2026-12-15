#!/usr/bin/python3
"""A GNOME charge-limit app for the HONOR MagicBook Pro 14 (FMB-P)."""

from pathlib import Path
from threading import Thread
from time import CLOCK_BOOTTIME, clock_gettime

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Gtk

from charge_control import (
    ChargeControlError, PRESETS, PowerReading, Thresholds, read_health, read_power,
    read_thresholds, thresholds_for, write_unavailable,
)
from charge_observation import Observation, POLL_SECONDS, Status
from power_profiles import MODES, ProfileError, Profiles, system_profiles
from setting_store import SettingStore, apply_and_remember


APP_ID = 'io.github.fjwh.HonorBatteryLimit'
APP_NAME = '荣耀充电上限'
BATTERY_STATUS = {
    'Charging': '正在充电',
    'Discharging': '正在放电',
    'Not charging': '未充电',
    'Full': '已充满',
}
AC_STATUS = {True: '已接电', False: '未接电', None: '电源状态未知'}
OBSERVATION_MESSAGES = {
    Status.NO_SETTING: '应用一个上限后开始观察。',
    Status.CHANGED: '当前阈值与上次设定不同，旧验证结果已作废。不会自动改回。',
    Status.DISABLED: '限充已关闭，不验证停充。',
    Status.UNAVAILABLE: '当前读数不足以验证；之前的观察已中断。',
    Status.UNPLUGGED: '尚未验证：请接电并保持窗口打开。',
    Status.WAITING: '尚未验证：正在等待观察到目标以下充电。',
    Status.WATCHING: '已观察到目标以下充电，正在等待目标附近停充。',
    Status.STOPPED: '本轮观察到目标附近停充。',
    Status.OVERSHOT: '本轮观察到超过目标仍在充电。固件可能没有执行此上限。',
}


def label(text: str, *styles: str) -> Gtk.Label:
    widget = Gtk.Label(label=text, wrap=True, xalign=0)
    for style in styles:
        widget.add_css_class(style)
    return widget


def icon(name: str, size: int = 16) -> Gtk.Image:
    return Gtk.Image(icon_name=name, pixel_size=size)


def metric(title: str, symbol: str, description: str) -> tuple[Gtk.Box, Gtk.Label]:
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
    card.add_css_class('card')
    card.add_css_class('battery-metric')
    header = Gtk.Box(spacing=7)
    header.append(icon(symbol))
    header.append(label(title, 'heading'))
    card.append(header)
    value = label('—', 'title-1', 'battery-value')
    card.append(value)
    card.append(label(description, 'caption', 'dim-label'))
    return card, value


def battery_icon(power: PowerReading) -> str:
    if power.capacity is None:
        return 'battery-missing-symbolic'
    level = ((power.capacity + 5) // 10) * 10
    if power.status == 'Charging':
        return 'battery-full-charging-symbolic' if level == 100 else f'battery-level-{level}-charging-symbolic'
    suffix = '-plugged-in' if power.online else ''
    return f'battery-level-{level}{suffix}-symbolic'


def describe(pair: Thresholds) -> str:
    if pair == PRESETS[100]:
        return '关闭上限（0% 开始 · 100% 停止）'
    return f'{pair[0]}% 开始 · {pair[1]}% 停止'


class BatteryWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title=APP_NAME, default_width=570, default_height=840)
        self.busy = False
        self.profile_pending = False
        self.switching_profile = False
        self.queued_mode: str | None = None
        self.closed = False
        self.store = SettingStore.for_user()
        self.last_setting = self.store.load()
        self.observation = Observation()
        self.pair: Thresholds | None = None
        self.unavailable: str | None = None
        self.write_message = ''
        self.poll_source = 0
        self.connect('close-request', self.on_close)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=APP_NAME, subtitle='MagicBook Pro 14 · 2025'))
        self.refresh_button = Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='刷新读数')
        self.refresh_button.connect('clicked', lambda _: self.refresh())
        header.pack_end(self.refresh_button)
        toolbar.add_top_bar(header)
        self.set_content(toolbar)

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        toolbar.set_content(scroll)
        clamp = Adw.Clamp(maximum_size=610)
        scroll.set_child(clamp)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(content, f'set_margin_{side}')(24)
        clamp.set_child(content)

        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        hero.add_css_class('card')
        hero.add_css_class('battery-hero')
        hero_row = Gtk.Box(spacing=14)
        charge = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        charge.append(label('当前电量', 'heading'))
        self.capacity = label('—', 'battery-capacity', 'battery-value')
        charge.append(self.capacity)
        hero_row.append(charge)
        self.battery_symbol = icon('battery-symbolic', 52)
        self.battery_symbol.add_css_class('accent')
        hero_row.append(self.battery_symbol)
        hero.append(hero_row)
        self.progress = Gtk.ProgressBar()
        self.progress.add_css_class('battery-progress')
        hero.append(self.progress)
        self.battery_status = label('', 'caption', 'dim-label')
        hero.append(self.battery_status)

        overview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        overview.append(hero)
        metrics = Gtk.Box(spacing=12, homogeneous=True)
        health_card, self.health_percent = metric('电池健康度', 'battery-good-symbolic', '满充容量 ÷ 设计容量')
        cycles_card, self.cycle_count = metric('累计充电循环', 'view-refresh-symbolic', '电池控制器记录')
        metrics.append(health_card)
        metrics.append(cycles_card)
        overview.append(metrics)
        content.append(overview)

        modes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        modes.add_css_class('card')
        modes.add_css_class('battery-monitor')
        mode_header = Gtk.Box(spacing=8)
        mode_header.append(label('电源模式', 'heading'))
        self.mode_status = label('正在读取…', 'caption', 'dim-label')
        self.mode_status.set_hexpand(True)
        self.mode_status.set_xalign(1)
        mode_header.append(self.mode_status)
        modes.append(mode_header)
        choices = Gtk.Box(spacing=8, homogeneous=True)
        self.mode_buttons = {}
        for mode, title in MODES.items():
            button = Gtk.Button(label=title, sensitive=False)
            button.connect('clicked', lambda _, target: self.load_modes(target), mode)
            choices.append(button)
            self.mode_buttons[mode] = button
        modes.append(choices)
        self.mode_notice = label('', 'caption', 'warning')
        self.mode_notice.set_visible(False)
        modes.append(self.mode_notice)
        content.append(modes)

        group = Adw.PreferencesGroup(title='充电上限')
        self.thresholds = Adw.ActionRow(title='驱动当前值')
        self.thresholds.add_prefix(icon('battery-action-symbolic'))
        group.add(self.thresholds)
        self.last_thresholds = Adw.ActionRow(title='上次设定')
        self.last_thresholds.add_prefix(icon('document-open-recent-symbolic'))
        self.restore = Gtk.Button(label='重新应用', valign=Gtk.Align.CENTER, tooltip_text='重新应用上次设定')
        self.restore.connect('clicked', self.restore_setting)
        self.last_thresholds.add_suffix(self.restore)
        group.add(self.last_thresholds)

        self.buttons = {}
        for limit, pair in PRESETS.items():
            title = f'{limit}% 上限' if limit != 100 else '关闭上限（100%）'
            row = Adw.ActionRow(title=title, subtitle=describe(pair) if limit != 100 else '恢复正常充电')
            button = Gtk.Button(label='应用', valign=Gtk.Align.CENTER, tooltip_text=f'应用：{title}')
            button.connect('clicked', lambda _, setting: self.apply(setting), pair)
            row.add_suffix(button)
            row.set_activatable_widget(button)
            self.buttons[limit] = button
            group.add(row)

        self.custom_row = Adw.ActionRow(title='自定义上限（%）')
        self.custom_input = Gtk.Entry(
            input_purpose=Gtk.InputPurpose.DIGITS, width_chars=5, max_width_chars=5,
            placeholder_text='1–99', valign=Gtk.Align.CENTER, tooltip_text='输入 1–99 的整数',
        )
        self.custom_input.connect('changed', lambda _: self.render_custom())
        self.custom_row.add_suffix(self.custom_input)
        self.custom_button = Gtk.Button(label='应用', valign=Gtk.Align.CENTER)
        self.custom_button.add_css_class('suggested-action')
        self.custom_button.connect('clicked', self.apply_custom)
        self.custom_row.add_suffix(self.custom_button)
        group.add(self.custom_row)
        content.append(group)

        monitor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        monitor.add_css_class('card')
        monitor.add_css_class('battery-monitor')
        monitor_header = Gtk.Box(spacing=8)
        self.observation_symbol = icon('dialog-information-symbolic')
        monitor_header.append(self.observation_symbol)
        monitor_header.append(label('停充观察', 'heading'))
        monitor.append(monitor_header)
        self.verification = label('')
        monitor.append(self.verification)
        self.hint = label('', 'dim-label', 'caption')
        monitor.append(self.hint)
        content.append(monitor)

        self.notice = label('', 'dim-label')
        content.append(self.notice)
        self.refresh()
        self.poll_source = GLib.timeout_add(POLL_SECONDS * 1000, self.poll)

    def on_close(self, _window: Gtk.Window) -> bool:
        if self.busy or self.switching_profile or self.queued_mode:
            return True
        self.closed = True
        if self.poll_source:
            GLib.source_remove(self.poll_source)
            self.poll_source = 0
        return False

    def poll(self) -> bool:
        self.refresh(count=True)
        return GLib.SOURCE_CONTINUE

    def refresh(self, *, count: bool = False) -> None:
        self.load_modes()
        power = read_power()
        health = read_health()
        self.capacity.set_label(f'{power.capacity}%' if power.capacity is not None else '—')
        self.battery_symbol.set_from_icon_name(battery_icon(power))
        self.progress.set_visible(power.capacity is not None)
        if power.capacity is not None:
            self.progress.set_fraction(power.capacity / 100)
        self.battery_status.set_label(
            f'{AC_STATUS[power.online]} · {BATTERY_STATUS.get(power.status, "电池状态未知")}',
        )
        self.health_percent.set_label(f'{health.percent:.1f}%' if health.percent is not None else '—')
        self.health_percent.set_tooltip_text('未能读取满充容量和设计容量' if health.percent is None else None)
        self.cycle_count.set_label(f'{health.cycles} 次' if health.cycles is not None else '—')
        self.cycle_count.set_tooltip_text('电池未提供循环次数' if health.cycles is None else None)
        try:
            self.pair = read_thresholds()
            warning = '（顺序异常）' if self.pair[0] > self.pair[1] else ''
            self.thresholds.set_subtitle(f'{describe(self.pair)}{warning}')
            self.unavailable = write_unavailable()
        except ChargeControlError as exc:
            self.pair = None
            self.thresholds.set_subtitle('无法读取')
            self.unavailable = str(exc)

        last = self.last_setting
        self.last_thresholds.set_subtitle(describe(last) if last else '无记录')
        self.restore.set_visible(last is not None and last != self.pair)
        self.restore.set_sensitive(not self.busy and self.unavailable is None)
        for limit, button in self.buttons.items():
            current = self.pair == last == PRESETS[limit]
            button.set_label('当前' if current else '应用')
            button.set_sensitive(not self.busy and self.unavailable is None and not current)
        self.refresh_button.set_sensitive(not self.busy)
        self.custom_input.set_sensitive(not self.busy)
        self.render_custom()

        if self.busy:
            self.render_verification('写入期间暂停观察。')
            self.hint.set_visible(False)
        else:
            # CLOCK_BOOTTIME advances in suspend, so sleeping breaks the sample chain.
            result = self.observation.update(
                clock_gettime(CLOCK_BOOTTIME), last, self.pair, power, count=count,
            )
            self.render_verification(OBSERVATION_MESSAGES[result], result)
            self.hint.set_visible(result in (Status.WAITING, Status.UNPLUGGED, Status.WATCHING))
            if result in (Status.WAITING, Status.UNPLUGGED) and last:
                if last[0] > 0:
                    text = f'若接电未开始充电，可先拔电用到低于 {last[0]}%，再接电并保持窗口打开。'
                else:
                    text = '此档的起充点为 0%；是否开始充电由固件决定，请勿为验证而耗尽电池。'
                self.hint.set_label(text)
            elif result is Status.WATCHING:
                self.hint.set_label('请保持接电和窗口打开；每 5 秒读取一次。')
        messages = '\n'.join(dict.fromkeys(filter(None, (self.write_message, self.unavailable))))
        self.notice.set_label(messages)
        self.notice.set_visible(bool(messages))

    def load_modes(self, requested: str | None = None) -> None:
        if self.closed or self.switching_profile:
            return
        if self.profile_pending:
            # A click can arrive during a background status refresh.
            if requested is not None:
                self.queued_mode = requested
            return
        self.profile_pending = True
        self.switching_profile = requested is not None
        if requested is not None:
            self.mode_status.set_label(f'正在切换到{MODES[requested]}…')
            self.mode_notice.set_visible(False)
            for button in self.mode_buttons.values():
                button.set_sensitive(False)
        Thread(target=self.query_modes, args=(requested,), daemon=True).start()

    def query_modes(self, requested: str | None) -> None:
        try:
            state = system_profiles(requested)
        except ProfileError as exc:
            GLib.idle_add(self.show_modes, None, requested, str(exc))
        else:
            GLib.idle_add(self.show_modes, state, requested, '')

    def show_modes(self, state: Profiles | None, requested: str | None, error: str) -> bool:
        self.profile_pending = self.switching_profile = False
        if self.closed:
            return GLib.SOURCE_REMOVE
        if self.queued_mode is not None:
            target, self.queued_mode = self.queued_mode, None
            self.load_modes(target)
            return GLib.SOURCE_REMOVE
        active = state.active if state else None
        name = MODES.get(active, active) if active else '未知'
        self.mode_status.set_label(f'当前 · {name}')
        if state and requested and active != requested:
            error = f'请求切换到{MODES[requested]}，系统当前仍为{name}。'
        for mode, button in self.mode_buttons.items():
            available = state is not None and mode in state.available
            button.set_sensitive(available and mode != active)
            button.set_tooltip_text(None if available else '当前无法使用此模式')
            if mode == active:
                button.add_css_class('suggested-action')
            else:
                button.remove_css_class('suggested-action')
        self.mode_notice.set_label(error)
        self.mode_notice.set_visible(bool(error))
        return GLib.SOURCE_REMOVE

    def render_verification(self, message: str, result: Status | None = None) -> None:
        self.verification.set_label(message)
        for style in ('success', 'warning'):
            self.observation_symbol.remove_css_class(style)
            self.verification.remove_css_class(style)
        if result is Status.STOPPED:
            self.observation_symbol.set_from_icon_name('object-select-symbolic')
            self.observation_symbol.add_css_class('success')
            self.verification.add_css_class('success')
        elif result in (Status.OVERSHOT, Status.CHANGED):
            self.observation_symbol.set_from_icon_name('dialog-warning-symbolic')
            self.observation_symbol.add_css_class('warning')
            self.verification.add_css_class('warning')
        else:
            self.observation_symbol.set_from_icon_name('dialog-information-symbolic')

    def custom_setting(self) -> Thresholds | None:
        text = self.custom_input.get_text().strip()
        if len(text) in (1, 2) and text.isdecimal() and 1 <= int(text) <= 99:
            return thresholds_for(int(text))
        return None

    def render_custom(self) -> None:
        setting = self.custom_setting()
        self.custom_row.set_subtitle(describe(setting) if setting else '输入 1–99 的整数')
        self.custom_button.set_sensitive(setting is not None and not self.busy and self.unavailable is None)

    def apply_custom(self, _widget: Gtk.Widget) -> None:
        if setting := self.custom_setting():
            self.apply(setting)

    def restore_setting(self, _button: Gtk.Button) -> None:
        if self.last_setting is not None:
            self.apply(self.last_setting)

    def apply(self, setting: Thresholds) -> None:
        if self.busy or self.unavailable is not None:
            return
        self.busy = True
        self.observation.reset()
        self.write_message = '正在等待管理员授权并写入…'
        self.refresh()
        Thread(target=self.run_write, args=(setting,)).start()

    def run_write(self, setting: Thresholds) -> None:
        try:
            warning = apply_and_remember(setting, self.store)
        except ChargeControlError as exc:
            GLib.idle_add(self.finish_write, None, str(exc))
        else:
            GLib.idle_add(self.finish_write, setting, warning or '上次操作：写入时驱动读回一致。')

    def finish_write(self, setting: Thresholds | None, message: str) -> bool:
        if setting is not None:
            self.last_setting = setting
        self.busy = False
        self.write_message = message
        self.refresh()
        return GLib.SOURCE_REMOVE


class BatteryApp(Adw.Application):
    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            provider = Gtk.CssProvider()
            provider.load_from_path(str(Path(__file__).with_name('style.css')))
            Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self) -> None:
        window = self.get_active_window() or BatteryWindow(self)
        window.present()


if __name__ == '__main__':
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        raise SystemExit('无法连接图形桌面，请在 Fedora 桌面的终端中运行。')
    GLib.set_application_name(APP_NAME)
    raise SystemExit(BatteryApp(application_id=APP_ID).run())
