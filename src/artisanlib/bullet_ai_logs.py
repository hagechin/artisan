"""Bounded, read-only discovery of roast profiles in a user-selected folder."""

import ast
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_FILES = 500
MAX_PROFILE_BYTES = 24 * 1024 * 1024


def search_logs(folder: Path, query: str, limit: int = 10) -> list[tuple[Path, dict[str, Any]]]:
    root = folder.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Log folder is not a directory')
    matches: list[tuple[Path, dict[str, Any], float]] = []
    paths = list(root.glob('*.alog'))
    def modified(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0
    paths.sort(key=modified, reverse=True)
    for path in paths[:MAX_FILES]:
        try:
            resolved = path.resolve(strict=True)
            if resolved.parent != root or not resolved.is_file():
                continue
            stat = resolved.stat()
            if stat.st_size > MAX_PROFILE_BYTES:
                continue
            profile = ast.literal_eval(resolved.read_text(encoding='utf-8'))
            if not isinstance(profile, dict):
                continue
            title = str(profile.get('title') or '')[:200]
            beans = str(profile.get('beans') or '')[:500]
            if query.casefold() not in (path.name + ' ' + title + ' ' + beans).casefold():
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
                'title': title or None,
                'beans': beans or None,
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
            continue
    matches.sort(key=lambda item: item[2], reverse=True)
    return [(path, metadata) for path, metadata, _ in matches[:limit]]
