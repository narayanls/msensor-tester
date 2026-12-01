"""Aba "Polling rate": medidor circular ao vivo + gráficos + resumo estatístico."""

import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from core.debuglog import log  # noqa: E402
from core.i18n import _  # noqa: E402
from core.stats import LivePolling, histogram, nearest_rate  # noqa: E402

from .format import fmt_hz, fmt_int, fmt_num, fmt_percent, fmt_us  # noqa: E402
from .live_graph import HistogramView, HzGauge, RateGraph  # noqa: E402

IDLE, ARMED, RUNNING = range(3)
TICK_MS = 16
HIST_EVERY = 8           # atualiza o histograma a cada N ticks
ARM_TIMEOUT_S = 30
NO_EVENTS_S = 4
DURATIONS = (5, 10, 20, 30, 60)


class PollingPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.settings = win.settings
        self.live = LivePolling()
        self.state = IDLE
        self.capture = None
        self._timer = None
        self._ticks = 0
        self._armed_at = 0.0
        self._clock = time.monotonic_ns
        self._dropped = 0

        scrolled = Gtk.ScrolledWindow(vexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp(maximum_size=1040, tightening_threshold=720)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        for side in ("top", "bottom"):
            getattr(content, f"set_margin_{side}")(22)
        for side in ("start", "end"):
            getattr(content, f"set_margin_{side}")(22)
        clamp.set_child(content)
        scrolled.set_child(clamp)
        self.append(scrolled)

        # ---------------------------------------------- medidor + painel
        hero = Gtk.Box(spacing=16)

        gauge_card = Gtk.Box(valign=Gtk.Align.START)
        gauge_card.add_css_class("g-card")
        gauge_card.add_css_class("glow")
        self.gauge = HzGauge(320)
        gauge_overlay = Gtk.Overlay(child=self.gauge)
        readout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                          halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        readout.set_margin_top(18)
        readout.set_can_target(False)
        self.caption = Gtk.Label(label=_("CURRENT"))
        self.caption.add_css_class("hz-caption")
        self.hz_label = Gtk.Label(label="—")
        self.hz_label.add_css_class("hz-value")
        unit = Gtk.Label(label="HZ")
        unit.add_css_class("hz-unit")
        self.badge = Gtk.Label(halign=Gtk.Align.CENTER, margin_top=8)
        self.badge.add_css_class("badge")
        self.badge.set_visible(False)
        readout.append(self.caption)
        readout.append(self.hz_label)
        readout.append(unit)
        readout.append(self.badge)
        gauge_overlay.add_overlay(readout)
        gauge_card.append(gauge_overlay)
        hero.append(gauge_card)

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True,
                        valign=Gtk.Align.CENTER)
        grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        self.tile_avg = self._tile(grid, _("Average"), 0, 0)
        self.tile_peak = self._tile(grid, _("Peak"), 1, 0)
        self.tile_reports = self._tile(grid, _("Reports"), 0, 1)
        self.tile_time, time_box = self._tile(grid, _("Time left"), 1, 1, with_box=True)
        self.progress = Gtk.ProgressBar(fraction=0.0, margin_top=6)
        self.progress.add_css_class("neon")
        time_box.append(self.progress)
        panel.append(grid)

        # ----------------------------------------------------------- controles
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        controls.add_css_class("g-card")
        controls.add_css_class("g-card-pad")
        dur_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        dur_label = Gtk.Label(label=_("Duration").upper(), xalign=0)
        dur_label.add_css_class("section-title")
        dur_box.append(dur_label)
        self.duration_box = Gtk.Box(spacing=2, halign=Gtk.Align.START)
        self.duration_box.add_css_class("segmented")
        saved = self.settings.get("polling_duration")
        self._dur_index = DURATIONS.index(saved) if saved in DURATIONS else 1
        self.duration_buttons = []
        group = None
        for i, seconds in enumerate(DURATIONS):
            button = Gtk.ToggleButton(label=f"{seconds}s")
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.set_active(i == self._dur_index)
            button.connect("toggled", self._on_duration_toggled, i)
            self.duration_box.append(button)
            self.duration_buttons.append(button)
        dur_box.append(self.duration_box)
        controls.append(dur_box)

        self.start_btn = Gtk.Button()
        self.start_btn.connect("clicked", lambda *_: self.toggle())
        controls.append(self.start_btn)
        panel.append(controls)

        self.instructions = Gtk.Label(wrap=True, xalign=0)
        self.instructions.add_css_class("instructions-text")
        panel.append(self.instructions)
        hero.append(panel)
        content.append(hero)

        # ------------------------------------------------------------ gráficos
        self.graph = RateGraph(220)
        content.append(self._card(_("Polling rate over time"), self.graph))
        self.hist = HistogramView(170)
        content.append(self._card(_("Interval between reports"), self.hist))

        # ------------------------------------------------------------- resumo
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        head = Gtk.Label(label=_("Detailed result").upper(), xalign=0)
        head.add_css_class("section-title")
        note = Gtk.Label(label=_("Pauses in movement are excluded from the calculations."),
                         xalign=0, wrap=True)
        note.add_css_class("stat-sub")
        self.results.append(head)
        self.results.append(note)
        flow = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True, margin_top=6)
        self.rows = {}
        for key, title, subtitle in (
            ("nominal", _("Detected rate"), _("Nearest standard rate")),
            ("average", _("Average rate"), _("Reports per second while moving")),
            ("range", _("Peak / lowest"), _("Best and worst 100 ms windows")),
            ("mean", _("Mean / median interval"), None),
            ("minmax", _("Shortest / longest interval"), None),
            ("std", _("Jitter (standard deviation)"), _("Lower is more stable")),
            ("pct", _("Percentiles 1% / 99%"), None),
            ("within", _("Intervals within ±25%"), _("Share of intervals close to the nominal value")),
            ("count", _("Reports / active time"), None),
            ("pauses", _("Pauses"), _("Times the movement stopped during the test")),
            ("dropped", _("Kernel buffer overflows"), _("Should be zero")),
        ):
            self.rows[key] = self._result_tile(flow, title, subtitle)
        self.results.append(flow)
        self.results.set_visible(False)
        content.append(self.results)

        self._set_idle()

    # ================================================================ widgets
    @staticmethod
    def _tile(grid, title, col, row, with_box=False):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("g-card")
        box.add_css_class("stat-tile")
        label = Gtk.Label(label=title.upper(), xalign=0)
        label.add_css_class("stat-label")
        value = Gtk.Label(label="—", xalign=0)
        value.add_css_class("stat-value")
        value.add_css_class("big")
        box.append(label)
        box.append(value)
        grid.attach(box, col, row, 1, 1)
        return (value, box) if with_box else value

    @staticmethod
    def _result_tile(parent, title, subtitle=None, big=False):
        tile = Gtk.Box(spacing=12)
        tile.add_css_class("g-card")
        tile.add_css_class("stat-tile")
        bar = Gtk.Box()
        bar.add_css_class("stat-accent")
        tile.append(bar)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        label = Gtk.Label(label=title.upper(), xalign=0, wrap=True)
        label.add_css_class("stat-label")
        value = Gtk.Label(label="—", xalign=0, wrap=True, selectable=True)
        value.add_css_class("stat-value")
        if big:
            value.add_css_class("big")
        inner.append(label)
        inner.append(value)
        if subtitle:
            sub = Gtk.Label(label=subtitle, xalign=0, wrap=True)
            sub.add_css_class("stat-sub")
            inner.append(sub)
        tile.append(inner)
        index = getattr(parent, "_tiles", 0)
        parent.attach(tile, index % 3, index // 3, 1, 1)
        parent._tiles = index + 1
        return value

    @staticmethod
    def _card(title, child):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("g-card")
        box.add_css_class("graph-card")
        label = Gtk.Label(label=title.upper(), xalign=0)
        label.add_css_class("section-title")
        box.append(label)
        box.append(child)
        return box

    def _on_duration_toggled(self, button, index):
        if button.get_active():
            self._dur_index = index
            self.settings.set("polling_duration", DURATIONS[index])

    def _duration(self):
        return DURATIONS[self._dur_index]

    def _set_button(self, running):
        if running:
            self.start_btn.set_child(
                Adw.ButtonContent(label=_("Cancel (Esc)").upper(),
                                  icon_name="media-playback-stop-symbolic")
            )
            self.start_btn.remove_css_class("g-primary")
            self.start_btn.add_css_class("g-danger")
        else:
            self.start_btn.set_child(
                Adw.ButtonContent(label=_("Start test (F1)").upper(),
                                  icon_name="media-playback-start-symbolic")
            )
            self.start_btn.remove_css_class("g-danger")
            self.start_btn.add_css_class("g-primary")
        self.duration_box.set_sensitive(not running)

    def _set_idle(self):
        self._set_button(False)
        self.instructions.set_label(
            _(
                "Click “Start test” and move the mouse quickly in all directions "
                "(circles work well). The timer starts with the first movement."
            )
        )

    # ============================================================== keyboard
    def on_escape(self):
        self.cancel_test()

    def on_f1(self):
        if self.state == IDLE:
            self.start_test()

    def on_f2(self):
        pass

    def on_f3(self):
        pass

    # ================================================================= teste
    def toggle(self):
        if self.state == IDLE:
            self.start_test()
        else:
            self.cancel_test()

    def start_test(self):
        if self.state != IDLE:
            return
        cap = self.win.open_capture()
        if cap is None:
            return
        self.capture = cap
        # Os tempos do kernel e o "agora" precisam estar no mesmo relógio.
        self._clock = time.monotonic_ns if cap.monotonic else time.time_ns
        self.live.reset()
        self.state = ARMED
        self._ticks = 0
        self._armed_at = time.monotonic()
        self._dropped = 0
        self._warned = False
        log.debug("polling: teste armado (%d s), aguardando movimento", self._duration())
        self.graph.set_data([], self._duration(), None)
        self.hist.clear()
        self.results.set_visible(False)
        self.badge.set_visible(False)
        self.caption.set_label(_("CURRENT"))
        self.hz_label.set_label("—")
        self.gauge.reset()
        self.progress.set_fraction(0.0)
        for tile in (self.tile_avg, self.tile_peak, self.tile_reports):
            tile.set_label("—")
        self.tile_time.set_label(f"{self._duration()} s")
        self._set_button(True)
        hint = _("Move the mouse to start…")
        if cap.grabbed:
            hint += " " + _("The cursor is locked; press Esc to cancel.")
        else:
            hint += " " + _("The cursor moves normally; this does not affect the measurement.")
        self.instructions.set_label(hint)
        self._timer = GLib.timeout_add(TICK_MS, self._tick)

    def cancel_test(self):
        if self.state == IDLE:
            return
        self._stop_capture()
        self.state = IDLE
        self.hz_label.set_label("—")
        self.caption.set_label(_("CURRENT"))
        self.tile_time.set_label("—")
        self.gauge.reset()
        self.progress.set_fraction(0.0)
        self._set_idle()
        self.instructions.set_label(_("Test cancelled."))

    def _stop_capture(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        if self.capture is not None:
            self._dropped = self.capture.dropped
            self.win.close_capture()
            self.capture = None

    def _now_us(self):
        return self._clock() // 1000

    def _tick(self):
        cap = self.capture
        if cap is None:
            self._timer = None
            return False

        reports = cap.drain()
        if reports:
            self.live.feed(reports)

        if cap.error:
            self._timer = None
            self._stop_capture()
            self.state = IDLE
            self._set_idle()
            self.instructions.set_label(_("The mouse was disconnected."))
            self.win.refresh_devices()
            return False

        duration = self._duration()
        now = self._now_us()

        if self.state == ARMED:
            if not self._warned and cap.raw_events == 0 and time.monotonic() - self._armed_at > NO_EVENTS_S:
                self._warned = True
                self.win.warn_no_events()
                self.instructions.set_label(
                    _("No event has arrived from this device yet. Use Menu → Diagnostics.")
                )
            if self.live.started:
                log.debug("polling: primeiro movimento → RUNNING")
                self.state = RUNNING
                self.instructions.set_label(
                    _("Keep moving the mouse!")
                    + (" " + _("Esc cancels.") if cap.grabbed else "")
                )
            elif time.monotonic() - self._armed_at > ARM_TIMEOUT_S:
                self._timer = None
                self.cancel_test()
                self.instructions.set_label(_("No movement detected. Test cancelled."))
                return False
            else:
                return True

        hz = self.live.sample(now)
        elapsed = self.live.elapsed_s(now)
        self.hz_label.set_label(fmt_int(round(hz)) if hz else "—")
        self.tile_reports.set_label(fmt_int(len(self.live.t)))
        self.tile_time.set_label(f"{fmt_num(max(duration - elapsed, 0), 1)} s")
        self.progress.set_fraction(min(elapsed / duration, 1.0))
        if self.live.peak:
            self.tile_peak.set_label(fmt_hz(self.live.peak, 0))
        valid = [v for _t, v in self.live.history if v]
        if valid:
            self.tile_avg.set_label(fmt_hz(sum(valid) / len(valid), 0))
        nominal = nearest_rate(self.live.peak) if self.live.peak else None
        self.gauge.set_value(hz or 0, nominal)
        self.graph.set_data(self.live.history, duration, nominal)

        self._ticks += 1
        if self._ticks % HIST_EVERY == 0:
            intervals = self.live.recent_intervals()
            if len(intervals):
                counts, edges = histogram(intervals, nominal)
                self.hist.set_data(counts, edges, 1e6 / nominal if nominal else None)

        if elapsed >= duration:
            self._timer = None
            self._finish()
            return False
        return True

    def _finish(self):
        self._stop_capture()
        self.state = IDLE
        summary = self.live.summary()
        log.debug("polling: fim — %d relatórios, média=%s Hz, nominal=%s, pico=%s, pausas=%d",
                  summary.reports, summary.average_hz, summary.nominal_hz, summary.peak_hz,
                  summary.pauses)
        self._set_idle()

        if not summary.valid:
            self.instructions.set_label(_("Not enough data. Move the mouse continuously during the test."))
            self.gauge.reset()
            return

        dev = self.win.current_device()
        if dev is not None and dev.is_virtual:
            self.instructions.set_label(
                _("Test finished.") + " " + _(
                    "Note: this is a virtual device; the rate shown is the rate at which "
                    "the program that creates it forwards the events, not the mouse's."
                )
            )
        else:
            self.instructions.set_label(_("Test finished."))
        self.caption.set_label(_("AVERAGE"))
        self.hz_label.set_label(fmt_int(round(summary.average_hz)))
        self.badge.set_label(_("Detected: {rate} Hz").format(rate=fmt_int(summary.nominal_hz)))
        self.badge.set_visible(True)
        self.tile_avg.set_label(fmt_hz(summary.average_hz, 0))
        self.tile_peak.set_label(fmt_hz(summary.peak_hz, 0))
        self.tile_reports.set_label(fmt_int(summary.reports))
        self.tile_time.set_label("0 s")
        self.progress.set_fraction(1.0)
        self.gauge.set_value(summary.average_hz, summary.nominal_hz)

        nominal_us = 1e6 / summary.nominal_hz
        counts, edges = histogram(summary.intervals_us, summary.nominal_hz)
        self.hist.set_data(counts, edges, nominal_us)
        self.graph.set_data(self.live.history, self._duration(), summary.nominal_hz)

        r = self.rows
        r["nominal"].set_label(f"{fmt_int(summary.nominal_hz)} Hz · {fmt_us(nominal_us)}")
        r["average"].set_label(fmt_hz(summary.average_hz))
        r["range"].set_label(f"{fmt_hz(summary.peak_hz, 0)} / {fmt_hz(summary.low_hz, 0)}")
        r["mean"].set_label(f"{fmt_us(summary.interval_mean_us)} / {fmt_us(summary.interval_median_us)}")
        r["minmax"].set_label(f"{fmt_us(summary.interval_min_us)} / {fmt_us(summary.interval_max_us)}")
        r["std"].set_label(fmt_us(summary.interval_std_us))
        r["pct"].set_label(f"{fmt_us(summary.interval_p1_us)} / {fmt_us(summary.interval_p99_us)}")
        r["within"].set_label(fmt_percent(summary.within_25))
        r["count"].set_label(f"{fmt_int(summary.reports)} · {fmt_num(summary.active_s, 2)} s")
        r["pauses"].set_label(fmt_int(summary.pauses))
        r["dropped"].set_label(fmt_int(self._dropped))
        self.results.set_visible(True)
