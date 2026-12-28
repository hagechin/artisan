"""Bounded, read-only discovery of roast profiles in a user-selected folder."""

import ast
from datetime import UTC, datetime
import math
import re
import unicodedata
from pathlib import Path
from typing import Any

MAX_FILES = 500
MAX_PROFILE_BYTES = 24 * 1024 * 1024


def inspect_log(path: Path) -> dict[str, Any]:
    """Return bounded, channel-neutral data for comparing a selected profile."""
    if path.stat().st_size > MAX_PROFILE_BYTES:
        raise ValueError('Profile exceeds the read limit')
    profile = ast.literal_eval(path.read_text(encoding='utf-8'))
    if not isinstance(profile, dict):
        raise ValueError('Invalid profile')
    times = profile.get('timex')
    indices = profile.get('timeindex')
    if not isinstance(times, (list, tuple)) or not isinstance(indices, (list, tuple)) or len(indices) < 7:
        raise ValueError('Profile has no usable event timeline')
    charge = indices[0]
    if (type(charge) is not int or not 0 <= charge < len(times)
            or not isinstance(times[charge], (int, float)) or not math.isfinite(times[charge])):
        raise ValueError('Profile has no valid CHARGE event')
    origin = times[charge]
    labels = ('charge', 'dry', 'first_crack_start', 'first_crack_end',
              'second_crack_start', 'second_crack_end', 'drop')
    events: dict[str, float] = {}
    for position, label in enumerate(labels):
        index = indices[position]
        if type(index) is int and (position == 0 or index > 0) and charge <= index < len(times):
            value = times[index]
            if isinstance(value, (int, float)) and math.isfinite(value):
                events[label] = round(value - origin, 1)
    end = indices[6] if type(indices[6]) is int and indices[6] > charge else len(times) - 1
    end = min(end, len(times) - 1)
    if end < charge:
        raise ValueError('Profile has no recorded roast interval')
    step = max(1, math.ceil((end - charge) / 59))
    sample_indices = list(range(charge, end + 1, step))
    if sample_indices[-1] != end:
        sample_indices.append(end)
    curves = []
    for channel in (1, 2):
        values = profile.get(f'temp{channel}')
        if not isinstance(values, (list, tuple)):
            continue
        samples = []
        for index in sample_indices:
            if index >= len(values):
                break
            time, temperature = times[index], values[index]
            if (isinstance(time, (int, float)) and math.isfinite(time)
                    and isinstance(temperature, (int, float)) and math.isfinite(temperature)
                    and temperature >= 0):
                samples.append([round(time - origin, 1), round(temperature, 2)])
        curves.append({'channel': channel, 'samples': samples})
    fc, drop = events.get('first_crack_start'), events.get('drop')
    development = round(drop - fc, 1) if fc is not None and drop is not None and drop > fc else None
    weight = profile.get('weight')
    weights = [value if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 else None
               for value in weight[:2]] if isinstance(weight, (list, tuple)) else []
    weights += [None] * (2 - len(weights))
    epoch = profile.get('roastepoch')
    roast_date = (datetime.fromtimestamp(epoch, UTC).isoformat(timespec='minutes')
                  if isinstance(epoch, (int, float)) and 0 < epoch < 253402300800 else None)
    return {'title': str(profile.get('title') or '')[:200] or None,
            'beans': str(profile.get('beans') or '')[:500] or None,
            'roasted_at_utc': roast_date,
            'green_weight': weights[0], 'roasted_weight': weights[1],
            'weight_unit': str(weight[2])[:12] if isinstance(weight, (list, tuple)) and len(weight) > 2 else None,
            'weight_loss_percent': round(100 * (weights[0] - weights[1]) / weights[0], 1)
            if weights[0] and weights[1] is not None and weights[1] <= weights[0] else None,
            'events_seconds_from_charge': events,
            'development_seconds': development,
            'development_ratio_percent': round(100 * development / drop, 1)
            if development is not None and drop else None,
            'temperature_unit': profile.get('mode') if profile.get('mode') in ('C', 'F') else None,
            'roaster_type': str(profile.get('roastertype'))[:100] if profile.get('roastertype') else None,
            'sensor_mapping': None,
            'channel_curves': curves}


def search_key(text: str) -> str:
    # macOS filenames may store kana and voicing marks separately.
    return unicodedata.normalize('NFKC', text).casefold().strip()


def _profile_text(value: Any) -> str:
    # Older Artisan profiles store literal backslash-u sequences inside strings.
    return re.sub(r'\\u([0-9A-Fa-f]{4})', lambda m: chr(int(m[1], 16))
                  if not 0xD800 <= int(m[1], 16) <= 0xDFFF else m[0], str(value or ''))


def search_logs(folder: Path, query: str, limit: int = 10, *,
                stats: dict[str, int] | None = None) -> list[tuple[Path, dict[str, Any]]]:
    needle = search_key(query)
    root = folder.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Log folder is not a directory')
    matches: list[tuple[Path, dict[str, Any], float]] = []
    paths = list(root.rglob('*.alog', case_sensitive=False))
    skipped = 0
    def modified(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0
    paths.sort(key=modified, reverse=True)
    for path in paths[:MAX_FILES]:
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root) or not resolved.is_file():
                continue
            stat = resolved.stat()
            if stat.st_size > MAX_PROFILE_BYTES:
                skipped += 1
                continue
            profile = ast.literal_eval(resolved.read_text(encoding='utf-8'))
            if not isinstance(profile, dict):
                skipped += 1
                continue
            title = _profile_text(profile.get('title'))
            beans = _profile_text(profile.get('beans'))
            if not any(needle in search_key(field) for field in (path.name, title, beans)):
                continue
            epoch = profile.get('roastepoch')
            roast_epoch = float(epoch) if isinstance(epoch, (int, float)) and epoch > 0 else None
            roast_date = (datetime.fromtimestamp(roast_epoch, UTC).isoformat(timespec='minutes')
                          if roast_epoch is not None else None)
            weight = profile.get('weight')
            green_weight = (weight[0] if isinstance(weight, (list, tuple)) and len(weight) > 0
                            and isinstance(weight[0], (int, float)) else None)
            roasted_weight = (weight[1] if isinstance(weight, (list, tuple)) and len(weight) > 1
                              and isinstance(weight[1], (int, float)) else None)
            timex = profile.get('timex')
            duration = (round(timex[-1] - timex[0], 1) if isinstance(timex, (list, tuple)) and len(timex) > 1
                        and isinstance(timex[0], (int, float)) and isinstance(timex[-1], (int, float)) else None)
            metadata = {
                'filename': path.name,
                'title': title[:200] or None,
                'beans': beans[:500] or None,
                'roasted_at_utc': roast_date,
                'modified_at_utc': datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec='minutes'),
                'date_basis': 'roast' if roast_epoch is not None else 'file_modified',
                'green_weight': green_weight,
                'roasted_weight': roasted_weight,
                'weight_unit': str(weight[2])[:12] if isinstance(weight, (list, tuple)) and len(weight) > 2 else None,
                'duration_s': duration,
                'recorded_device': None,
                'sensor_mapping': None,
            }
            matches.append((resolved, metadata, roast_epoch if roast_epoch is not None else stat.st_mtime))
        except (OSError, UnicodeError, SyntaxError, ValueError, TypeError, OverflowError, RecursionError):
            skipped += 1
            continue
    if stats is not None:
        stats.update(total=len(paths), skipped=skipped, matches=len(matches))
    matches.sort(key=lambda item: item[2], reverse=True)
    return [(path, metadata) for path, metadata, _ in matches[:limit]]
