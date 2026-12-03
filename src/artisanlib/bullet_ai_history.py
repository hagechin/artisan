"""Read-only profile loading for the AI history demo; never execute log contents."""


import ast
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import json
import math
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import Any

from artisanlib.bullet_ai import AIError

from artisanlib.bullet_ai_i18n import tr

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_SAMPLES = 20000


def _text(value: Any) -> str:
    return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else str(value or '')


def _numbers(value: Any, name: str, count: int | None = None) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) > MAX_SAMPLES:
        raise AIError(tr('Could not read the {v0} array.', v0=name))
    if count is not None and len(value) != count:
        raise AIError(tr('The number of {v0} values does not match the time data.', v0=name))
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value):
        raise AIError(tr('The {v0} data contains invalid measurements.', v0=name))
    return [float(v) for v in value]


def derive_ror(times: list[float], temperatures: list[float]) -> list[float | None]:
    """Approximate missing RoR with a centered 15-second temperature difference."""
    result: list[float | None] = []
    for time in times:
        left = bisect_left(times, time - 7.5)
        right = max(left, bisect_right(times, time + 7.5) - 1)
        span = times[right] - times[left]
        valid = span > 0 and temperatures[left] != -1 and temperatures[right] != -1
        result.append(round(60 * (temperatures[right] - temperatures[left]) / span, 3) if valid else None)
    return result


class _ReadLock:
    def __init__(self) -> None:
        self.lock = Lock()

    def tryAcquire(self, _count: int) -> bool:
        return self.lock.acquire(blocking=False)

    def release(self, _count: int) -> None:
        self.lock.release()


@dataclass
class HistoryProfile:
    data: dict[str, Any]
    source_kind: str

    def as_qmc(self) -> SimpleNamespace:
        data = self.data
        times, t1, t2 = data['timex'], data['temp1'], data['temp2']
        meter = _text(data.get('devices', ['Unknown'])[0])
        device = 99 if 'IBTS/BT' in meter else 83 if 'Aillio' in meter else 18
        return SimpleNamespace(
            profileDataSemaphore=_ReadLock(), flagon=False, flagstart=False,
            device=device, profile_meter=meter, mode=data.get('mode', 'C'),
            timex=times, temp1=t1, temp2=t2, timeindex=data['timeindex'],
            delta1=data.get('delta1') or derive_ror(times, t1),
            delta2=data.get('delta2') or derive_ror(times, t2),
            title=_text(data.get('title')), beans=_text(data.get('beans')),
            weight=data.get('weight', [0, 0, 'g']),
            roastingnotes=_text(data.get('roastingnotes')),
            ror_source=data.get('ror_source', '15-second centered estimate; not stored machine RoR'),
            specialevents=data.get('specialevents', []),
            specialeventstype=data.get('specialeventstype', []),
            specialeventsvalue=data.get('specialeventsvalue', []),
            specialeventsStrings=data.get('specialeventsStrings', []),
            etypes=[_text(v) for v in data.get('etypes', ['Air', 'Drum', 'Damper', 'Power', 'Other'])],
            eventsInternal2ExternalValue=lambda v: (0 if -1 <= v <= 1 else (1 if v > 0 else -1) * (int(round(abs(v) * 10)) - 10)),
            background=False, titleB='', timeB=[], temp1B=[], temp2B=[],
            timeindexB=[-1, 0, 0, 0, 0, 0, 0, 0],
        )


def _validate(data: dict[str, Any], kind: str) -> HistoryProfile:
    times = _numbers(data.get('timex'), tr('Time'))
    if len(times) < 2 or any(b < a for a, b in zip(times, times[1:])):
        raise AIError(tr('Use a roast log with times in ascending order.'))
    data['timex'] = times
    data['temp2'] = _numbers(data.get('temp2'), tr('Channel 2'), len(times))
    data['temp1'] = _numbers(data.get('temp1') or [-1.] * len(times), tr('Channel 1'), len(times))
    markers = data.get('timeindex', [-1, 0, 0, 0, 0, 0, 0, 0])
    if not isinstance(markers, (list, tuple)) or len(markers) != 8:
        raise AIError(tr('The roast event format is invalid.'))
    if any(not isinstance(v, int) or isinstance(v, bool) or not -1 <= v < len(times) for v in markers):
        raise AIError(tr('A roast event is outside the measurement range.'))
    data['timeindex'] = list(markers)
    if data.get('mode', 'C') not in ('C', 'F'):
        raise AIError(tr('Unknown temperature unit.'))
    for key in ('delta1', 'delta2'):
        values = data.get(key)
        if values is not None:
            if len(values) != len(times) or any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)) for v in values):
                raise AIError(tr('The RoR and temperature arrays have different lengths or invalid formats.'))
    events = data.get('specialevents', [])
    for key in ('specialeventstype', 'specialeventsvalue', 'specialeventsStrings'):
        if len(data.get(key, [])) != len(events):
            raise AIError(tr('The operation history arrays have different lengths.'))
    if any(not isinstance(v, int) or not 0 <= v < len(times) for v in events):
        raise AIError(tr('An operation timestamp is outside the measurement range.'))
    if not data.get('devices'):
        data['devices'] = ['Unknown']
    if not isinstance(data['devices'], (list, tuple)):
        raise AIError(tr('The recorded device name has an invalid format.'))
    weight = data.get('weight', [0, 0, 'g'])
    if not isinstance(weight, (list, tuple)) or len(weight) != 3:
        raise AIError(tr('The weight format is invalid.'))
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in weight[:2]):
        raise AIError(tr('The weight value is invalid.'))
    return HistoryProfile(data, kind)


