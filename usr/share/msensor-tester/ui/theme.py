"""Tema gamer integrado ao sistema.

As cores vêm do tema do usuário: cor de destaque do sistema (portal
org.freedesktop.appearance, via libadwaita), esquema claro/escuro, fundos,
cartões e as cores de erro/aviso/sucesso. Por cima delas o app aplica o visual
gamer: brilho nos contornos, degradês e números em destaque.

Como funciona:
- as cores do sistema são lidas de "sondas" (rótulos invisíveis cujo CSS usa as
  cores nomeadas do libadwaita), então também valem os ajustes do usuário em
  ~/.config/gtk-4.0/gtk.css;
- a cor secundária dos degradês é derivada da cor de destaque (matiz deslocado);
- o CSS do app é gerado com esses valores e refeito quando o sistema muda
  (claro/escuro, cor de destaque) ou quando o usuário escolhe outra opção.

Os widgets desenhados com Cairo e a janela do matplotlib leem as cores de
`theme` e se redesenham quando o sinal "changed" é emitido.
"""

import colorsys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk  # noqa: E402

SYSTEM = "system"

# Cores de destaque opcionais (substituem só a cor de destaque do sistema).
PRESETS = {
    "cyan": "#00e5ff",
    "magenta": "#ff2bd6",
    "lime": "#39ff14",
    "orange": "#ff8a00",
    "violet": "#b45cff",
    "red": "#ff2b55",
}

SCHEMES = ("system", "dark", "light")

HUD_FONTS = '"Orbitron", "Rajdhani", "Oxanium", "Chakra Petch", "Exo 2", "Inter", "Cantarell", sans-serif'
MONO_FONTS = '"JetBrains Mono", "Fira Code", "Source Code Pro", "DejaVu Sans Mono", monospace'

# libadwaita >= 1.6 usa variáveis CSS; antes disso, cores nomeadas (@nome).
_ADW_VARS = (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 6)

# nome da sonda → (variável CSS do libadwaita >= 1.6, cor nomeada antiga)
_PROBES = {
    "accent_bg": ("--accent-bg-color", "accent_bg_color"),
    "accent": ("--accent-color", "accent_color"),
    "accent_fg": ("--accent-fg-color", "accent_fg_color"),
    "fg": ("--window-fg-color", "window_fg_color"),
    "bg": ("--window-bg-color", "window_bg_color"),
    "card": ("--card-bg-color", "card_bg_color"),
    "view": ("--view-bg-color", "view_bg_color"),
    "error": ("--error-color", "error_color"),
    "warning": ("--warning-color", "warning_color"),
    "success": ("--success-color", "success_color"),
}


def scheme_choices():
    from core.i18n import _

    return [("system", _("Follow system")), ("dark", _("Dark")), ("light", _("Light"))]


def accent_choices():
    """[(chave, nome traduzido)] na ordem das Preferências; "system" primeiro."""
    from core.i18n import _

    return [
        (SYSTEM, _("System")),
        ("cyan", _("Neon cyan")),
        ("magenta", _("Neon magenta")),
        ("lime", _("Toxic green")),
        ("orange", _("Lava orange")),
        ("violet", _("Ultraviolet")),
        ("red", _("Crimson red")),
    ]


# ------------------------------------------------------------- utilitários de cor
def hex_rgba(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) / 255.0 for i in (0, 2, 4)) + (1.0,)


def over(top, bottom):
    """Compõe uma cor RGBA sobre outra opaca → cor opaca."""
    a = top[3]
    return tuple(top[i] * a + bottom[i] * (1 - a) for i in range(3)) + (1.0,)


def mix(a, b, t):
    """Mistura linear de duas cores RGBA (t = 0 → a, t = 1 → b)."""
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(4))


def shift_hue(c, degrees, min_sat=0.0):
    h, l, s = colorsys.rgb_to_hls(*c[:3])
    r, g, b = colorsys.hls_to_rgb((h + degrees / 360.0) % 1.0, l, max(s, min_sat) if s > 0.05 else s)
    return (r, g, b, c[3])


