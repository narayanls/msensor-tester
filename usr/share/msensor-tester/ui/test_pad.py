"""Área de teste que cobre a aba Sensor durante Medir CPI / Coletar / Log.

Sem a trava do cursor, os cliques e arrastes do teste chegariam à área de
trabalho. Esta camada resolve isso sem precisar de exclusividade no mouse:

- ela fica por cima dos botões da aba, então um clique durante o teste não
  aciona nada no app;
- quando o botão é pressionado dentro da janela, o sistema (Wayland ou X11)
  entrega o arraste inteiro ao app até o botão ser solto, mesmo que o cursor
  saia da janela — nada é arrastado ou selecionado na área de trabalho.

Visual: grade de HUD, cantoneiras neon, linha de varredura animada e o rastro
do movimento sendo desenhado ao vivo enquanto o botão está pressionado.
"""

import math

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .live_graph import draw_path  # noqa: E402
from .theme import theme  # noqa: E402

MAX_TRACE = 6000


class _PadBackground(Gtk.DrawingArea):
    def __init__(self, pad):
        super().__init__(hexpand=True, vexpand=True)
        self.pad = pad
        self.set_draw_func(self._draw)
        self._phase = 0.0
        self._tick_id = None
        self._last_frame = None
        theme.connect("changed", lambda *_: self.queue_draw())

    def start(self):
        if self._tick_id is None:
            self._last_frame = None
            self._tick_id = self.add_tick_callback(self._on_tick)

    def stop(self):
        if self._tick_id is not None:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = None

    def _on_tick(self, _widget, clock):
        now = clock.get_frame_time()
        if self._last_frame is not None:
            self._phase = (self._phase + (now - self._last_frame) / 2_600_000) % 1.0
        self._last_frame = now
        self.queue_draw()
        return True

    def _draw(self, _area, cr, width, height):
        # Margem igual à do CSS (.test-pad { margin: 12px }) já foi aplicada pelo pai.
        rec = self.pad.recording
        p = theme.rgb("bad" if rec else "primary")
        text = theme.rgb("text")

        # Grade.
        step = 32
        cr.set_line_width(1)
        cr.set_source_rgba(*text, 0.035)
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

        # Mira central.
        cx, cy = width / 2, height / 2
        cr.set_source_rgba(*p, 0.10)
        cr.arc(cx, cy, min(width, height) * 0.28, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy, min(width, height) * 0.16, 0, 2 * math.pi)
        cr.stroke()

        # Cantoneiras.
        m, ln = 18, 34
        cr.set_source_rgba(*p, 0.9)
        cr.set_line_width(3)
        for (x0, y0, dx, dy) in ((m, m, 1, 1), (width - m, m, -1, 1),
                                 (m, height - m, 1, -1), (width - m, height - m, -1, -1)):
            cr.move_to(x0, y0 + dy * ln)
            cr.line_to(x0, y0)
            cr.line_to(x0 + dx * ln, y0)
        cr.stroke()

        # Linha de varredura.
        sy = self._phase * height
        for w, a in ((14, 0.03), (6, 0.06), (1.5, 0.22)):
            cr.set_source_rgba(*p, a)
            cr.set_line_width(w)
            cr.move_to(0, sy)
            cr.line_to(width, sy)
            cr.stroke()

        # Rastro do movimento.
        xs, ys = self.pad.trace_x, self.pad.trace_y
        if len(xs) >= 2:
            draw_path(cr, xs, ys, width, height, margin=60, alpha=0.75)


class TestPad(Gtk.Overlay):
    def __init__(self):
        super().__init__()
        self.add_css_class("test-pad")
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_visible(False)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self._on_button = None
        self.recording = False
        self.trace_x = []
        self.trace_y = []

        self.background = _PadBackground(self)
        self.set_child(self.background)

        inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        inner.set_margin_start(32)
        inner.set_margin_end(32)
        inner.set_can_target(True)

        self.icon = Gtk.Image(icon_name="input-mouse-symbolic", pixel_size=56)
        self.icon.add_css_class("pad-icon")
        self.title = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.title.add_css_class("pad-title")
        self.text = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=52)
        self.text.add_css_class("status-text")
        self.live = Gtk.Label(justify=Gtk.Justification.CENTER)
        self.live.add_css_class("pad-live")
        self.hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.hint.add_css_class("instructions-text")
        self.button = Gtk.Button(halign=Gtk.Align.CENTER)
        self.button.add_css_class("g-danger")
        self.button.connect("clicked", self._clicked)

        for widget in (self.icon, self.title, self.text, self.live, self.hint, self.button):
            inner.append(widget)
        self.add_overlay(inner)

    def _clicked(self, *_args):
        if self._on_button:
            self._on_button()

    # ---------------------------------------------------------------- rastro
    def trace_reset(self):
        self.trace_x = []
        self.trace_y = []

    def trace_add(self, x, y):
        self.trace_x.append(x)
        self.trace_y.append(y)
        if len(self.trace_x) > MAX_TRACE:
            # Mantém o desenho leve: descarta um ponto a cada dois.
            self.trace_x = self.trace_x[::2]
            self.trace_y = self.trace_y[::2]

    # ------------------------------------------------------------------- API
    def show_test(self, title, text, hint="", button_label=None, on_button=None):
        self.set_title(title, recording=False)
        self.text.set_label(text)
        self.text.set_visible(True)
        self.icon.set_visible(True)
        self.hint.set_label(hint)
        self.hint.set_visible(bool(hint))
        self.live.set_label("")
        self.live.set_visible(False)
        self.trace_reset()
        self._on_button = on_button
        self.button.set_visible(bool(button_label))
        if button_label:
            self.button.set_label(button_label)
        self.set_visible(True)
        self.background.start()

    def set_title(self, title, recording=False):
        self.title.set_label(title.upper())
        self.recording = recording
        if recording:
            self.title.add_css_class("recording")
            self.add_css_class("rec")
            # Com o rastro na tela, as instruções só atrapalhariam.
            self.text.set_visible(False)
            self.icon.set_visible(False)
        else:
            self.title.remove_css_class("recording")
            self.remove_css_class("rec")
        self.background.queue_draw()

    def set_live(self, text):
        self.live.set_label(text)
        self.live.set_visible(bool(text))
        self.background.queue_draw()

    def close(self):
        self.background.stop()
        self.set_visible(False)
        self.recording = False
        self.remove_css_class("rec")
        self._on_button = None