def parse_history(data: dict[str, Any]) -> HistoryProfile:
    if 'beanTemperature' not in data:
        return _validate(dict(data), 'artisan')
    bt = _numbers(data['beanTemperature'], 'BT')
    second = _numbers(data.get('drumTemperature', [-1.] * len(bt)), 'DT/IBTS', len(bt))
    rate = data.get('sampleRate', 2)
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 < rate <= 100:
        raise AIError(tr('Could not read the RoasTime sampling interval.'))
    count = len(bt)
    if count < 2:
        raise AIError(tr('Not enough measurement data.'))
    def index(key: str, default: int, one_based: bool = False) -> int:
        value = data.get(key, default)
        if not isinstance(value, int) or isinstance(value, bool):
            raise AIError(tr('Invalid RoasTime {v0}.', v0=key))
        return max(0, min(value - int(one_based), count - 1))
    # Match the legacy Artisan RoasTime importer's index conventions.
    markers = [index('roastStartIndex', 0)]
    for key in ('indexYellowingStart', 'indexFirstCrackStart', 'indexFirstCrackEnd',
                'indexSecondCrackStart', 'indexSecondCrackEnd'):
        value = data.get(key, 0)
        if not isinstance(value, int) or isinstance(value, bool):
            raise AIError(tr('Invalid RoasTime {v0}.', v0=key))
        markers.append(index(key, 0, True) if value > 1 else 0)
    markers += [index('roastEndIndex', count - 1), 0]
    ibts = bool(data.get('IRSensor', 0))
    result: dict[str, Any] = {
        'title': _text(data.get('roastName', tr('RoasTime roast'))),
        'beans': _text(data.get('beanName', '')),
        'mode': 'C', 'timex': [i / rate for i in range(count)],
        'temp1': bt if ibts else second, 'temp2': second if ibts else bt,
        'timeindex': markers,
        'devices': ['Aillio Bullet R1 IBTS/BT' if ibts else 'Aillio Bullet R1 BT/DT'],
        'weight': [data.get('weightGreen', 0), data.get('weightRoasted', 0), 'g'],
        'etypes': ['Air', 'Drum', 'Damper', 'Power', 'Other'],
        'roastingnotes': _text(data.get('notes', '')),
        'specialevents': [], 'specialeventstype': [], 'specialeventsvalue': [], 'specialeventsStrings': [],
    }
    for channel, field in ((1, 'beanDerivative' if ibts else 'ibtsDerivative'), (2, 'ibtsDerivative' if ibts else 'beanDerivative')):
        values = data.get(field)
        if isinstance(values, list) and len(values) == count:
            result[f'delta{channel}'] = values
    result['ror_source'] = 'RoasTime stored derivatives; missing channels use a 15-second estimate'
    for action in data.get('actions', {}).get('actionTimeList', []):
        control = action.get('ctrlType')
        if control not in (0, 1, 2):
            continue
        value = action.get('value')
        at = action.get('index')
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not isinstance(at, int) or not 1 <= at <= count:
            raise AIError(tr('Could not read the RoasTime operation history.'))
        result['specialevents'].append(at - 1)
        result['specialeventstype'].append({0: 3, 1: 0, 2: 1}[control])
        result['specialeventsvalue'].append(1 + value)  # Artisan external scale = Bullet step * 10.
        result['specialeventsStrings'].append(f'{("P", "F", "D")[control]}{value:g}')
    return _validate(result, 'roastime')


def read_history(path: str | Path) -> HistoryProfile:
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise AIError(tr('Choose a roast log no larger than 8 MiB.'))
    text = path.read_text(encoding='utf-8-sig')
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:
            data = ast.literal_eval(text)
        except (ValueError, SyntaxError, RecursionError) as exc:
            raise AIError(tr('Choose an Artisan or RoasTime log.')) from exc
    if not isinstance(data, dict):
        raise AIError(tr('The roast log format is invalid.'))
    return parse_history(data)


def sample_profile() -> HistoryProfile:
    """Clearly labelled synthetic data, suitable for bundling in the application."""
    times = list(range(601))
    def bt(time: int) -> float:
        if time <= 60:
            return 180 - 90 * time / 60
        if time <= 240:
            return 90 + 70 * (time - 60) / 180
        if time <= 480:
            return 160 + 36 * (time - 240) / 240
        return 196 + 14 * (time - 480) / 120
    points = [round(bt(t), 3) for t in times]
    actions = [(0, 3, 8, 'P8'), (0, 0, 2, 'F2'), (240, 3, 7, 'P7'),
               (300, 0, 3, 'F3'), (360, 3, 6, 'P6'), (450, 0, 4, 'F4'),
               (480, 3, 5, 'P5'), (540, 0, 5, 'F5')]
    return _validate({
        'title': tr('Demo: Bullet 600 g (synthetic data)'), 'beans': tr('Demo coffee beans'),
        'mode': 'C', 'timex': times, 'temp1': points,
        'temp2': [round(v + 18 + 10 * math.exp(-t / 80), 3) for t, v in zip(times, points)],
        'timeindex': [0, 240, 480, 0, 0, 0, 600, 0],
        'devices': ['Aillio Bullet R1 IBTS/BT'], 'weight': [600, 520, 'g'],
        'roastingnotes': tr('Synthetic demo data, not measurements from a real roaster.'),
        'specialevents': [a[0] for a in actions], 'specialeventstype': [a[1] for a in actions],
        'specialeventsvalue': [1 + a[2] for a in actions], 'specialeventsStrings': [a[3] for a in actions],
        'etypes': ['Air', 'Drum', 'Damper', 'Power', 'Other'],
    }, 'synthetic')