def luminance(c):
    def ch(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in c[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def to_hex(c):
    return "#{:02x}{:02x}{:02x}".format(*(round(max(0, min(1, v)) * 255) for v in c[:3]))


def to_css(c, alpha=1.0):
    r, g, b = (round(max(0, min(1, v)) * 255) for v in c[:3])
    return f"rgba({r}, {g}, {b}, {round(c[3] * alpha, 3)})"


def _widget_color(widget):
    if hasattr(widget, "get_color"):  # GTK >= 4.10
        c = widget.get_color()
    else:
        c = widget.get_style_context().get_color()
    return (c.red, c.green, c.blue, c.alpha)


def _probe_css():
    rules = []
    for name, (var, named) in _PROBES.items():
        ref = f"var({var})" if _ADW_VARS else f"@{named}"
        rules.append(f".msensor-probe-{name} {{ color: {ref}; }}")
    return "\n".join(rules)


def _load(provider, css):
    try:
        provider.load_from_string(css)  # GTK >= 4.12
    except AttributeError:
        provider.load_from_data(css, -1)


class Theme(GObject.Object):
    """Paleta atual (lida do sistema) + provedores de CSS. Emite "changed"."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__()
        self.accent_key = SYSTEM
        self.scheme = "system"
        self.palette = {}
        self.dark = True
        self._provider = None
        self._probe_provider = None
        self._attached = False
        self._pending = None
        self._fallback()

    # ---------------------------------------------------------------- cores
    def rgba(self, name):
        return self.palette.get(name, (1, 0, 1, 1))

    def rgb(self, name="primary"):
        """Cor como tupla (r, g, b) 0..1 para o Cairo."""
        return self.rgba(name)[:3]

    def hex(self, name):
        return to_hex(self.rgba(name))

    @property
    def primary(self):
        return self.hex("primary")

    @property
    def secondary(self):
        return self.hex("secondary")

    # ----------------------------------------------------------- integração
    def attach(self, accent_key=SYSTEM, scheme="system"):
        """Liga o tema ao display e aos avisos do sistema. Chamar no startup."""
        self.accent_key = accent_key if accent_key in PRESETS else SYSTEM
        self.scheme = scheme if scheme in SCHEMES else "system"
        display = Gdk.Display.get_default()
        if display is None:
            return
        self._probe_provider = Gtk.CssProvider()
        _load(self._probe_provider, _probe_css())
        Gtk.StyleContext.add_provider_for_display(
            display, self._probe_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            display, self._provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        style = Adw.StyleManager.get_default()
        for prop in ("dark", "high-contrast", "accent-color"):
            if style.find_property(prop) is not None:
                style.connect(f"notify::{prop}", lambda *_: self._schedule())
        self._attached = True
        self._apply_scheme()
        self.refresh()

    def set_accent(self, key):
        self.accent_key = key if key in PRESETS else SYSTEM
        self.refresh()

    def set_scheme(self, scheme):
        self.scheme = scheme if scheme in SCHEMES else "system"
        self._apply_scheme()
        self.refresh()

    def _apply_scheme(self):
        mapping = {
            "system": Adw.ColorScheme.DEFAULT,
            "dark": Adw.ColorScheme.FORCE_DARK,
            "light": Adw.ColorScheme.FORCE_LIGHT,
        }
        Adw.StyleManager.get_default().set_color_scheme(mapping[self.scheme])

    def _schedule(self):
        # O libadwaita troca a própria folha de estilo no mesmo ciclo do aviso;
        # lê as cores logo depois, quando os valores novos já estão valendo.
        if self._pending is None:
            self._pending = GLib.idle_add(self._run_pending)

    def _run_pending(self):
        self._pending = None
        self.refresh()
        return False

    # ------------------------------------------------------------- leitura
    def _probe(self):
        values = {}
        for name in _PROBES:
            label = Gtk.Label()
            label.add_css_class(f"msensor-probe-{name}")
            values[name] = _widget_color(label)
        return values

    def _system_accent(self, probed):
        style = Adw.StyleManager.get_default()
        if hasattr(style, "get_accent_color_rgba"):  # libadwaita >= 1.6
            c = style.get_accent_color_rgba()
            return (c.red, c.green, c.blue, 1.0)
        return probed["accent_bg"][:3] + (1.0,)

    def _fallback(self):
        """Paleta usada antes de existir um display (ex.: modo --diagnose)."""
        self._build({
            "accent_bg": hex_rgba("#3584e4"), "accent": hex_rgba("#78aeed"),
            "accent_fg": hex_rgba("#ffffff"), "fg": hex_rgba("#ffffff"),
            "bg": hex_rgba("#242424"), "card": (1, 1, 1, 0.08), "view": hex_rgba("#1e1e1e"),
            "error": hex_rgba("#ff7b63"), "warning": hex_rgba("#f8e45c"),
            "success": hex_rgba("#8ff0a4"),
        }, dark=True, accent=hex_rgba("#3584e4"))

    def _build(self, probed, dark, accent):
        bg = over(probed["bg"], (0, 0, 0, 1)) if probed["bg"][3] < 1 else probed["bg"]
        fg = probed["fg"]
        p = dict(probed)
        p["bg"] = bg
        p["fg"] = fg
        p["text"] = over(fg, bg)
        p["muted"] = over((fg[0], fg[1], fg[2], fg[3] * 0.6), bg)
        p["surface"] = over(probed["card"], bg)
        p["surface_2"] = over(probed["card"], p["surface"])
        p["deep"] = mix(bg, (0, 0, 0, 1), 0.32 if dark else 0.035)
        p["primary"] = accent
        p["secondary"] = shift_hue(accent, 42, min_sat=0.55)
        if self.accent_key == SYSTEM:
            p["primary_text"] = over(probed["accent"], bg)
            p["on_primary"] = over(probed["accent_fg"], accent)
        else:
            # Destaque escolhido: versão legível para texto e cor do texto sobre ele.
            p["primary_text"] = accent if dark else mix(accent, (0, 0, 0, 1), 0.38)
            p["on_primary"] = (0.02, 0.03, 0.05, 1.0) if luminance(accent) > 0.35 else (1, 1, 1, 1)
        p["good"] = over(probed["success"], bg)
        p["warn"] = over(probed["warning"], bg)
        p["bad"] = over(probed["error"], bg)
        self.palette = p
        self.dark = dark

    def refresh(self):
        if not self._attached:
            return
        # Tira o CSS do app antes de ler, para que a sonda mostre o tema puro.
        _load(self._provider, "")
        probed = self._probe()
        dark = Adw.StyleManager.get_default().get_dark()
        if self.accent_key in PRESETS:
            accent = hex_rgba(PRESETS[self.accent_key])
        else:
            accent = self._system_accent(probed)
        self._build(probed, dark, accent)
        _load(self._provider, self._css())
        self.emit("changed")

    # ------------------------------------------------------------------ CSS
    def _overrides(self):
        """Com um destaque escolhido, os widgets do libadwaita seguem a mesma cor."""
        if self.accent_key not in PRESETS:
            return ""
        acc = to_css(self.rgba("primary"))
        txt = to_css(self.rgba("primary_text"))
        on = to_css(self.rgba("on_primary"))
        css = f"""
@define-color accent_bg_color {acc};
@define-color accent_color {txt};
@define-color accent_fg_color {on};
"""
        if (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 16):
            css += f"""
:root {{ --accent-bg-color: {acc}; --accent-color: {txt}; --accent-fg-color: {on}; }}
"""
        return css

    def _css(self):
        def c(name, alpha=1.0):
            return to_css(self.rgba(name), alpha)

        dark = self.dark
        g = 1.0 if dark else 0.75          # intensidade do brilho
        shade = 0.35 if dark else 0.08     # sombra dos cartões
        line = 0.07 if dark else 0.10      # contornos neutros
        P, PT, ON, S = "primary", "primary_text", "on_primary", "secondary"
        T, BG, DEEP, SURF = "text", "bg", "deep", "surface"
        BAD, GOOD, WARN = "bad", "good", "warn"

        return self._overrides() + f"""
/* ================================================================ base */
.gamer-bg {{
  background-image:
    radial-gradient(circle at 100% 0%, {c(P, 0.10 * g)}, transparent 45%),
    radial-gradient(circle at 0% 100%, {c(S, 0.08 * g)}, transparent 50%);
}}
window.gamer headerbar {{ box-shadow: inset 0 -1px {c(P, 0.28)}; }}
.hud-font {{ font-family: {HUD_FONTS}; }}
.mono, .numeric {{ font-family: {MONO_FONTS}; font-feature-settings: "tnum"; }}

/* --------------------------------------------------------------- marca */
.brand-icon {{ color: {c(PT)}; -gtk-icon-shadow: 0 0 10px {c(P, 0.9 * g)}; }}
.brand-main {{ font-family: {HUD_FONTS}; font-weight: 900; letter-spacing: 3px; font-size: 1.05em; }}
.brand-accent {{
  font-family: {HUD_FONTS}; font-weight: 900; letter-spacing: 3px; font-size: 1.05em;
  color: {c(PT)};
  text-shadow: 0 0 12px {c(P, 0.8 * g)};
}}
.brand-version {{
  font-family: {MONO_FONTS}; font-size: 0.72em; font-weight: 700;
  color: {c(T, 0.55)};
  border: 1px solid {c(T, 0.15)};
  border-radius: 6px; padding: 0 6px;
}}

/* ---------------------------------------------------------- nav lateral */
.nav-rail {{
  border-right: 1px solid {c(T, line)};
  background-color: {c(T, 0.02)};
  padding: 14px 8px;
}}
button.nav-btn {{
  background: transparent;
  border-radius: 14px;
  padding: 10px 4px 8px 4px;
  min-width: 70px;
  color: {c(T, 0.55)};
  box-shadow: none;
  transition: all 180ms ease-out;
}}
button.nav-btn:hover {{ background-color: {c(P, 0.08)}; color: {c(T)}; }}
button.nav-btn:checked {{
  background-color: {c(P, 0.14)};
  color: {c(PT)};
  box-shadow: inset 3px 0 {c(P)}, 0 0 18px {c(P, 0.25 * g)};
}}
button.nav-btn:checked image {{ -gtk-icon-shadow: 0 0 8px {c(P, 0.9 * g)}; }}
.nav-label {{ font-size: 0.68em; font-weight: 800; letter-spacing: 1.5px; }}
button.nav-small {{
  background: transparent; border-radius: 12px; padding: 8px;
  color: {c(T, 0.5)}; box-shadow: none;
}}
button.nav-small:hover {{ color: {c(PT)}; background-color: {c(P, 0.08)}; }}

/* ------------------------------------------------------ barra do mouse */
.device-bar {{
  border-bottom: 1px solid {c(T, line)};
  background-color: {c(T, 0.02)};
  padding: 10px 18px;
}}
.device-icon {{
  background-color: {c(P, 0.12)};
  border: 1px solid {c(P, 0.5)};
  border-radius: 12px;
  padding: 9px;
  color: {c(PT)};
  box-shadow: 0 0 16px {c(P, 0.25 * g)};
}}
.device-bar dropdown > button {{
  background: transparent; box-shadow: none;
  padding: 0 4px; min-height: 26px;
  font-weight: 800; font-size: 1.05em;
}}
.device-bar dropdown > button:hover {{ background-color: {c(P, 0.08)}; }}
.device-meta {{ font-family: {MONO_FONTS}; font-size: 0.78em; color: {c(T, 0.5)}; }}

/* ----------------------------------------------------------- etiquetas */
.chip {{
  border-radius: 999px; padding: 2px 10px;
  font-size: 0.7em; font-weight: 800; letter-spacing: 1.5px;
}}
.chip.ok   {{ color: {c(GOOD)}; background-color: {c(GOOD, 0.12)}; border: 1px solid {c(GOOD, 0.5)}; }}
.chip.warn {{ color: {c(WARN)}; background-color: {c(WARN, 0.12)}; border: 1px solid {c(WARN, 0.5)}; }}
.chip.bad  {{ color: {c(BAD)};  background-color: {c(BAD, 0.12)};  border: 1px solid {c(BAD, 0.5)}; }}
.section-title {{
  font-family: {HUD_FONTS};
  font-size: 0.74em; font-weight: 800; letter-spacing: 2.5px;
  color: {c(PT)};
}}

/* --------------------------------------------------------------- cartões */
.g-card {{
  background-color: {c(SURF)};
  border: 1px solid {c(T, line)};
  border-radius: 16px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, {shade});
}}
.g-card.glow {{
  border-color: {c(P, 0.45)};
  box-shadow: 0 0 0 1px {c(P, 0.08)}, 0 0 30px {c(P, 0.14 * g)}, 0 8px 28px rgba(0, 0, 0, {shade});
}}
.g-card-pad {{ padding: 16px 18px; }}
.graph-card {{ padding: 14px 16px 10px 16px; }}

/* -------------------------------------------------------------- botões */
button.g-primary {{
  background-image: linear-gradient(120deg, {c(P)}, {c(S)});
  background-color: {c(P)};
  color: {c(ON)};
  font-weight: 900; letter-spacing: 1px;
  border-radius: 12px; padding: 10px 24px;
  border: none;
  box-shadow: 0 0 22px {c(P, 0.45 * g)};
  transition: all 160ms ease-out;
}}
button.g-primary:hover {{ box-shadow: 0 0 34px {c(P, 0.7 * g)}; filter: brightness(1.08); }}
button.g-primary:active {{ filter: brightness(0.92); }}
button.g-danger {{
  background-color: {c(BAD, 0.14)};
  background-image: none;
  color: {c(BAD)};
  font-weight: 900; letter-spacing: 1px;
  border-radius: 12px; padding: 10px 24px;
  border: 1px solid {c(BAD, 0.65)};
  box-shadow: 0 0 20px {c(BAD, 0.35 * g)};
}}
button.g-danger:hover {{ background-color: {c(BAD, 0.24)}; }}
button.g-ghost {{
  background-color: {c(T, 0.04)};
  border: 1px solid {c(T, line + 0.02)};
  border-radius: 12px; padding: 8px 16px;
  font-weight: 700;
  box-shadow: none;
  transition: all 160ms ease-out;
}}
button.g-ghost:hover {{ border-color: {c(P, 0.65)}; color: {c(PT)}; box-shadow: 0 0 14px {c(P, 0.25 * g)}; }}
button.g-icon {{
  background-color: {c(T, 0.04)};
  border: 1px solid {c(T, line + 0.02)};
  border-radius: 11px; padding: 8px; min-width: 20px; min-height: 20px;
  box-shadow: none;
}}
button.g-icon:hover {{ border-color: {c(P, 0.65)}; color: {c(PT)}; }}
button.g-icon.active {{
  color: {c(PT)};
  border-color: {c(P)};
  animation: glowpulse 0.8s ease-in-out infinite alternate;
}}
button.action-tile {{
  background-color: {c(SURF)};
  background-image: none;
  border: 1px solid {c(T, line)};
  border-radius: 16px;
  padding: 18px 16px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, {shade * 0.85});
  transition: all 180ms ease-out;
}}
button.action-tile:hover {{
  border-color: {c(P, 0.65)};
  background-color: {c(P, 0.07)};
  box-shadow: 0 0 26px {c(P, 0.22 * g)};
}}
button.action-tile.primary {{
  border-color: {c(P, 0.6)};
  background-image: linear-gradient(130deg, {c(P, 0.20)}, {c(S, 0.12)});
  box-shadow: 0 0 26px {c(P, 0.25 * g)};
}}
button.action-tile.primary image {{ color: {c(PT)}; -gtk-icon-shadow: 0 0 10px {c(P, 0.9 * g)}; }}
.tile-title {{ font-family: {HUD_FONTS}; font-weight: 800; letter-spacing: 1px; font-size: 1.05em; }}
button:disabled {{ opacity: 0.4; box-shadow: none; filter: none; }}
headerbar button.g-primary, headerbar button.g-ghost {{ padding: 4px 14px; border-radius: 10px; }}

