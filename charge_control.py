"""Read FMB-P power telemetry and write the paired huawei-wmi threshold."""

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess


THRESHOLDS = Path('/sys/devices/platform/huawei-wmi/charge_control_thresholds')
BATTERY = Path('/sys/class/power_supply/BAT0')
AC_ONLINE = Path('/sys/class/power_supply/ADP1/online')
PKEXEC = Path('/usr/bin/pkexec')
TEE = Path('/usr/bin/tee')
Thresholds = tuple[int, int]
PRESETS: dict[int, Thresholds] = {70: (40, 70), 90: (70, 90), 100: (0, 100)}


class ChargeControlError(Exception):
    pass


@dataclass(frozen=True)
class PowerReading:
    capacity: int | None
    status: str | None
    online: bool | None


@dataclass(frozen=True)
class BatteryHealth:
    percent: float | None
    cycles: int | None


def thresholds_for(limit: int) -> Thresholds:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ChargeControlError('充电上限须为 1–100 的整数。')
    return PRESETS.get(limit, (max(0, limit - 5), limit))


def valid_setting(pair: object) -> bool:
    if not isinstance(pair, tuple) or len(pair) != 2:
        return False
    start, end = pair
    return (
        type(start) is int and type(end) is int
        and 0 <= start < end <= 100 and (end < 100 or start == 0)
    )


def read_thresholds() -> Thresholds:
    try:
        start, end = map(int, THRESHOLDS.read_text(encoding='ascii').split())
        if not (0 <= start <= 100 and 0 <= end <= 100):
            raise ValueError
    except FileNotFoundError as exc:
        raise ChargeControlError('找不到 huawei_wmi 充电控制接口。') from exc
    except OSError as exc:
        raise ChargeControlError(f'无法读取充电阈值：{exc.strerror}') from exc
    except ValueError as exc:
        raise ChargeControlError('驱动返回了无法识别的充电阈值。') from exc
    # A reversed pair can be read on the FMB-P. Display it, but never write one.
    return start, end


def read_value(path: Path) -> str | None:
    try:
        return path.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None


def read_number(path: Path) -> int | None:
    value = read_value(path)
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def read_power() -> PowerReading:
    capacity = read_number(BATTERY / 'capacity')
    if capacity is not None and not 0 <= capacity <= 100:
        capacity = None
    online = {'0': False, '1': True}.get(read_value(AC_ONLINE))
    return PowerReading(capacity, read_value(BATTERY / 'status'), online)


def read_health() -> BatteryHealth:
    cycles = read_number(BATTERY / 'cycle_count')
    if cycles is not None and cycles < 0:
        cycles = None
    for unit in ('charge', 'energy'):
        full = read_number(BATTERY / f'{unit}_full')
        design = read_number(BATTERY / f'{unit}_full_design')
        if full is not None and full > 0 and design is not None and design > 0:
            return BatteryHealth(100 * full / design, cycles)
    return BatteryHealth(None, cycles)


def write_unavailable() -> str | None:
    try:
        if os.statvfs(THRESHOLDS).f_flag & os.ST_RDONLY:
            return '当前环境的 /sys 是只读的。请在 Fedora 桌面直接运行本应用。'
    except OSError:
        return '充电控制接口不可用。'
    if not (PKEXEC.is_file() and TEE.is_file()):
        return '缺少系统的 pkexec 或 tee，无法请求管理员授权。'
    return None


def apply_thresholds(expected: Thresholds) -> None:
    if not valid_setting(expected):
        raise ChargeControlError('充电阈值无效。')
    if reason := write_unavailable():
        raise ChargeControlError(reason)
    start, end = expected
    try:
        # One paired write, with no shell or user-provided command/path.
        result = subprocess.run(
            [str(PKEXEC), '--disable-internal-agent', str(TEE), '--', str(THRESHOLDS)],
            input=f'{start} {end}\n',
            encoding='utf-8',
            errors='replace',
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise ChargeControlError(f'无法启动授权程序：{exc.strerror}') from exc
    if result.returncode == 126:
        raise ChargeControlError('已取消授权，未应用新设定。')
    if result.returncode == 127:
        raise ChargeControlError('未获得管理员授权，请在 Fedora 桌面会话中重试。')
    if result.returncode:
        detail = result.stderr.strip() or f'退出码 {result.returncode}'
        raise ChargeControlError(f'写入充电阈值失败：{detail}')
    try:
        actual = read_thresholds()
    except ChargeControlError as exc:
        raise ChargeControlError(f'写入完成，但无法验证读回值：{exc}') from exc
    if actual != expected:
        raise ChargeControlError(f'请求写入 {start}/{end}，驱动读回 {actual[0]}/{actual[1]}。')
