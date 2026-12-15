"""Local, notification-only roast plans. No network or machine commands."""


from copy import deepcopy
import math
from typing import Any

from artisanlib.bullet_ai import AIError


from artisanlib.bullet_ai_i18n import tr

class RoastGuidance:
    TRIGGERS = {'time', 'temperature_above', 'temperature_below', 'ror_above', 'ror_below'}

    def __init__(self) -> None:
        self.title = ''
        self.device_id: int | None = None
        self.ai_check = False
        self.steps: list[dict[str, Any]] = []
        self.states: list[str] = []
        self._previous: list[bool | None] = []
        self._elapsed: float | None = None
        self._recording = False
        self.status = tr('No plan is set.')

    def install(self, title: str, steps: list[dict[str, Any]], device_id: int | None = None,
                ai_check: bool = False) -> None:
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise AIError(tr('Enter a plan title of up to 200 characters.'))
        if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
            raise AIError(tr('Specify between 1 and 30 notifications.'))
        for step in steps:
            if not isinstance(step, dict) or set(step) - {'trigger', 'value', 'channel', 'after_seconds', 'before_seconds', 'message'}:
                raise AIError(tr('The notification definition is invalid.'))
            trigger, value = step.get('trigger'), step.get('value')
            if not isinstance(trigger, str) or trigger not in self.TRIGGERS or type(value) not in (int, float) or not math.isfinite(value):
                raise AIError(tr('Specify a valid notification condition and value.'))
            low, high = (0, 1800) if trigger == 'time' else (-50, 100) if trigger.startswith('ror_') else (0, 350)
            if not low <= value <= high:
                raise AIError(tr('The notification threshold is out of range.'))
            if trigger != 'time' and (type(step.get('channel')) is not int or step['channel'] not in (1, 2)):
                raise AIError(tr('Specify Artisan channel 1 or 2 for temperature and RoR notifications.'))
            after, before = step.get('after_seconds', 0), step.get('before_seconds', 3600)
            if type(after) is not int or type(before) is not int or not 0 <= after < before <= 3600:
                raise AIError(tr('Specify the notification window in seconds from CHARGE.'))
            if trigger == 'time' and not after <= value <= before:
                raise AIError(tr('The notification time must be within its active window.'))
            message = step.get('message')
            if not isinstance(message, str) or not message.strip() or len(message) > 600 or '\x00' in message:
                raise AIError(tr('Enter a notification message of up to 600 characters.'))
        if device_id is not None and type(device_id) is not int:
            raise AIError(tr('The plan device setting is invalid.'))
        if type(ai_check) is not bool:
            raise AIError(tr('The AI check setting is invalid.'))
        self.title, self.steps, self.device_id, self.ai_check = title.strip(), deepcopy(steps), device_id, ai_check
        self._reset()
        self.status = tr('Waiting for recording and CHARGE.')

    def _reset(self) -> None:
        self.states = ['pending'] * len(self.steps)
        self._previous = [None] * len(self.steps)
        self._elapsed = None
        self._recording = False

    def clear(self) -> None:
        self.title, self.steps = '', []
        self.device_id = None
        self.ai_check = False
        self._reset()
        self.status = tr('The plan has been cleared.')

    def export(self) -> dict[str, Any]:
        return {'title': self.title, 'steps': deepcopy(self.steps), 'device_id': self.device_id,
                'ai_check': self.ai_check}

    def describe(self) -> dict[str, Any]:
        return {**self.export(), 'states': list(self.states), 'status': self.status,
                'notification_only': not self.ai_check, 'time_origin': 'CHARGE', 'temperature_unit': 'C', 'ror_unit': 'C/min'}

    @staticmethod
    def condition_label(step: dict[str, Any]) -> str:
        trigger, value = step['trigger'], step['value']
        if trigger == 'time':
            seconds = int(value)
            return f'{seconds // 60}:{seconds % 60:02d}'
        channel = step['channel']
        comparison = tr(' or above') if trigger.endswith('above') else tr(' or below')
        unit = tr('°C/min') if trigger.startswith('ror_') else '℃'
        label = f'ch{channel} ' + ('RoR ' if trigger.startswith('ror_') else '') + f'{value:g}{unit}{comparison}'
        if step.get('after_seconds'):
            label += tr(' (after {v0} s)', v0=step['after_seconds'])
        return label

    def evaluate(self, snapshot: dict[str, Any], *, max_age_s: float = 5.) -> list[dict[str, Any]]:
        if not self.steps:
            return []
        if self.device_id is not None and snapshot.get('device_id') != self.device_id:
            self.status = tr('The device setting changed. Check the channels and set the plan again.')
            return []
        if snapshot.get('source') != 'recording':
            self._recording = False
            self.status = tr('Waiting for recording and CHARGE.')
            return []
        if not snapshot.get('recent_curve', {}).get('charge_recorded'):
            self.status = tr('Waiting for CHARGE.')
            return []
        current = snapshot.get('current', {})
        elapsed, age = current.get('time_s'), current.get('sample_age_s')
        if (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0
                or type(age) not in (int, float) or not math.isfinite(age) or not 0 <= age <= max_age_s):
            self.status = tr('Waiting for fresh measurements.')
            return []
        if not self._recording or (self._elapsed is not None and elapsed < self._elapsed - 2):
            self._reset()
            self._recording = True
        notifications = []
        for index, step in enumerate(self.steps):
            if self.states[index] != 'pending':
                continue
            after, before = step.get('after_seconds', 0), step.get('before_seconds', 3600)
            if elapsed > before:
                self.states[index] = 'skipped'
                continue
            trigger, value = step['trigger'], step['value']
            if trigger == 'time':
                if elapsed > value + max(5., max_age_s):
                    self.states[index] = 'skipped'
                    continue
                matched = elapsed >= value
                crossed = True
            else:
                suffix = 'ror_c_per_min' if trigger.startswith('ror_') else 'c'
                measured = current.get(f'channel_{step["channel"]}_{suffix}')
                if type(measured) not in (int, float) or not math.isfinite(measured):
                    continue
                matched = measured >= value if trigger.endswith('above') else measured <= value
                # Establish a baseline when a plan starts mid-roast. Do not
                # announce every condition that had already been reached.
                entered_window = self._elapsed is not None and self._elapsed < after <= elapsed
                crossed = self._previous[index] is False or entered_window
                self._previous[index] = matched
            if after <= elapsed <= before and matched and crossed:
                self.states[index] = 'notified'
                notifications.append({'step': index + 1, 'message': step['message'],
                                      'condition': self.condition_label(step), 'elapsed_s': elapsed})
        self._elapsed = elapsed
        remaining = self.states.count('pending')
        self.status = tr('Guidance active: {v0} remaining', v0=remaining) if remaining else tr('Guidance for this roast is complete.')
        return notifications
