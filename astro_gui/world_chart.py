"""The Layout B trend plot, using local counts, active FPS, and lag marks."""

from bisect import bisect_left
from datetime import datetime
import math

from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

from .theme import GREEN, MUTED


SERIES = (
    ("Loose candidates", "#ff8a3d"),
    ("Nuggets", "#ffad78"),
    ("Server FPS", GREEN),
)
# Legend captions once the counts come from the attachment estimate.
ESTIMATED_CAPTIONS = ("Loose (est.)", "Nuggets (est.)")
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter


def _count_scale(value):
    step = max(1, value / 4)
    magnitude = 10 ** math.floor(math.log10(step))
    tick = next(tick for tick in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if tick * magnitude >= step)
    return 4 * math.ceil(tick * magnitude)


def _finite(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def _usable(entries):
    """Drop samples with a non-finite timestamp and turn non-finite values into gaps."""
    return [entry if entry[1] is None or _finite(entry[1]) else (entry[0], None)
            for entry in entries if _finite(entry[0])]


class TrendChart(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(106)
        self.setAccessibleName("Trends for loose candidates, nuggets, and active server FPS")
        self.set_trends(([], [], []), [])

    def set_trends(self, series, marks):
        series = tuple(_usable(entries) for entries in series)
        marks = [ts for ts in marks if _finite(ts)]
        self.series = series
        self.marks = marks
        timestamps = sorted({ts for entries in series for ts, _ in entries} | set(marks))
        self.timestamps = timestamps
        self.values = tuple(dict(entries) for entries in series)
        self.start = math.floor(timestamps[0] / 60) * 60 if timestamps else 0
        self.end = max(self.start + 60, math.ceil(timestamps[-1] / 60) * 60) if timestamps else 60
        self.count_max = _count_scale(max((value for entries in series[:2] for _, value in entries),
                                          default=0))
        fps = max((value for _, value in series[2] if value is not None), default=0)
        self.fps_max = max(60, 20 * math.ceil(fps / 20))
        lag = "lag mark" if len(marks) == 1 else "lag marks"
        self.setAccessibleDescription(f"{len(marks)} {lag}. FPS omits idle or unknown samples.")
        self.update()

    def _plot(self):
        return QRectF(37, 19, self.width() - 74, self.height() - 40)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        plot = self._plot()

        def x_at(ts):
            return plot.left() + plot.width() * (ts - self.start) / (self.end - self.start)

        painter.setPen(QColor(MUTED))
        painter.drawText(QRectF(0, 0, 65, 14), LEFT, "Count")
        painter.drawText(QRectF(self.width() - 60, 0, 60, 14), RIGHT, "FPS")
        for tick in range(5):
            y = plot.bottom() - plot.height() * tick / 4
            painter.setPen(QColor("#30363d"))
            painter.drawLine(QLineF(plot.left(), y, plot.right(), y))
            painter.setPen(QColor(MUTED))
            painter.drawText(QRectF(0, y - 7, 29, 14), RIGHT, f"{self.count_max * tick // 4}")
            painter.drawText(QRectF(plot.right() + 8, y - 7, 29, 14), LEFT, f"{self.fps_max * tick // 4}")
        if self.timestamps:
            span = self.end - self.start
            for index in range(5):
                ts = self.start + span * index / 4
                caption = datetime.fromtimestamp(ts).strftime("%m/%d %H:%M" if span > 43200 else "%H:%M")
                painter.drawText(QRectF(x_at(ts) - 37, plot.bottom() + 5, 74, 15), CENTER, caption)

        painter.setPen(QPen(QColor(MUTED), 1, Qt.PenStyle.DashLine))
        for ts in self.marks:
            x = x_at(ts)
            painter.drawLine(QLineF(x, plot.top(), x, plot.bottom()))

        for entries, (_, color), maximum in zip(self.series, SERIES,
                                               (self.count_max, self.count_max, self.fps_max)):
            points = []
            for ts, value in entries:
                if value is None:
                    self._draw_line(painter, color, points)
                    points.clear()
                else:
                    points.append(QPointF(x_at(ts), plot.bottom() - plot.height() * value / maximum))
            self._draw_line(painter, color, points)

    @staticmethod
    def _draw_line(painter, color, points):
        if not points:
            return
        painter.setPen(QPen(QColor(color), 2))
        painter.drawPolyline(QPolygonF(points))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        for point in points:
            painter.drawEllipse(point, 2.5, 2.5)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            plot = self._plot()
            if self.timestamps and plot.contains(QPointF(event.pos())):
                ts = self.start + (event.pos().x() - plot.left()) * (self.end - self.start) / plot.width()
                index = bisect_left(self.timestamps, ts)
                nearby = self.timestamps[max(0, index - 1):index + 1]
                nearest = min(nearby, key=lambda stamp: abs(stamp - ts))
                caption = [datetime.fromtimestamp(nearest).strftime("%Y-%m-%d %H:%M:%S")]
                if nearest in self.marks:
                    caption.append("Lag mark")
                for (name, _), values in zip(SERIES, self.values):
                    value = values.get(nearest)
                    if value is not None:
                        caption.append(f"{name}  {value:,g}")
                if self.values[2].get(nearest, False) is None:
                    caption.append("Server FPS unavailable or idle")
                QToolTip.showText(event.globalPos(), "\n".join(caption), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)
