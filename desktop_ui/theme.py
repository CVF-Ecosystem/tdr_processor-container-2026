"""Identity shared with Dashboard G4 (dashboard_web/dashboard.css): colours, type, one light from the top left.
Raised high = main command. Raised low = other commands. Sunk = boxes to type in. Lists and figures stay flat."""
from __future__ import annotations

import tkinter as tk
from functools import lru_cache
from pathlib import Path
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageFilter, ImageTk

INK, QUIET, BRAND, BRAND2 = "#1b2138", "#4f5870", "#3b4094", "#2c3075"
SOFT, BG, CARD, LINE, EDGE, HEAD = "#eceef8", "#e3e6ef", "#ffffff", "#d3d8e5", "#7d86a0", "#f6f7fb"
GOOD, WARN, WARNBG, WARNLINE, BAD, BADBG, FOCUS = "#1f6b3f", "#7a4100", "#fdf1d9", "#e2b257", "#9b2c1f", "#fbe9e6", "#0b63c4"
SINK, OFF = "#eef0f7", "#6b748c"
FAMILY = "Segoe UI"
LOGO = Path(__file__).with_name("logo.png")

# kind -> state -> (face from, face to, border, text colour, outer shadows, pressed)
_UP1 = ((4, 7, 6, BRAND2, 150), (-3, -3, 4, "#ffffff", 230))
_UP2 = ((1, 3, 3, BRAND2, 70), (-2, -2, 3, "#ffffff", 230))
_UP2H = ((2, 4, 4, BRAND2, 100), (-2, -2, 3, "#ffffff", 230))
STYLES = {
    "main": {"normal": ("#4a50ab", "#333885", None, "#ffffff", _UP1, False),
             "hover": ("#565cbd", "#3a3f93", None, "#ffffff", _UP1, False),
             "down": ("#2f3480", "#3f45a0", None, "#ffffff", (), True)},
    "plain": {"normal": ("#ffffff", "#e4e8f3", "#b4bbd4", INK, _UP2, False),
              "hover": ("#ffffff", SOFT, "#9aa3c4", BRAND2, _UP2H, False),
              "down": ("#dfe3ef", "#f4f6fb", EDGE, BRAND2, (), True)},
    "warn": {"normal": ("#fff6e2", "#f8e4b6", WARNLINE, WARN, _UP2, False),
             "hover": ("#fff9ec", "#f5dca4", "#c99632", WARN, _UP2H, False),
             "down": ("#f1d9a2", "#fdf1d9", "#c99632", WARN, (), True)},
}
_DISABLED = (HEAD, HEAD, LINE, OFF, (), False)


def _keep(cls):
    """ttkbootstrap restyles plain Tk widgets as they are created. Apply the asked colours again afterwards."""
    class Kept(cls):
        def __init__(self, parent=None, **options):
            super().__init__(parent, **options)
            if options:
                self.configure(**options)
    Kept.__name__ = cls.__name__
    return Kept


Frame, Label, Entry, Canvas, Toplevel = map(_keep, (tk.Frame, tk.Label, tk.Entry, tk.Canvas, tk.Toplevel))


def scale(widget) -> float:
    return widget.winfo_fpixels("1i") / 96


def font(size=10, weight="normal"):
    return (FAMILY, size, weight)


def _rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _gradient(size, a, b):
    a, b = _rgb(a), _rgb(b)
    mid = tuple((x + y) // 2 for x, y in zip(a, b))
    g = Image.new("RGB", (2, 2))
    g.putdata([a, mid, mid, b])
    return g.resize(size, Image.BILINEAR)


@lru_cache(maxsize=256)
def _surface(w, h, margin, radius, spec, bg):
    """One rounded face with its shadows, drawn three times larger and reduced so edges stay smooth."""
    a, b, border, _, shadows, pressed = spec
    k = 3
    W, H = (w + 2 * margin) * k, (h + 2 * margin) * k
    box = (margin * k, margin * k, (margin + w) * k - 1, (margin + h) * k - 1)
    r = radius * k
    img = Image.new("RGB", (W, H), _rgb(bg))
    for dx, dy, blur, colour, alpha in shadows:
        layer = Image.new("L", (W, H), 0)
        ImageDraw.Draw(layer).rounded_rectangle(
            (box[0] + dx * k, box[1] + dy * k, box[2] + dx * k, box[3] + dy * k), r, fill=alpha)
        img.paste(_rgb(colour), (0, 0, W, H), layer.filter(ImageFilter.GaussianBlur(blur * k)))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, r, fill=255)
    face = _gradient((W, H), a, b)
    if pressed:  # light is blocked by the top and left edges
        inner = Image.new("L", (W, H), 120)
        ImageDraw.Draw(inner).rounded_rectangle(
            (box[0] + 3 * k, box[1] + 4 * k, box[2] + 6 * k, box[3] + 6 * k), r, fill=0)
        face.paste((28, 31, 90), (0, 0, W, H), inner.filter(ImageFilter.GaussianBlur(3 * k)))
    img.paste(face, (0, 0), mask)
    if border:
        ImageDraw.Draw(img).rounded_rectangle(box, r, outline=_rgb(border), width=k)
    return img.resize((w + 2 * margin, h + 2 * margin), Image.LANCZOS)


def surface(w, h, margin, radius, spec, bg):
    return ImageTk.PhotoImage(_surface(w, h, margin, radius, spec, bg))


