"""Remember the last confirmed write, never change hardware on load."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from charge_control import Thresholds, apply_thresholds, valid_setting


class SettingStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def for_user(cls) -> 'SettingStore':
        state = Path(os.environ.get('XDG_STATE_HOME', ''))
        if not state.is_absolute():
            state = Path.home() / '.local/state'
        return cls(state / 'honor-battery-limit' / 'last-setting')

    def load(self) -> Thresholds | None:
        try:
            start, end = map(int, self.path.read_text(encoding='ascii').split())
        except (OSError, ValueError):
            return None
        pair = (start, end)
        return pair if valid_setting(pair) else None

    def save(self, setting: Thresholds) -> None:
        if not valid_setting(setting):
            raise ValueError('Invalid saved threshold pair')
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode='w', encoding='ascii', dir=self.path.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(f'{setting[0]} {setting[1]}\n')
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def apply_and_remember(setting: Thresholds, store: SettingStore) -> str | None:
    """Write once and save only matching readback; return any persistence warning."""
    apply_thresholds(setting)
    try:
        store.save(setting)
    except OSError:
        return '驱动读回一致，但未能保存记录；重新打开后可能无法恢复本次设定。'
    return None
