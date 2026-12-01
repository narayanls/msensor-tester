"""Gráficos leves desenhados com Cairo para a atualização ao vivo (60 fps).

O matplotlib fica para a janela de análise; aqui precisamos de velocidade.
Visual gamer: linhas neon com brilho, preenchimento em degradê, grade discreta
e um medidor circular (HzGauge) para o polling rate.
"""

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
import cairo  # noqa: E402
from gi.repository import Gtk, Pango, PangoCairo  # noqa: E402

from core.i18n import _  # noqa: E402
from core.stats import STANDARD_RATES  # noqa: E402

from .format import fmt_int, fmt_num  # noqa: E402
from .theme import theme  # noqa: E402

PAD_LEFT = 54
PAD_RIGHT = 24
PAD_TOP = 12
PAD_BOTTOM = 26
LABEL_FONT = "Monospace 8"


def nice_step(span, target_ticks=5):
    if span <= 0:
        return 1
    raw = span / target_ticks
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        if raw <= mult * mag:
            return mult * mag
    return 10 * mag


class _BaseGraph(Gtk.DrawingArea):
    def __init__(self, height):
        super().__init__()
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)
        theme.connect("changed", lambda *_: self.queue_draw())

    # ---------------------------------------------------------------- texto
    @staticmethod
    def _text(cr, text, x, y, align="left", valign="middle", rgb=None, alpha=0.6,
              font=LABEL_FONT, bold=False):
        layout = PangoCairo.create_layout(cr)
        desc = Pango.FontDescription.from_string(font)
        if bold:
            desc.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(desc)
        layout.set_text(text, -1)
        w, h = layout.get_pixel_size()
        if align == "right":
            x -= w
        elif align == "center":
            x -= w / 2
        if valign == "middle":
            y -= h / 2
        elif valign == "bottom":
            y -= h
        cr.set_source_rgba(*(rgb or theme.rgb("text")), alpha)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        cr.new_path()
        return w, h

    def _grid(self, cr, x0, y0, x1, y1, xmax, ymax, xstep, ystep, xfmt, yfmt):
        text = theme.rgb("text")
        w = x1 - x0
        h = y1 - y0
        cr.set_line_width(1)
        cr.set_dash([2, 4])
        cr.set_source_rgba(*text, 0.07)
        v = ystep
        while v <= ymax + 1e-9:
            y = y1 - v / ymax * h
            cr.move_to(x0, round(y) + 0.5)
            cr.line_to(x1, round(y) + 0.5)
            v += ystep
        v = xstep
        while v <= xmax + 1e-9:
            x = x0 + v / xmax * w
            cr.move_to(round(x) + 0.5, y0)
            cr.line_to(round(x) + 0.5, y1)
            v += xstep
        cr.stroke()
        cr.set_dash([])
        v = 0.0
        while v <= ymax + 1e-9:
            y = y1 - v / ymax * h
            self._text(cr, yfmt(v), x0 - 8, y, align="right", alpha=0.45)
            v += ystep
        v = 0.0
        while v <= xmax + 1e-9:
            x = x0 + v / xmax * w
            self._text(cr, xfmt(v), x, y1 + 6, align="center", valign="top", alpha=0.45)
            v += xstep
        p = theme.rgb("primary")
        cr.set_source_rgba(*p, 0.35)
        cr.move_to(x0, round(y1) + 0.5)
        cr.line_to(x1, round(y1) + 0.5)
        cr.stroke()

    def _empty(self, cr, width, height, text):
        self._text(cr, text.upper(), width / 2, height / 2, align="center", alpha=0.35,
                   font="Sans 9", bold=True)

    def _reference_line(self, cr, x0, x1, y, label):
        s = theme.rgb("secondary")
        cr.set_source_rgba(*s, 0.85)
        cr.set_line_width(1.2)
        cr.set_dash([6, 4])
        cr.move_to(x0, round(y) + 0.5)
        cr.line_to(x1, round(y) + 0.5)
        cr.stroke()
        cr.set_dash([])
        self._text(cr, label, x1 - 4, y - 4, align="right", valign="bottom", rgb=s, alpha=0.95,
                   bold=True)