/* ----------------------------------------------- seletor segmentado */
.segmented {{
  background-color: {c(T, 0.04)};
  border: 1px solid {c(T, line)};
  border-radius: 12px;
  padding: 3px;
}}
.segmented > button {{
  background: transparent; box-shadow: none;
  border-radius: 9px; padding: 5px 12px; min-height: 0;
  font-family: {MONO_FONTS}; font-weight: 700;
  color: {c(T, 0.6)};
}}
.segmented > button:hover {{ color: {c(T)}; }}
.segmented > button:checked {{
  background-color: {c(P, 0.16)};
  color: {c(PT)};
  box-shadow: inset 0 0 0 1px {c(P, 0.6)}, 0 0 12px {c(P, 0.22 * g)};
}}

/* ------------------------------------------------------- medidor de Hz */
.hz-value {{
  font-family: {HUD_FONTS};
  font-size: 58px; font-weight: 900;
  font-feature-settings: "tnum";
  color: {c(T)};
  text-shadow: 0 0 18px {c(P, 0.85 * g)}, 0 0 3px {c(P, 0.8 * g)};
}}
.hz-unit {{ font-family: {HUD_FONTS}; font-size: 16px; font-weight: 800; color: {c(PT)}; letter-spacing: 2px; }}
.hz-caption {{ font-family: {HUD_FONTS}; font-size: 0.72em; font-weight: 800; letter-spacing: 3px; color: {c(T, 0.55)}; }}
.badge {{
  padding: 3px 12px;
  border-radius: 999px;
  font-size: 0.78em; font-weight: 800; letter-spacing: 1px;
  background-color: {c(P, 0.14)};
  border: 1px solid {c(P, 0.6)};
  color: {c(PT)};
  box-shadow: 0 0 14px {c(P, 0.25 * g)};
}}