class SoftButton(Label):
    """A command. kind: main (raised high), plain or warn (raised low)."""

    def __init__(self, parent, text, command=None, kind="plain", width=None):
        self.s = scale(parent)
        super().__init__(parent, compound="center", bd=0, cursor="hand2", takefocus=1,
                         bg=parent["bg"], font=font(10, "bold"), highlightthickness=max(1, round(2 * self.s)),
                         highlightbackground=parent["bg"], highlightcolor=FOCUS)
        self.command, self.kind, self.min_width = command, kind, width
        self.enabled, self.mode = True, "normal"
        self._measure = tkfont.Font(font=self["font"])
        self.set(text=text)
        self.bind("<Enter>", lambda _: self._mode("hover"))
        self.bind("<Leave>", lambda _: self._mode("normal"))
        self.bind("<ButtonPress-1>", lambda _: self._mode("down"))
        self.bind("<ButtonRelease-1>", self._release)
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda _: self.invoke())

    def set(self, text=None, kind=None, enabled=None):
        if text is not None:
            self._text = text
        if kind is not None:
            self.kind = kind
        if enabled is not None:
            self.enabled = bool(enabled)
        self._draw()

    def _mode(self, mode):
        if self.enabled and mode != self.mode:
            self.mode = mode
            self._draw()

    def _draw(self):
        s = self.s
        spec = STYLES[self.kind][self.mode] if self.enabled else _DISABLED
        w = max(self._measure.measure(self._text) + round(28 * s), round((self.min_width or 0) * s))
        self._image = surface(w, round(36 * s), round(8 * s), round(9 * s), spec, self["bg"])
        self.configure(image=self._image, text=self._text, fg=spec[3],
                       cursor="hand2" if self.enabled else "arrow", takefocus=1 if self.enabled else 0)

    def _release(self, event):
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self._mode("hover" if inside else "normal")
        if inside:
            self.invoke()

    def invoke(self):
        if self.enabled and self.command:
            self.command()


class Switch(Label):
    """On/off choice with its caption. The caller owns the value; the switch only reports the click."""

    def __init__(self, parent, text, command=None):
        self.s = scale(parent)
        super().__init__(parent, text="  " + text, compound="left", bd=0, bg=parent["bg"], fg=INK,
                         font=font(10, "bold"), cursor="hand2", takefocus=1,
                         highlightthickness=max(1, round(2 * self.s)), highlightbackground=parent["bg"],
                         highlightcolor=FOCUS)
        self.command, self.on, self.enabled = command, False, True
        self._draw()
        self.bind("<ButtonRelease-1>", lambda _: self.invoke())
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda _: self.invoke())

    def set(self, on=None, enabled=None):
        if on is not None:
            self.on = bool(on)
        if enabled is not None:
            self.enabled = bool(enabled)
        self._draw()

    def invoke(self):
        if self.enabled and self.command:
            self.command(not self.on)

    def _draw(self):
        self._image = ImageTk.PhotoImage(_switch(round(40 * self.s), round(22 * self.s), self.on, self.enabled, self["bg"]))
        self.configure(image=self._image, fg=INK if self.enabled else OFF, cursor="hand2" if self.enabled else "arrow")


@lru_cache(maxsize=16)
def _switch(w, h, on, enabled, bg):
    k = 3
    img = Image.new("RGB", (w * k, h * k), _rgb(bg))
    d = ImageDraw.Draw(img)
    track = (BRAND if on else SINK) if enabled else HEAD
    edge = (BRAND if on else EDGE) if enabled else LINE
    d.rounded_rectangle((k, k, w * k - k - 1, h * k - k - 1), h * k, fill=_rgb(track), outline=_rgb(edge), width=2 * k)
    if not on and enabled:  # sunk: shade under the top-left edge
        d.arc((3 * k, 3 * k, h * k, h * k - 3 * k), 110, 290, fill=(196, 202, 220), width=2 * k)
    r = (h - 10) * k // 2
    cx = (w - h // 2 - 1) * k if on else (h // 2 + 1) * k
    knob = "#ffffff" if on else (EDGE if enabled else LINE)
    d.ellipse((cx - r, h * k // 2 - r, cx + r, h * k // 2 + r), fill=_rgb(knob))
    return img.resize((w, h), Image.LANCZOS)


class SunkEntry(Frame):
    """A box to type in, pressed into the surface."""

    def __init__(self, parent, variable, width=24, show=""):
        super().__init__(parent, bg=EDGE, bd=0)
        s = scale(parent)
        shade = Frame(self, bg="#c5cbdc")
        shade.pack(padx=1, pady=1, fill="both", expand=True)
        self.entry = Entry(shade, textvariable=variable, width=width, show=show, relief="flat", bd=0, bg=SINK,
                              fg=INK, insertbackground=INK, font=font(10), highlightthickness=round(2 * s),
                              highlightbackground=SINK, highlightcolor=FOCUS, disabledbackground=HEAD)
        self.entry.pack(padx=(2, 0), pady=(2, 0), ipady=round(5 * s), ipadx=round(4 * s), fill="both", expand=True)


def logo(widget, size=40):
    image = Image.open(LOGO)
    px = round(size * scale(widget))
    image.thumbnail((px, px), Image.LANCZOS)
    return ImageTk.PhotoImage(image)


def apply_identity(window, title="Báo cáo tàu TDR"):
    """Window title and icon. Call once on the top-level window."""
    window.title(title)
    window.configure(bg=BG)
    window._tdr_icon = ImageTk.PhotoImage(Image.open(LOGO))
    window.iconphoto(True, window._tdr_icon)