class RateGraph(_BaseGraph):
    """Polling rate (Hz) ao longo do teste."""

    def __init__(self, height=220):
        super().__init__(height)
        self.points = []        # [(t_s, hz | None)]
        self.duration = 10.0
        self.nominal = None

    def set_data(self, points, duration, nominal=None):
        self.points = points
        self.duration = max(duration, 1.0)
        self.nominal = nominal
        self.queue_draw()

    def clear(self):
        self.points = []
        self.nominal = None
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        x0, y0 = PAD_LEFT, PAD_TOP
        x1, y1 = width - PAD_RIGHT, height - PAD_BOTTOM
        if x1 <= x0 or y1 <= y0:
            return
        values = [hz for _t, hz in self.points if hz is not None]
        top = max(values) if values else 0
        if self.nominal:
            top = max(top, self.nominal)
        if top <= 0:
            top = 1000
        ystep = nice_step(top * 1.15)
        ymax = math.ceil(top * 1.12 / ystep) * ystep
        xstep = nice_step(self.duration, 6)
        self._grid(
            cr, x0, y0, x1, y1, self.duration, ymax, xstep, ystep,
            lambda v: f"{fmt_num(v, 0 if xstep >= 1 else 1)}s",
            lambda v: fmt_int(v),
        )

        if self.nominal:
            y = y1 - self.nominal / ymax * (y1 - y0)
            self._reference_line(cr, x0, x1, y, f"{fmt_int(self.nominal)} Hz")

        if not values:
            self._empty(cr, width, height, _("Move the mouse to start"))
            return

        p = theme.rgb("primary")
        s = theme.rgb("secondary")
        sx = (x1 - x0) / self.duration
        sy = (y1 - y0) / ymax

        # Área preenchida + linha, interrompendo nos trechos parados (None).
        segments = []
        current = []
        for t, hz in self.points:
            if hz is None:
                if current:
                    segments.append(current)
                current = []
                continue
            current.append((x0 + min(t, self.duration) * sx, y1 - hz * sy))
        if current:
            segments.append(current)

        fill = cairo.LinearGradient(0, y0, 0, y1)
        fill.add_color_stop_rgba(0, *p, 0.38)
        fill.add_color_stop_rgba(0.6, *s, 0.10)
        fill.add_color_stop_rgba(1, *s, 0.0)
        line = cairo.LinearGradient(x0, 0, x1, 0)
        line.add_color_stop_rgba(0, *s, 1)
        line.add_color_stop_rgba(1, *p, 1)

        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for seg in segments:
            if len(seg) < 2:
                continue
            cr.move_to(seg[0][0], y1)
            for x, y in seg:
                cr.line_to(x, y)
            cr.line_to(seg[-1][0], y1)
            cr.close_path()
            cr.set_source(fill)
            cr.fill()

            def trace():
                cr.move_to(*seg[0])
                for x, y in seg[1:]:
                    cr.line_to(x, y)

            for width_, alpha in ((9, 0.06), (5, 0.12)):
                trace()
                cr.set_source_rgba(*p, alpha)
                cr.set_line_width(width_)
                cr.stroke()
            trace()
            cr.set_source(line)
            cr.set_line_width(2.2)
            cr.stroke()

        # Ponto brilhante no último valor.
        last = segments[-1][-1] if segments and segments[-1] else None
        if last:
            for r, alpha in ((9, 0.12), (5, 0.35)):
                cr.arc(last[0], last[1], r, 0, 2 * math.pi)
                cr.set_source_rgba(*p, alpha)
                cr.fill()
            cr.arc(last[0], last[1], 2.5, 0, 2 * math.pi)
            cr.set_source_rgba(1, 1, 1, 1)
            cr.fill()