/* --------------------------------------------------------- mini-cards */
.stat-tile {{ padding: 14px 16px; }}
.stat-label {{ font-family: {HUD_FONTS}; font-size: 0.68em; font-weight: 800; letter-spacing: 2px; color: {c(T, 0.55)}; }}
.stat-value {{
  font-family: {MONO_FONTS};
  font-size: 17px; font-weight: 800;
  font-feature-settings: "tnum";
  color: {c(T)};
}}
.stat-value.big {{ font-size: 24px; text-shadow: 0 0 14px {c(P, 0.45 * g)}; }}
.stat-sub {{ font-size: 0.78em; color: {c(T, 0.5)}; }}
.stat-accent {{ background-color: {c(P)}; border-radius: 3px; min-width: 3px; box-shadow: 0 0 10px {c(P, g)}; }}

progressbar.neon > trough {{
  min-height: 6px; border-radius: 99px;
  background-color: {c(T, 0.08)};
  border: none;
}}
progressbar.neon > trough > progress {{
  min-height: 6px; border-radius: 99px;
  background-image: linear-gradient(90deg, {c(S)}, {c(P)});
  background-color: {c(P)};
  box-shadow: 0 0 10px {c(P, 0.7 * g)};
  border: none;
}}

/* ----------------------------------------------------- cartão de status */
.status-title {{ font-family: {HUD_FONTS}; font-size: 1.35em; font-weight: 900; letter-spacing: 1px; }}
.status-text {{ color: {c(T, 0.78)}; }}
.status-live {{ font-family: {MONO_FONTS}; color: {c(PT)}; }}
.led {{
  min-width: 10px; min-height: 10px; border-radius: 99px;
  background-color: {c(P)};
  box-shadow: 0 0 10px {c(P, g)};
}}
.led.ok   {{ background-color: {c(GOOD)}; box-shadow: 0 0 10px {c(GOOD, g)}; }}
.led.warn {{ background-color: {c(WARN)}; box-shadow: 0 0 10px {c(WARN, g)}; }}
.led.rec {{
  background-color: {c(BAD)}; box-shadow: 0 0 12px {c(BAD, g)};
  animation: blink 0.9s ease-in-out infinite alternate;
}}
.recording {{ color: {c(BAD)}; text-shadow: 0 0 16px {c(BAD, 0.8 * g)}; }}
.instructions-text {{ color: {c(T, 0.65)}; }}

