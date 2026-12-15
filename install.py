#!/usr/bin/python3
"""Install the app and its launcher for the current desktop user."""

import os
from pathlib import Path
from shutil import copyfile


def desktop_exec_arg(path: Path) -> str:
    # Escape the Exec argument, then escape backslashes for the desktop entry string.
    escaped = str(path).replace('%', '%%')
    for char in ('\\', '"', '$', '`'):
        escaped = escaped.replace(char, '\\' + char)
    return '"' + escaped.replace('\\', '\\\\').replace('\n', r'\n').replace('\r', r'\r') + '"'


def main() -> None:
    if os.geteuid() == 0:
        raise SystemExit('请使用普通桌面用户安装，不要加 sudo。')
    source = Path(__file__).resolve().parent
    data = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not data.is_absolute():
        data = Path.home() / '.local/share'
    app = data / 'honor-battery-limit'
    app.mkdir(parents=True, exist_ok=True)
    for name in (
        'power_control.py', 'power_profiles.py', 'charge_control.py',
        'charge_observation.py', 'setting_store.py', 'style.css',
    ):
        if not (app / name).exists() or not (app / name).samefile(source / name):
            copyfile(source / name, app / name)

    launcher = data / 'applications/io.github.fjwh.HonorBatteryLimit.desktop'
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(
        '[Desktop Entry]\n'
        'Type=Application\n'
        'Name=HONOR Battery Limit\n'
        'Name[zh_CN]=荣耀充电上限\n'
        'Comment=Adjust and observe the charging limit on the HONOR MagicBook Pro 14\n'
        'Comment[zh_CN]=切换系统电源模式，设置并观察荣耀 MagicBook Pro 14 的充电上限\n'
        f'Exec=/usr/bin/python3 {desktop_exec_arg(app / "power_control.py")}\n'
        'Icon=battery-symbolic\n'
        'Terminal=false\n'
        'Categories=Utility;\n',
        encoding='utf-8',
    )
    print('已安装：在 GNOME 应用列表搜索「荣耀充电上限」或「HONOR Battery Limit」。')


if __name__ == '__main__':
    main()