class HistogramView(_BaseGraph):
    """Distribuição dos intervalos entre relatórios."""

    def __init__(self, height=170):
        super().__init__(height)
        self.counts = None
        self.edges = None
        self.nominal_us = None

    def set_data(self, counts, edges, nominal_us=None):
        self.counts = counts
        self.edges = edges
        self.nominal_us = nominal_us
        self.queue_draw()

    def clear(self):
        self.counts = None
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        x0, y0 = PAD_LEFT, PAD_TOP
        x1, y1 = width - PAD_RIGHT, height - PAD_BOTTOM
        if x1 <= x0 or y1 <= y0:
            return
        if self.counts is None or len(self.counts) == 0 or self.counts.sum() == 0:
            self._grid(cr, x0, y0, x1, y1, 3000, 100, 500, 25,
                       lambda v: fmt_int(v), lambda v: f"{fmt_int(v)}%")
            self._empty(cr, width, height, _("No data yet"))
            return

        total = float(self.counts.sum())
        pct = self.counts / total * 100.0
        xmax = float(self.edges[-1])
        top = float(pct.max())
        ystep = nice_step(top * 1.1, 4)
        ymax = math.ceil(top * 1.08 / ystep) * ystep
        use_ms = xmax >= 5000
        xstep = nice_step(xmax, 6)

        def xfmt(v):
            if use_ms:
                return f"{fmt_num(v / 1000, 1 if xstep < 1000 else 0)}ms"
            return f"{fmt_int(v)}µs"

        self._grid(cr, x0, y0, x1, y1, xmax, ymax, xstep, ystep, xfmt,
                   lambda v: f"{fmt_num(v, 0 if ystep >= 1 else 1)}%")

        p = theme.rgb("primary")
        s = theme.rgb("secondary")
        sx = (x1 - x0) / xmax
        sy = (y1 - y0) / ymax
        bars = cairo.LinearGradient(0, y0, 0, y1)
        bars.add_color_stop_rgba(0, *p, 0.95)
        bars.add_color_stop_rgba(1, *s, 0.55)
        peak = int(pct.argmax())
        for i, value in enumerate(pct):
            if value <= 0:
                continue
            left = x0 + self.edges[i] * sx
            right = x0 + self.edges[i + 1] * sx
            h = value * sy
            cr.rectangle(left + 0.5, y1 - h, max(right - left - 1.5, 1), h)
        cr.set_source(bars)
        cr.fill()

        # Brilho na barra mais alta.
        left = x0 + self.edges[peak] * sx
        right = x0 + self.edges[peak + 1] * sx
        h = pct[peak] * sy
        cr.rectangle(left - 1, y1 - h - 1, max(right - left, 2) + 1, h + 1)
        cr.set_source_rgba(*p, 0.25)
        cr.set_line_width(4)
        cr.stroke()

        if self.nominal_us:
            x = x0 + self.nominal_us * sx
            cr.set_source_rgba(*s, 0.9)
            cr.set_line_width(1.2)
            cr.set_dash([6, 4])
            cr.move_to(round(x) + 0.5, y0)
            cr.line_to(round(x) + 0.5, y1)
            cr.stroke()
            cr.set_dash([])


