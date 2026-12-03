"""History demo using Artisan's actual AI dock; PyQt6 is its only dependency."""


from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

from PyQt6.QtCore import QLocale, QPointF, QRectF, Qt
from PyQt6.QtGui import QAction, QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog, QLabel, QMainWindow, QToolBar,
    QVBoxLayout, QWidget,
)

from artisanlib.bullet_ai import AIError, capture_roast_snapshot
from artisanlib.bullet_ai_history import HistoryProfile, read_history, sample_profile
from artisanlib.bullet_ai_panel import BulletAIDock

from artisanlib.bullet_ai_i18n import set_language, tr

CURVE_ATTRIBUTES = {
    'ET': 'ETcurve', 'BT': 'BTcurve', 'DeltaET': 'DeltaETflag', 'DeltaBT': 'DeltaBTflag',
    'BackgroundET': 'backgroundETcurve', 'BackgroundBT': 'backgroundBTcurve',
}


class HistoryChart(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.snapshot: dict[str, Any] = {}
        self.curve_visibility: dict[str, bool] = {}
        self.setMinimumSize(520, 440)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#ffffff'))
        points = self.snapshot.get('profile_curve', {}).get('points', [])
        points = [point for point in points if point['time_s'] is not None]
        if not points:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr('Open a log with a CHARGE event'))
            return
        markers = self.snapshot['profile_curve']['milestones_s']
        end = markers.get('drop', points[-1]['time_s'])
        reference = self.snapshot.get('reference_curve') or {}
        target_points = [point for point in reference.get('points', []) if point['time_s'] is not None and point['time_s'] >= 0]
        if target_points:
            end = max(end, reference.get('milestones_s', {}).get('drop', target_points[-1]['time_s']))
        end = max(1., end)
        points = [point for point in points if 0 <= point['time_s'] <= end]
        temperatures = [point[f'channel_{channel}_c'] for point in points + target_points for channel in (1, 2)
                        if point.get(f'channel_{channel}_c') is not None]
        low_c = min(40., min(temperatures) - 10) if temperatures else 40.
        high_c = max(260., max(temperatures) + 10) if temperatures else 260.
        width, height = self.width() - 90, self.height()
        panels = [(QRectF(60, 35, width, height * .49), 'temperature', low_c, high_c),
                  (QRectF(60, height * .64, width, height * .27), 'ror', -10., 30.)]
        for rect, kind, low, high in panels:
            painter.setPen(QColor('#475569'))
            painter.drawText(QPointF(rect.left(), rect.top() - 12),
                             (tr('Temperature °C (solid: history / dashed: target)') if target_points else tr('Temperature °C')) if kind == 'temperature' else 'RoR ℃/min')
            for tick in range(5):
                value = low + (high - low) * tick / 4
                y = rect.bottom() - rect.height() * tick / 4
                painter.setPen(QColor('#e2e8f0'))
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                painter.setPen(QColor('#475569'))
                painter.drawText(QRectF(0, y - 9, 50, 18), Qt.AlignmentFlag.AlignRight, f'{value:g}')
            for tick in range(6):
                time = end * tick / 5
                x = rect.left() + rect.width() * tick / 5
                painter.setPen(QColor('#e2e8f0'))
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                painter.setPen(QColor('#475569'))
                painter.drawText(QRectF(x - 22, rect.bottom() + 5, 44, 18), Qt.AlignmentFlag.AlignCenter, f'{int(time)//60}:{int(time)%60:02}')
            painter.save()
            painter.setClipRect(rect)
            datasets = [(points, False), (target_points, True)] if kind == 'temperature' else [(points, False)]
            for dataset, background in datasets:
                for channel, color in ((1, '#2563eb'), (2, '#f97316')):
                    curve = ('BackgroundET' if channel == 1 else 'BackgroundBT') if background else (
                        ('ET' if channel == 1 else 'BT') if kind == 'temperature' else ('DeltaET' if channel == 1 else 'DeltaBT'))
                    if not self.curve_visibility.get(curve, True):
                        continue
                    path = QPainterPath()
                    active = False
                    key = f'channel_{channel}_c' if kind == 'temperature' else f'channel_{channel}_ror_c_per_min'
                    for point in dataset:
                        value = point.get(key)
                        if value is None:
                            active = False
                            continue
                        position = QPointF(rect.left() + point['time_s'] / end * rect.width(),
                                           rect.bottom() - (value - low) / (high - low) * rect.height())
                        if active:
                            path.lineTo(position)
                        else:
                            path.moveTo(position)
                        active = True
                    painter.setPen(QPen(QColor(color), 2, Qt.PenStyle.DashLine if background else Qt.PenStyle.SolidLine))
                    painter.drawPath(path)
            painter.restore()
            for marker, label in (('dry', 'DRY'), ('fc_start', 'FC'), ('drop', 'DROP')):
                if marker in markers and 0 <= markers[marker] <= end:
                    x = rect.left() + markers[marker] / end * rect.width()
                    painter.setPen(QPen(QColor('#64748b'), 1, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                    if kind == 'temperature':
                        painter.drawText(QPointF(min(x + 3, rect.right() - 35), rect.top() + 15), label)
            if kind == 'temperature':
                for marker, label in (('dry', tr('Target DRY')), ('fc_start', tr('Target FC')), ('drop', tr('Target DROP'))):
                    target_time = reference.get('milestones_s', {}).get(marker)
                    if target_time is not None and 0 <= target_time <= end:
                        x = rect.left() + target_time / end * rect.width()
                        painter.setPen(QPen(QColor('#0f766e'), 1, Qt.PenStyle.DotLine))
                        painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                        painter.drawText(QPointF(min(x + 3, rect.right() - 70), rect.top() + 32), label)
        painter.setPen(QColor('#2563eb'))
        painter.drawText(QPointF(60, height - 7), self.snapshot['sensor_mapping']['channel_1'])
        painter.setPen(QColor('#f97316'))
        painter.drawText(QPointF(300, height - 7), self.snapshot['sensor_mapping']['channel_2'])


class HistoryDemoWindow(QMainWindow):
    def __init__(self, parent: QWidget | None = None, path: str | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(tr('Artisan Roast AI — Roast history demo'))
        self.resize(1260, 900)
        self.profile: HistoryProfile = sample_profile()
        self._reset_qmc()
        self.title_label = QLabel()
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.target_label = QLabel()
        self.target_label.setTextFormat(Qt.TextFormat.PlainText)
        self.target_label.setWordWrap(True)
        self.chart = HistoryChart()
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.addWidget(self.title_label)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.target_label)
        layout.addWidget(self.chart, 1)
        self.setCentralWidget(center)
        self.ai = BulletAIDock(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.ai)
        toolbar = QToolBar(tr('Roast history'))
        self.addToolBar(toolbar)
        for label, callback in [(tr('Open log'), self.fileLoad), (tr('RoasTime history'), self.choose_roastime), (tr('Reset to sample data'), self.load_sample)]:
            action = QAction(label, self)
            action.triggered.connect(callback)
            toolbar.addAction(action)
        self._show_profile()
        if path:
            self.load_path(path)

    def _reset_qmc(self) -> None:
        self.qmc = self.profile.as_qmc()
        for attribute in CURVE_ATTRIBUTES.values():
            setattr(self.qmc, attribute, True)
        self.qmc.showCurve = self._show_curve
        self.qmc.backgroundPlaybackEvents = False

    def _update_chart(self) -> dict[str, Any]:
        snapshot = capture_roast_snapshot(self.qmc)
        self.chart.snapshot = snapshot
        self.chart.curve_visibility = {name: bool(getattr(self.qmc, attribute)) for name, attribute in CURVE_ATTRIBUTES.items()}
        self.chart.update()
        return snapshot

    def _show_curve(self, name: str, visible: bool) -> None:
        if name not in CURVE_ATTRIBUTES:
            raise AIError(tr('Unsupported curve.'))
        setattr(self.qmc, CURVE_ATTRIBUTES[name], visible)
        self._update_chart()

    def apply_ai_target(self, profile: dict[str, Any]) -> None:
        """Display a generated target in memory; keep the source history untouched."""
        if profile['mode'] != 'C' or self.qmc.flagon or self.qmc.flagstart:
            raise AIError(tr('Use a target generated in Celsius with a stopped history view.'))
        def temperatures(values: list[float]) -> list[float]:
            return [value if value == -1 or self.qmc.mode == 'C' else value * 1.8 + 32 for value in values]
        self.qmc.timeB = list(profile['timex'])
        self.qmc.temp1B = temperatures(profile['temp1'])
        self.qmc.temp2B = temperatures(profile['temp2'])
        self.qmc.timeindexB = list(profile['timeindex'])
        self.qmc.titleB = str(profile['title'])
        self.qmc.background = True
        for attribute in ('backgroundETcurve', 'backgroundBTcurve'):
            setattr(self.qmc, attribute, True)
        self._update_chart()
        self.target_label.setText(tr('Target (design only, not measured): ') + self.qmc.titleB)
        self.target_label.show()
        self.statusBar().showMessage(tr('The target is shown as a dashed overlay. The original roast log is unchanged.'))

    def set_ai_background_visibility(self, visible: bool) -> None:
        self.qmc.background = visible
        if visible:
            self.qmc.backgroundETcurve = self.qmc.backgroundBTcurve = True
        self.target_label.setVisible(visible)
        self._update_chart()

    def clear_ai_background(self) -> None:
        self.qmc.background = False
        self.qmc.backgroundpath, self.qmc.backgroundprofile = '', None
        self.qmc.titleB = ''
        self.qmc.timeB, self.qmc.temp1B, self.qmc.temp2B = [], [], []
        self.qmc.timeindexB = [-1, 0, 0, 0, 0, 0, 0, 0]
        self.target_label.clear()
        self._update_chart()
        self.statusBar().showMessage(tr('Removed the background from Artisan. The source file is preserved.'))

    def _show_profile(self) -> None:
        self._reset_qmc()
        self.target_label.clear()
        snapshot = self._update_chart()
        kind = {'synthetic': tr('Synthetic demo data'), 'roastime': tr('RoasTime record (read-only)'), 'artisan': tr('Artisan record (read-only)')}[self.profile.source_kind]
        self.title_label.setText(f'{kind}\n{snapshot["title"]}')
        summary = snapshot['summary']
        def display(value: float | None, suffix: str) -> str:
            return '--' if value is None else f'{value:g}{suffix}'
        self.summary_label.setText(' / '.join([
            tr('Roast time ') + display(summary['roast_duration_s'], tr('s')),
            tr('First crack ') + display(summary['first_crack_s'], tr('s')),
            'DTR ' + display(summary['dtr_pct'], '%'),
            tr('Weight loss ') + display(summary['weight_loss_pct'], '%'),
        ]))
        self.ai.clear_conversation()
        self.ai.refresh_state()
        self.statusBar().showMessage(tr('Files and RoasTime records are not modified. Sending a question shares the data with your AI provider.'))

    def load_path(self, path: str) -> None:
        if self.ai._reply is not None:
            self.statusBar().showMessage(tr('Waiting for the AI response. Wait or cancel before changing the log.'))
            return
        try:
            profile = read_history(path)
            capture_roast_snapshot(profile.as_qmc())
            self.profile = profile
            self._show_profile()
        except (AIError, OSError, ValueError, TypeError, AttributeError) as exc:
            self.statusBar().showMessage(tr('Could not open the log: {v0}', v0=exc))

    def fileLoad(self, _checked: bool = False) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr('Open a roast log'), '',
            tr('Roast logs (*.alog *.json);;All files (*)'))
        if path:
            self.load_path(path)

    def load_sample(self, _checked: bool = False) -> None:
        if self.ai._reply is None:
            self.profile = sample_profile()
            self._show_profile()

    def choose_roastime(self, _checked: bool = False) -> None:
        root = Path.home() / 'Library/Application Support/roast-time/roasts'
        if not root.is_dir():
            self.statusBar().showMessage(tr('No RoasTime history folder was found on this Mac. Use Open log to select a file.'))
            return
        choices: list[str] = []
        paths: list[Path] = []
        try:
            files = sorted((p for p in root.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            self.statusBar().showMessage(tr('Could not read the RoasTime history folder.'))
            return
        for path in files[:100]:
            try:
                if path.stat().st_size > 8 * 1024 * 1024:
                    continue
                data = json.loads(path.read_text())
                if not isinstance(data, dict) or 'beanTemperature' not in data:
                    continue
                epoch = float(data.get('dateTime', 0))
                date = datetime.fromtimestamp(epoch / 1000 if epoch > 100_000_000_000 else epoch).astimezone().strftime('%Y-%m-%d %H:%M')
                choices.append(f'{len(paths)+1}. {date} — {str(data.get("roastName", tr('Untitled')))[:150]}')
                paths.append(path)
            except (ValueError, OSError, TypeError, OverflowError):
                continue
        if not choices:
            self.statusBar().showMessage(tr('No readable roast records were found.'))
            return
        selected, ok = QInputDialog.getItem(self, tr('RoasTime roast history'), tr('Choose from the 100 most recently updated records'), choices, 0, False)
        if ok:
            self.load_path(str(paths[choices.index(selected)]))

    def closeEvent(self, event: Any) -> None:
        self.ai.shutdown()
        event.accept()


def main() -> int:
    set_language(QLocale.system().name())
    app = QApplication(sys.argv)
    app.setApplicationName('Artisan Roast AI history demo')
    window = HistoryDemoWindow(path=sys.argv[1] if len(sys.argv) > 1 else None)
    window.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