/* -------------------------------------------------------- área de teste */
.test-pad {{
  background-color: {c(DEEP)};
  border: 1px solid {c(P, 0.6)};
  border-radius: 18px;
  margin: 12px;
  box-shadow: inset 0 0 70px {c(P, 0.10 * g)}, 0 0 30px {c(P, 0.18 * g)};
}}
.test-pad.rec {{
  border-color: {c(BAD, 0.75)};
  box-shadow: inset 0 0 70px {c(BAD, 0.10 * g)}, 0 0 30px {c(BAD, 0.2 * g)};
}}
.pad-title {{ font-family: {HUD_FONTS}; font-size: 2em; font-weight: 900; letter-spacing: 2px; text-shadow: 0 0 18px {c(P, 0.6 * g)}; }}
.pad-live {{ font-family: {MONO_FONTS}; font-size: 1.25em; font-weight: 800; color: {c(PT)}; text-shadow: 0 0 12px {c(P, 0.7 * g)}; }}
.pad-icon {{ color: {c(PT)}; -gtk-icon-shadow: 0 0 16px {c(P, 0.9 * g)}; }}

/* ------------------------------------------- listas, avisos e diálogos */
spinbutton, entry {{ font-family: {MONO_FONTS}; }}
toast {{
  border: 1px solid {c(P, 0.45)};
  box-shadow: 0 0 22px {c(P, 0.25 * g)};
}}
popover > contents {{ border: 1px solid {c(P, 0.28)}; }}

/* ------------------------------------------------------- diagnóstico */
textview.terminal, textview.terminal > text {{
  background-color: {c(DEEP)};
  color: {c(PT)};
}}
textview.terminal {{ font-family: {MONO_FONTS}; font-size: 10pt; }}
.plot-controls {{
  background-color: {c(T, 0.02)};
  border-bottom: 1px solid {c(P, 0.25)};
}}
window.gamer.plot-window {{ background-color: {c(BG)}; }}

@keyframes blink {{ from {{ opacity: 1; }} to {{ opacity: 0.25; }} }}
@keyframes glowpulse {{
  from {{ box-shadow: 0 0 4px {c(P, 0.3)}; }}
  to {{ box-shadow: 0 0 20px {c(P, 0.9 * g)}; }}
}}
"""


theme = Theme()