class HzGauge(Gtk.DrawingArea):
    """Medidor circular de 270° com animação suave e escala automática.

    O valor numérico em si fica em rótulos GTK sobrepostos (Gtk.Overlay), para
    usar as fontes do CSS; aqui é desenhado só o arco, as marcas e o brilho.
    """

    START = 0.75 * math.pi
    SWEEP = 1.5 * math.pi

    def __init__(self, size=300):
        super().__init__()
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_draw_func(self._draw)
        self._target = 0.0
        self._shown = 0.0
        self._scale_target = 1000.0
        self._scale = 1000.0
        self.nominal = None
        self._tick_id = None
        theme.connect("changed", lambda *_: self.queue_draw())

    @staticmethod
    def _scale_for(value):
        for rate in STANDARD_RATES:
            if value <= rate * 1.04:
                return float(rate)
        return float(STANDARD_RATES[-1])

    def set_value(self, hz, nominal=None):
        hz = float(hz or 0.0)
        self._target = max(hz, 0.0)
        self.nominal = nominal
        base = max(self._target, nominal or 0)
        if base > 0:
            self._scale_target = self._scale_for(base)
        self._animate()

    def reset(self):
        self.nominal = None
        self._target = 0.0
        self._animate()

    def _animate(self):
        if self._tick_id is None:
            self._tick_id = self.add_tick_callback(self._on_tick)

    def _on_tick(self, _widget, _clock):
        self._shown += (self._target - self._shown) * 0.2
        self._scale += (self._scale_target - self._scale) * 0.12
        self.queue_draw()
        done = (abs(self._target - self._shown) < 0.5
                and abs(self._scale_target - self._scale) < 0.5)
        if done:
            self._shown = self._target
            self._scale = self._scale_target
            self._tick_id = None
            return False
        return True

    def _angle(self, value):
        frac = min(max(value / self._scale, 0.0), 1.0) if self._scale > 0 else 0.0
        return self.START + frac * self.SWEEP

    def _draw(self, _area, cr, width, height):
        p = theme.rgb("primary")
        s = theme.rgb("secondary")
        text = theme.rgb("text")
        cx, cy = width / 2, height / 2 + 10
        radius = min(width, height) / 2 - 44
        if radius <= 20:
            return
        end = self.START + self.SWEEP
        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        # Anel externo fino + trilho.
        cr.new_path()
        cr.set_line_width(1)
        cr.set_source_rgba(*p, 0.16)
        cr.arc(cx, cy, radius + 16, self.START, end)
        cr.stroke()
        cr.set_line_width(14)
        cr.set_source_rgba(*text, 0.05)
        cr.arc(cx, cy, radius, self.START, end)
        cr.stroke()

        # Marcas: 40 menores, 4 maiores com rótulo.
        for i in range(41):
            a = self.START + i / 40 * self.SWEEP
            major = i % 10 == 0
            r_out = radius - 12
            r_in = r_out - (9 if major else 4)
            lit = a <= self._angle(self._shown) + 1e-6 and self._shown > 0
            if lit:
                cr.set_source_rgba(*p, 0.9 if major else 0.6)
            else:
                cr.set_source_rgba(*text, 0.35 if major else 0.14)
            cr.set_line_width(2 if major else 1)
            cr.move_to(cx + r_in * math.cos(a), cy + r_in * math.sin(a))
            cr.line_to(cx + r_out * math.cos(a), cy + r_out * math.sin(a))
            cr.stroke()
            if major:
                value = self._scale * i / 40
                rl = radius + 32
                _BaseGraph._text(cr, fmt_int(round(value)), cx + rl * math.cos(a),
                                 cy + rl * math.sin(a), align="center", alpha=0.45)

        # Arco do valor com brilho e degradê.
        if self._shown > 0.5:
            cr.new_path()
            a = self._angle(self._shown)
            grad = cairo.LinearGradient(cx - radius, cy + radius, cx + radius, cy - radius)
            grad.add_color_stop_rgba(0, *s, 1)
            grad.add_color_stop_rgba(1, *p, 1)
            for w, alpha in ((34, 0.05), (24, 0.10)):
                cr.set_line_width(w)
                cr.set_source_rgba(*p, alpha)
                cr.arc(cx, cy, radius, self.START, a)
                cr.stroke()
            cr.set_line_width(14)
            cr.set_source(grad)
            cr.arc(cx, cy, radius, self.START, a)
            cr.stroke()
            # Ponta luminosa.
            hx, hy = cx + radius * math.cos(a), cy + radius * math.sin(a)
            for r, alpha in ((14, 0.15), (9, 0.35)):
                cr.arc(hx, hy, r, 0, 2 * math.pi)
                cr.set_source_rgba(*p, alpha)
                cr.fill()
            cr.arc(hx, hy, 4.5, 0, 2 * math.pi)
            cr.set_source_rgba(1, 1, 1, 1)
            cr.fill()

        # Marcador da taxa nominal.
        if self.nominal:
            cr.new_path()
            a = self._angle(self.nominal)
            r1, r2 = radius + 9, radius + 19
            cr.set_source_rgba(*s, 1)
            cr.set_line_width(3)
            cr.move_to(cx + r1 * math.cos(a), cy + r1 * math.sin(a))
            cr.line_to(cx + r2 * math.cos(a), cy + r2 * math.sin(a))
            cr.stroke()

        # Disco interno sutil.
        cr.new_path()
        inner = cairo.RadialGradient(cx, cy, 0, cx, cy, radius - 22)
        inner.add_color_stop_rgba(0, *p, 0.07)
        inner.add_color_stop_rgba(1, *p, 0.0)
        cr.arc(cx, cy, radius - 22, 0, 2 * math.pi)
        cr.set_source(inner)
        cr.fill()


class TrajectoryView(_BaseGraph):
    """Prévia da trajetória (X × Y acumulados) do último registro."""

    MAX_POINTS = 4000

    def __init__(self, height=200):
        super().__init__(height)
        self.xs = []
        self.ys = []

    def set_counts(self, dx, dy):
        """dx, dy: arrays de contagens por relatório (numpy)."""
        import numpy as np

        if dx is None or len(dx) < 2:
            self.xs, self.ys = [], []
        else:
            x = np.cumsum(np.asarray(dx, dtype=np.float64))
            y = np.cumsum(np.asarray(dy, dtype=np.float64))
            step = max(1, len(x) // self.MAX_POINTS)
            self.xs = x[::step].tolist()
            self.ys = y[::step].tolist()
            if self.xs[-1] != x[-1]:
                self.xs.append(float(x[-1]))
                self.ys.append(float(y[-1]))
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        text = theme.rgb("text")
        # Grade em "radar".
        cr.set_line_width(1)
        cr.set_source_rgba(*text, 0.05)
        step = 24
        x = (width % step) / 2
        while x < width:
            cr.move_to(round(x) + 0.5, 0)
            cr.line_to(round(x) + 0.5, height)
            x += step
        y = (height % step) / 2
        while y < height:
            cr.move_to(0, round(y) + 0.5)
            cr.line_to(width, round(y) + 0.5)
            y += step
        cr.stroke()
        if len(self.xs) < 2:
            self._empty(cr, width, height, _("No data yet"))
            return
        draw_path(cr, self.xs, self.ys, width, height, margin=18)


def draw_path(cr, xs, ys, width, height, margin=18, alpha=1.0):
    """Desenha uma trajetória ajustada à área, com proporção 1:1 e brilho neon."""
    p = theme.rgb("primary")
    s = theme.rgb("secondary")
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    span = max(maxx - minx, maxy - miny, 1.0)
    scale = min((width - 2 * margin) / span, (height - 2 * margin) / span)
    ox = width / 2 - (minx + maxx) / 2 * scale
    oy = height / 2 - (miny + maxy) / 2 * scale

    def pt(i):
        return ox + xs[i] * scale, oy + ys[i] * scale

    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for w, a in ((9, 0.06), (5, 0.14)):
        cr.move_to(*pt(0))
        for i in range(1, len(xs)):
            cr.line_to(*pt(i))
        cr.set_source_rgba(*p, a * alpha)
        cr.set_line_width(w)
        cr.stroke()
    sx0, sy0 = pt(0)
    ex, ey = pt(len(xs) - 1)
    grad = cairo.LinearGradient(sx0, sy0, ex, ey)
    grad.add_color_stop_rgba(0, *s, alpha)
    grad.add_color_stop_rgba(1, *p, alpha)
    cr.move_to(sx0, sy0)
    for i in range(1, len(xs)):
        cr.line_to(*pt(i))
    cr.set_source(grad)
    cr.set_line_width(2)
    cr.stroke()
    # Início (secundária) e fim (primária).
    cr.arc(sx0, sy0, 4, 0, 2 * math.pi)
    cr.set_source_rgba(*s, alpha)
    cr.fill()
    for r, a in ((10, 0.15), (6, 0.4)):
        cr.arc(ex, ey, r, 0, 2 * math.pi)
        cr.set_source_rgba(*p, a * alpha)
        cr.fill()
    cr.arc(ex, ey, 3, 0, 2 * math.pi)
    cr.set_source_rgba(1, 1, 1, alpha)
    cr.fill()
