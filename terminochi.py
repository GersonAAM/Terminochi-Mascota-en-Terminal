#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TERMINOCHI - una mascota virtual para la terminal.

Controles: flechas para moverte, Enter para seleccionar, Esc para volver.
La partida se guarda sola y la mascota solo "vive" mientras el juego esta abierto.
Pon canciones (.mp3, .wav...) en la carpeta "music" (o instala FreePlay) para que tu mascota baile.
"""

import collections
import functools
import json
import math
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import time
import unicodedata

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SAVE_FILE = os.path.join(BASE_DIR, "terminochi_save.json")
MUSIC_DIR = os.path.join(BASE_DIR, "music")
UI_LOCK_FILE = os.path.join(BASE_DIR, "terminochi_ui.lock")
DAEMON_LOCK_FILE = os.path.join(BASE_DIR, "terminochi_daemon.lock")

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"

# --------------------------------------------------------------------------
# Terminal: colores, teclado y dibujo
# --------------------------------------------------------------------------

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
INVERSE = "\x1b[7m"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


@functools.lru_cache(maxsize=None)
def fg(n):
    return f"\x1b[38;5;{n}m"


@functools.lru_cache(maxsize=None)
def bg(n):
    return f"\x1b[48;5;{n}m"


COL = {
    "border": fg(110), "title": fg(219) + BOLD, "text": fg(253), "dim": fg(244),
    "sun": fg(220), "cloud": fg(255), "hill": fg(108), "grass": fg(70), "grass2": fg(34),
    "grass3": fg(112), "dirt": fg(28), "leaf": fg(34), "leaf2": fg(28), "trunk": fg(130),
    "fence": fg(180), "stem": fg(28), "apple": fg(196),
    "wall": fg(239), "wood": fg(137), "wood2": fg(94), "floor": fg(137),
    "lamp": fg(222), "rug": fg(168), "curtain": fg(175), "plant": fg(35), "pot": fg(166),
    "pillow": fg(255), "night": bg(17), "star": bg(17) + fg(229), "mount": fg(109),
    "heart": fg(204), "ball": fg(196), "zzz": fg(117), "blush": fg(211), "shadow": fg(240),
    "butterfly": fg(213),
    "console": fg(250), "console2": fg(242), "crt": bg(22) + fg(46) + BOLD,
    "crt_bg": bg(22), "crt_fruit": bg(22) + fg(196) + BOLD, "led": fg(196) + BOLD,
}
PARTY = [196, 208, 226, 46, 51, 21, 201, 213]  # colores de fiesta


@functools.lru_cache(maxsize=4096)
def vis_len(s):
    return len(ANSI_RE.sub("", s))


def pad(s, width):
    return s + " " * max(0, width - vis_len(s))


def clip_ansi(s, width):
    """Recorta una cadena con codigos ANSI a un maximo de `width` columnas visibles."""
    if width <= 0:
        return ""
    if vis_len(s) <= width:
        return s
    out = []
    seen = 0
    pos = 0
    for m in ANSI_RE.finditer(s):
        chunk = s[pos:m.start()]
        if chunk:
            take = min(len(chunk), width - seen)
            out.append(chunk[:take])
            seen += take
            if seen >= width:
                out.append(RESET)
                return "".join(out)
        out.append(m.group(0))
        pos = m.end()
    rem = s[pos:]
    if rem and seen < width:
        out.append(rem[:width - seen])
    out.append(RESET)
    return "".join(out)


def fit_pad(s, width):
    """Ajusta `s` exactamente a `width` columnas visibles (recorta o rellena)."""
    n = vis_len(s)
    if n >= width:
        return clip_ansi(s, width)
    return s + " " * (width - n)


def center_block(lines, cols, rows):
    """Centra un bloque de lineas horizontal y verticalmente en la terminal."""
    if not lines:
        return lines
    safe_lines = [clip_ansi(line, cols) for line in lines]
    block_w = max(vis_len(line) for line in safe_lines)
    lpad = " " * max(0, (cols - block_w) // 2)
    tpad = max(0, (rows - len(safe_lines)) // 2)
    centered = [""] * tpad + ([lpad + line for line in safe_lines] if lpad else safe_lines)
    return centered[:max(1, rows)]


if IS_WINDOWS:
    import msvcrt

    def _setup_windows_console():
        """Activa UTF-8 (CP65001) y Virtual Terminal Processing (ANSI) en CMD y PowerShell."""
        os.system("")
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleOutputCP(65001)
            kernel32.SetConsoleCP(65001)
            for std_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
                handle = kernel32.GetStdHandle(std_id)
                if handle and handle != -1:
                    mode = ctypes.c_uint32()
                    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                        kernel32.SetConsoleMode(handle, mode.value | 0x0001 | 0x0004)
        except Exception:
            pass

    class KeyReader:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get_key(self, timeout):
            end = time.monotonic() + timeout
            while True:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):
                        code = msvcrt.getwch()
                        return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(code)
                    return _translate(ch)
                if time.monotonic() >= end:
                    return None
                time.sleep(0.01)
else:
    import select
    import termios
    import tty

    class KeyReader:
        def __enter__(self):
            self.fd = sys.stdin.fileno()
            self.old = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
            return self

        def __exit__(self, *exc):
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)
            return False

        def _ready(self, timeout):
            return bool(select.select([self.fd], [], [], timeout)[0])

        def get_key(self, timeout):
            if not self._ready(timeout):
                return None
            b = os.read(self.fd, 1)
            if b == b"\x1b":
                if self._ready(0.025):
                    b2 = os.read(self.fd, 1)
                    if b2 in (b"[", b"O") and self._ready(0.025):
                        code = os.read(self.fd, 1)
                        while code in b"0123456789;" and self._ready(0.01):
                            code = os.read(self.fd, 1)
                        return {b"A": "UP", b"B": "DOWN", b"D": "LEFT", b"C": "RIGHT"}.get(code)
                return "ESC"
            # caracteres UTF-8 de varios bytes (ñ, acentos)
            first = b[0]
            extra = 1 if first >= 0xC0 else 0
            extra += 1 if first >= 0xE0 else 0
            extra += 1 if first >= 0xF0 else 0
            if extra:
                b += os.read(self.fd, extra)
            return _translate(b.decode("utf-8", "ignore"))


def drain_keys(keys, timeout):
    """Lee una tecla con espera `timeout` y drena las pulsaciones en cola sin bloquear."""
    first = keys.get_key(timeout)
    if first is None:
        return []
    out = [first]
    if first == "ESC":
        return out
    for _ in range(6):
        nxt = keys.get_key(0)
        if nxt is None:
            break
        out.append(nxt)
        if nxt == "ESC":
            break
    return out


def _translate(ch):
    if ch in ("\r", "\n"):
        return "ENTER"
    if ch == "\x1b":
        return "ESC"
    if ch in ("\x08", "\x7f"):
        return "BACKSPACE"
    if ch == "\x03":
        raise KeyboardInterrupt
    return ch


_last_out = None


def draw(lines):
    """Escribe el frame solo si cambio respecto al anterior."""
    global _last_out
    out = "\x1b[H" + "\x1b[K\n".join(lines) + "\x1b[K\x1b[J"
    if out == _last_out:
        return
    _last_out = out
    sys.stdout.write(out)
    sys.stdout.flush()


def clear_screen():
    global _last_out
    _last_out = None
    sys.stdout.write("\x1b[2J")


# --------------------------------------------------------------------------
# Lienzo: matriz de (caracter, color)
# --------------------------------------------------------------------------

SCENE_W, SCENE_H = 100, 17
FLOOR_Y = SCENE_H - 3  # fila donde apoyan las patas


def blank_grid():
    return [[(" ", "")] * SCENE_W for _ in range(SCENE_H)]


def stamp(grid, lines, x, y, color, accents=None):
    """Dibuja lines sobre grid; los espacios de los bordes de cada linea son
    transparentes. accents asigna colores propios a ciertos caracteres."""
    for i, line in enumerate(lines):
        row = y + i
        if not 0 <= row < SCENE_H:
            continue
        body = line.strip(" ")
        start = len(line) - len(line.lstrip(" "))
        cells = grid[row]
        for j, ch in enumerate(body):
            col = x + start + j
            if 0 <= col < SCENE_W:
                cells[col] = (ch, accents.get(ch, color) if accents else color)


def grid_to_lines(grid):
    out = []
    for row in grid:
        parts, cur = [], None
        for ch, color in row:
            if color != cur:
                parts.append(RESET + color)
                cur = color
            parts.append(ch)
        parts.append(RESET)
        out.append("".join(parts))
    return out


# --------------------------------------------------------------------------
# Mascotas: cabeza + cuerpo con poses
# --------------------------------------------------------------------------
# Todas las piezas estan centradas en la columna 7.

PETS = {
    "gatito": {
        "label": "Gatito", "color": 215, "mouth": "w", "feet": "U", "tail": ("~", "S"),
        "sound": "prrr~ prrr~",
        "head": [
            "   /\\_____/\\",
            "  /  {l}   {r}  \\",
            " ( {c}  ={m}=  {c} )",
            "   `-.___.-'",
        ],
        "mouth_row": 2, "back_replace": {"= =": "   "},
    },
    "pollito": {
        "label": "Pollito", "color": 227, "mouth": "v", "feet": "^", "tail": ("", ""),
        "sound": "¡pío pío pío!",
        "head": [
            "      \\|/",
            "    .-'''-.",
            "   /  {l} {r}  \\",
            "  | {c}  {m}  {c} |",
            "   \\_______/",
        ],
        "mouth_row": 3, "back_replace": {},
    },
    "perrito": {
        "label": "Perrito", "color": 180, "mouth": "w", "feet": "U", "tail": ("/", "\\"),
        "sound": "*mueve la colita sin parar*",
        "head": [
            "    _______",
            " .-/       \\-.",
            "( (  {l}   {r}  ) )",
            " \\_|{c} (_) {c}|_/",
            "     \\_{m}_/",
        ],
        "mouth_row": 4, "back_replace": {"(_)": "   "},
    },
}
PET_ORDER = ["gatito", "pollito", "perrito"]

_TOP = ["   .'     '.", "  /|       |\\", " / |       | \\"]
_HIP = "   '._____.'  {T}"
BODIES = {
    "stand": _TOP + [_HIP, "     {F}   {F}"],
    "up": ["\\  .'     '.  /", " \\_|       |_/", "   |       |", _HIP, "     {F}   {F}"],
    "left": ["\\  .'     '.", " \\_|       |\\", "   |       | \\", _HIP, "    {F}     {F}"],
    "right": ["   .'     '.  /", "  /|       |_/", " / |       |", _HIP, "    {F}     {F}"],
    "squat": [" _.'       '._", "/  |       |  \\", _HIP, "   {F}/     \\{F}"],
    "kick_l": _TOP + [_HIP, "  {F}__/   {F}"],
    "kick_r": _TOP + [_HIP, "     {F}   \\__{F}"],
    "walk1": _TOP + [_HIP, "    {F}     {F}"],
    "walk2": _TOP + [_HIP, "      {F} {F}"],
}
PET_W = 16
for _pet in PETS.values():
    _pet["head_h"] = len(_pet["head"])


@functools.lru_cache(maxsize=1024)
def compose_sprite(species, pose, l, r, m, c=" ", tail=0, head_dx=0, back=False):
    """Une cabeza y cuerpo. Devuelve (lineas, desplazamiento_x)."""
    pet = PETS[species]
    if back:
        l = r = m = c = " "
    head = [h.format(l=l, r=r, m=m, c=c) for h in pet["head"]]
    if back:
        for old, new in pet["back_replace"].items():
            head = [h.replace(old, new) for h in head]
    body = [b.format(F=pet["feet"], T=pet["tail"][tail]) for b in BODIES[pose]]
    lpad = max(0, -head_dx)
    head = [" " * (lpad + head_dx) + h for h in head]
    body = [" " * lpad + b for b in body]
    return tuple(head + body), -lpad


# Coreografias de baile: (pose, dx, dy, mover_cabeza, de_espaldas)
DANCES = [
    ("Paso lateral", [("left", -2, 0, -1, 0), ("stand", -4, 0, 0, 0), ("left", -2, 0, -1, 0),
                      ("stand", 0, 0, 0, 0), ("right", 2, 0, 1, 0), ("stand", 4, 0, 0, 0),
                      ("right", 2, 0, 1, 0), ("stand", 0, 0, 0, 0)]),
    ("Saltitos", [("squat", 0, 0, 0, 0), ("up", 0, 2, 0, 0), ("up", 0, 3, 0, 0), ("up", 0, 2, 0, 0),
                  ("squat", 0, 0, 0, 0), ("stand", 0, 0, 0, 0), ("up", 0, 1, 0, 0), ("stand", 0, 0, 0, 0)]),
    ("Giro", [("stand", 0, 0, 0, 0), ("right", 1, 0, 1, 0), ("stand", 0, 1, 0, 1), ("left", -1, 0, -1, 0),
              ("stand", 0, 0, 0, 0), ("up", 0, 1, 0, 0), ("stand", 0, 0, 0, 0), ("squat", 0, 0, 0, 0)]),
    ("Patadas", [("kick_l", 0, 0, -1, 0), ("stand", 0, 0, 0, 0), ("kick_r", 0, 0, 1, 0), ("stand", 0, 0, 0, 0),
                 ("kick_l", -1, 1, -1, 0), ("stand", 0, 0, 0, 0), ("kick_r", 1, 1, 1, 0), ("up", 0, 0, 0, 0)]),
    ("Cabeceo", [("stand", 0, 0, -1, 0), ("stand", 0, 0, 1, 0), ("stand", 0, 0, -1, 0), ("stand", 0, 0, 1, 0),
                 ("up", 0, 0, -1, 0), ("up", 0, 0, 1, 0), ("up", 0, 0, -1, 0), ("up", 0, 0, 1, 0)]),
    ("Moonwalk", [("walk1" if i % 2 else "walk2", -min(i, 16 - i), 0, 1, 0) for i in range(16)]),
    ("Robot", [("left", 0, 0, 0, 0), ("left", 0, 0, 0, 0), ("up", 0, 0, 0, 0), ("up", 0, 0, 0, 0),
               ("right", 0, 0, 0, 0), ("right", 0, 0, 0, 0), ("squat", 0, 0, 0, 0), ("stand", 0, 0, 0, 0)]),
]
DANCE_STEPS = 16  # pasos por coreografia (cada paso dura 1/4 de segundo)
DANCE_FACES = [("^", "^", "D"), (">", "<", "o"), ("^", "^", "v"), ("*", "*", "D"),
               ("o", "o", "O"), ("-", "^", "P"), ("^", "^", "w")]

# --------------------------------------------------------------------------
# Escenarios
# --------------------------------------------------------------------------

TREE = [
    "          &&&&&&&&",
    "     &&&&&&&&&&&&&&&&&&",
    "  &&&&&&&&&&&&&&&&&&&&&&&&",
    " &&&&&&&&&&&&&&&&&&&&&&&&&&",
    "  &&&&&&&&&&&&&&&&&&&&&&&&",
    "     &&&&&&&&&&&&&&&&&&",
    "         &&&&&&&&&&",
]
TRUNK = ["|    |", "| )  |", "|    |", "|  ( |", "|    |", "| )  |", "|    |"]
FENCE = [" _   ", "| |  ", "| |==", "| |  ", "| |==", "|_|  "]

SUN = [
    ["   \\  |  /", "    .---.", "--=( {f} )=--", "    '---'", "   /  |  \\"],
    [" `.   :   .'", "    .---.", "  -( {f} )-", "    '---'", " .'   :   `."],
]
CLOUDS = [  # (dibujo, fila, velocidad, desfase)
    (["      .--.", "   .-(    ).", "  (___.__)__)"], 0, 0.8, 10),
    (["  .-~~~-.", " (       )-.", "(___________)"], 1, 0.5, 60),
    (["   .-.", " .(   ).", "(___.__)"], 0, 0.65, 95),
]
FLOWERS = [(3, "@", 205), (9, "*", 196), (16, "o", 226), (23, "@", 213), (30, "*", 203),
           (64, "o", 207), (70, "@", 220), (77, "*", 141), (93, "@", 205)]

WINDOW = [
    "o=========================o",
    " ))|         |         |(( ",
    " ))|         |         |(( ",
    " ) |         |         | ( ",
    " ) |---------+---------| ( ",
    " ) |         |         | ( ",
    " ))|         |         |(( ",
    " ))|_________|_________|(( ",
    "   '=====================' ",
]
WINDOW_X, WINDOW_Y = 2, 1
STARS = [(6, 1), (10, 2), (16, 3), (21, 1), (8, 5), (18, 6), (11, 6), (5, 3), (15, 5)]
PICTURE = [".-----------.", "|    /\\   o |", "|   /  \\/\\  |", "|  /    \\ \\ |", "'-----------'"]
CLOCK = ["  .-----.", " /  12   \\", "|9   o   3|", " \\   6   /", "  '-----'"]
CLOCK_X, CLOCK_Y = 62, 1
CLOCK_HANDS = [(0, -1, "|"), (1, -1, "/"), (1, 0, "-"), (1, 1, "\\"),
               (0, 1, "|"), (-1, 1, "/"), (-1, 0, "-"), (-1, -1, "\\")]
BED = [
    " ___",
    "|   |" + "_" * 23 + " ",
    "|   | .-----.  " + "~" * 12 + " |",
    "|   | '-----'  " + "~" * 12 + " |",
    "|   |" + "_" * 23 + "|",
    "|___|" + " " * 21 + "|_|",
]
LAMP = [" _ ", "/_\\"] + [" | "] * 6 + ["_|_"]
DISCO = [["  |", " .-.", "(#:#)", " '-'"], ["  |", " .-.", "(:#:)", " '-'"]]
CONSOLE_X, CONSOLE_Y = 28, FLOOR_Y - 7
RETRO_CONSOLE = [
    "    \\  /     ",
    " .=========. ",
    " |       |o| ",
    " |       |=| ",
    ".===========.",
    "|[===] :: * |",
    "|___________|",
    "[+oo]   [+oo]",
]
CRT_SNAKE_FRAMES = [
    ("~~o  • ", "       "),
    (" ~~o • ", "       "),
    ("  ~~o• ", "       "),
    ("   ~~~~", "     •o"),
    ("    ~~~", "  •  o~"),
    ("     ~~", "  • o~~"),
    ("      ~", "  •o~~~"),
    ("       ", "  o~~~~"),
    (" •     ", " o~~~~ "),
    (" •o    ", " ~~~~  "),
    (" •~o   ", " ~~~   "),
    (" •~~o  ", " ~~    "),
]


def hills_lines():
    rows = [[" "] * SCENE_W for _ in range(SCENE_H)]
    h = [int(round(6 - 1.3 * math.sin(x / 11) - 0.8 * math.sin(x / 5 + 1))) for x in range(SCENE_W + 1)]
    for x in range(SCENE_W):
        a, b = h[x], h[x + 1]
        if b < a:
            rows[a][x] = "/"
        elif b > a:
            rows[b][x] = "\\"
        else:
            rows[a][x] = "_"
        for y in range(max(a, b) + 1, FLOOR_Y - 5):
            if (x * 7 + y * 13) % 11 == 0:
                rows[y][x] = "."
    return ["".join(r) for r in rows]


def build_garden():
    grid = blank_grid()
    rng = random.Random(7)
    stamp(grid, hills_lines(), 0, 0, COL["hill"])
    stamp(grid, [u * 7 for u in FENCE], 0, FLOOR_Y - 5, COL["fence"])
    stamp(grid, [u * 8 for u in FENCE], 62, FLOOR_Y - 5, COL["fence"])
    leaves = ["".join("%" if ch == "&" and (i * 3 + r * 5) % 7 == 0 else ch for i, ch in enumerate(line))
              for r, line in enumerate(TREE)]
    stamp(grid, leaves, 72, 0, COL["leaf"], {"%": COL["leaf2"]})
    for ax, ay in ((78, 2), (90, 3), (84, 4), (95, 3), (80, 5)):
        stamp(grid, ["o"], ax, ay, COL["apple"])
    stamp(grid, TRUNK, 83, 7, COL["trunk"])
    stamp(grid, ["/      \\"], 82, FLOOR_Y, COL["trunk"])
    grass = "".join(rng.choice("wWwvW") for _ in range(SCENE_W))
    dirt = "".join(rng.choice(",.'` ,") for _ in range(SCENE_W))
    stamp(grid, [grass], 0, FLOOR_Y + 1, COL["grass"], {"W": COL["grass2"], "v": COL["grass3"]})
    stamp(grid, [dirt], 0, FLOOR_Y + 2, COL["dirt"])
    return grid


def build_room():
    grid = blank_grid()
    for r in range(FLOOR_Y + 1):
        for c in range(SCENE_W):
            if (r % 4 == 1 and c % 8 == 3) or (r % 4 == 3 and c % 8 == 7):
                grid[r][c] = (".", COL["wall"])
    stamp(grid, WINDOW, WINDOW_X, WINDOW_Y, COL["wood"],
          {")": COL["curtain"], "(": COL["curtain"], "o": COL["wood2"], "=": COL["wood2"]})
    for dy in (1, 2, 3, 5, 6):  # cielo nocturno dentro de la ventana
        for dx in list(range(4, 13)) + list(range(14, 23)):
            grid[WINDOW_Y + dy][WINDOW_X + dx] = (" ", COL["night"])
    grid[WINDOW_Y + 2][WINDOW_X + 19] = ("C", COL["star"])
    stamp(grid, PICTURE, 32, 1, COL["wood"], {"/": COL["mount"], "\\": COL["mount"], "o": COL["sun"]})
    stamp(grid, CLOCK, CLOCK_X, CLOCK_Y, COL["wood"],
          {d: fg(250) for d in "123456789"} | {"o": COL["lamp"]})
    stamp(grid, BED, 68, FLOOR_Y - 5, COL["wood"],
          {"~": COL["rug"], ".": COL["pillow"], "'": COL["pillow"], "-": COL["pillow"]})
    stamp(grid, LAMP, 97, FLOOR_Y - 8, COL["wood"], {"_": COL["lamp"], "/": COL["lamp"], "\\": COL["lamp"]})
    stamp(grid, ["  \\ | /", " `.\\|/.'"], 0, FLOOR_Y - 4, COL["plant"])
    stamp(grid, ["  (_____)", "   |   |", "   |___|"], 0, FLOOR_Y - 2, COL["pot"])
    stamp(grid, [".----------.", "| JUGUETES |", "|__________|"], 11, FLOOR_Y - 2, COL["wood"],
          {ch: COL["lamp"] for ch in "JUGETS"})
    stamp(grid, ["O"], 14, FLOOR_Y - 3, COL["ball"])
    stamp(grid, ["[A]"], 18, FLOOR_Y - 3, fg(75))
    # Consola retro con TV CRT, cartucho y dos mandos al fondo de la habitacion
    stamp(
        grid,
        RETRO_CONSOLE,
        CONSOLE_X,
        CONSOLE_Y,
        COL["console"],
        {
            "\\": fg(250), "/": fg(250),
            ":": COL["console2"], "_": COL["console2"],
            "[": fg(244), "]": fg(244),
            "+": fg(255) + BOLD,
            "o": fg(196) + BOLD,
            "*": COL["led"],
        },
    )
    # Cartucho retro resaltado en rojo/naranja clasico y dial de la TV en ambar
    grid[CONSOLE_Y + 2][CONSOLE_X + 10] = ("o", fg(214) + BOLD)
    for dx in (2, 3, 4):
        grid[CONSOLE_Y + 5][CONSOLE_X + dx] = ("=", fg(202) + BOLD)
    for dy in (2, 3):
        for dx in range(2, 9):
            grid[CONSOLE_Y + dy][CONSOLE_X + dx] = (" ", COL["crt_bg"])
    stamp(grid, ["=" * SCENE_W], 0, FLOOR_Y + 1, COL["floor"])
    stamp(grid, ["".join("|" if c % 12 == 0 else "_" for c in range(SCENE_W))], 0, FLOOR_Y + 2, COL["wood2"])
    stamp(grid, ["." + "-~" * 19 + "-.", "'" + "~-" * 19 + "~'"], 30, FLOOR_Y + 1, COL["rug"])
    return grid


SCENES = {"jardin": build_garden(), "habitacion": build_room()}
PLACES = {"jardin": "Jardín", "habitacion": "Habitación"}

# --------------------------------------------------------------------------
# Comida y reacciones
# --------------------------------------------------------------------------

# (nombre, tipo, color, cuanto llena)
FOODS = [
    ("Manzana", "fruta", 196, 12), ("Plátano", "fruta", 226, 14),
    ("Fresa", "fruta", 197, 10), ("Uva", "fruta", 135, 8),
    ("Sandía", "fruta", 203, 15), ("Mango", "fruta", 214, 13),
    ("Piña", "fruta", 220, 12), ("Naranja", "fruta", 208, 12),
    ("Cereza", "fruta", 160, 8), ("Kiwi", "fruta", 112, 10),
    ("Zanahoria", "verdura", 208, 18), ("Brócoli", "verdura", 34, 20),
    ("Lechuga", "verdura", 120, 15), ("Pepino", "verdura", 71, 16),
    ("Calabaza", "verdura", 172, 22),
]
FOOD_LABELS = [f[0] for f in FOODS] + ["Volver"]

# 20 reacciones: id -> (texto, ojo izq, ojo der, boca, felicidad, energia)
REACTIONS = {
    "yum": ("¡Ñam ñam! ¡Delicioso!", "^", "^", "D", 8, 0),
    "fav": ("¡¡Es mi favorita!! *ojitos brillantes*", "*", "*", "D", 15, 5),
    "chew": ("*mastica felizmente*", "^", "^", "w", 6, 0),
    "more": ("¡Quiero más, más, más!", "o", "o", "O", 7, 0),
    "hop": ("¡Qué rico! *da saltitos de alegría*", "^", "^", "v", 9, 0),
    "juicy": ("Mmm... ¡qué jugosita!", "-", "-", "~", 5, 0),
    "rainbow": ("¡Wow! ¡Sabe a arcoíris!", "*", "*", "O", 10, 0),
    "lick": ("*se relame los bigotitos*", "^", "-", "P", 6, 0),
    "meh": ("Mmm... no está mal.", "-", "-", "_", 2, 0),
    "sour": ("¡Ácido! ...¡pero me gusta!", ">", "<", "o", 3, 0),
    "crunch": ("¡Crunch crunch crunch!", "o", "o", "D", 5, 0),
    "choke": ("*come tan rápido que se atraganta* ¡cof cof!", "x", "x", "o", 1, 0),
    "ugh": ("¡Puaj! No me gusta eso...", ">", "<", "n", -5, 0),
    "spit": ("*escupe la comida* ¡Bleeeh!", "x", "x", "P", -7, 0),
    "sniff": ("*lo huele con desconfianza*... bueno, ok.", "o", "-", ".", 0, 0),
    "healthy": ("Lo comeré... porque es sano.", "-", "-", "_", 1, 2),
    "full": ("¡Estoy llenito! No me cabe nada más...", "@", "@", "=", -1, 0),
    "burp": ("*¡eructo!* ...¡perdón!", "o", "o", "O", 3, 0),
    "power": ("¡Siento mucha energía! ¡Wiii!", "O", "O", "D", 5, 12),
    "nap": ("*bosteza y cabecea después de comer* zzz", "-", "-", ".", 4, 8),
}
FRUIT_POOL = ["yum", "chew", "more", "hop", "juicy", "rainbow", "lick",
              "sour", "choke", "burp", "power", "nap"]
VEG_POOL = ["meh", "crunch", "ugh", "spit", "sniff", "healthy", "power", "choke"]

PET_PHRASES = ["se acurruca en tu mano", "cierra los ojitos de felicidad",
               "pide más cariñitos", "se pone panza arriba", "te da un besito"]
BALL_PHRASES = ["¡{n} corre tras la pelota!", "¡{n} atrapó la pelota! ¡Qué hábil!",
                "¡{n} rebota junto con la pelota!", "¡Boing, boing! {n} no se cansa de jugar."]

TITLE_LETTERS = {
    "T": [" _____ ", "|_   _|", "  | |  ", "  |_|  "],
    "E": [" ___ ", "| __|", "| _| ", "|___|"],
    "R": [" ___ ", "| _ \\", "|   /", "|_|_\\"],
    "M": [" __  __ ", "|  \\/  |", "| |\\/| |", "|_|  |_|"],
    "I": [" ___ ", "|_ _|", " | | ", "|___|"],
    "N": [" _  _ ", "| \\| |", "| .` |", "|_|\\_|"],
    "O": ["  ___  ", " / _ \\ ", "| (_) |", " \\___/ "],
    "C": ["  ___ ", " / __|", "| (__ ", " \\___|"],
    "H": [" _  _ ", "| || |", "| __ |", "|_||_|"],
}
TITLE = ["".join(TITLE_LETTERS[ch][i] for ch in "TERMINOCHI") for i in range(4)]

# --------------------------------------------------------------------------
# Musica (carpeta local + integracion automatica con FreePlay)
# --------------------------------------------------------------------------

SongTrack = collections.namedtuple("SongTrack", ["source", "name", "duration_ms", "is_remote", "origin"])


def _clean_song_title(text):
    """Normaliza un titulo para que cada caracter ocupe 1 columna en terminal."""
    text = (text or "").translate(str.maketrans({"【": "[", "】": "]"}))
    text = unicodedata.normalize("NFKC", text)
    out = []
    for ch in text:
        if ch in ("\r", "\n", "\t"):
            out.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat.startswith("C") or cat in ("Mn", "Me"):
            continue
        if unicodedata.east_asian_width(ch) in ("W", "F") or ord(ch) >= 0x1F000:
            continue
        out.append(ch)
    cleaned = re.sub(r"\s+", " ", "".join(out)).strip(" -·|")
    return cleaned or "Cancion"


def _format_freeplay_title(titulo, canal):
    title = (titulo or "").strip() or "Sin titulo"
    chan = (canal or "").strip()
    if chan.lower().endswith(" - topic"):
        chan = chan[:-8].strip()
    if chan and chan.lower() != "desconocido" and chan.lower() not in title.lower():
        raw = f"{title} - {chan}"
    else:
        raw = title
    return _clean_song_title(raw)


def _find_freeplay_bin():
    exe = shutil.which("freeplay")
    if exe:
        return exe
    for cand in (
        os.path.expanduser("~/.local/bin/freeplay"),
        "/usr/local/bin/freeplay",
        "/usr/bin/freeplay",
        "/opt/freeplay/venv/bin/freeplay",
        "/usr/lib/freeplay/venv/bin/freeplay",
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _find_ytdlp(fp_bin=None):
    exe = shutil.which("yt-dlp")
    if exe:
        return exe
    fp_bin = fp_bin or _find_freeplay_bin()
    xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    candidates = []
    if fp_bin:
        real_dir = os.path.dirname(os.path.realpath(fp_bin))
        candidates.append(os.path.join(real_dir, "yt-dlp.exe" if IS_WINDOWS else "yt-dlp"))
    candidates.extend([
        os.path.join(xdg_data, "freeplay", "venv", "bin", "yt-dlp"),
        os.path.expanduser("~/.local/share/freeplay/venv/bin", ) + "/yt-dlp",
        "/opt/freeplay/venv/bin/yt-dlp",
        "/usr/lib/freeplay/venv/bin/yt-dlp",
        os.path.expanduser("~/.local/share/pipx/venvs/freeplay/bin/yt-dlp"),
        os.path.expanduser("~/.local/share/uv/tools/freeplay/bin/yt-dlp"),
    ])
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _find_freeplay_db(fp_bin=None):
    xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    candidates = [
        os.path.join(xdg_data, "freeplay", "musica.db"),
        os.path.expanduser("~/.local/share/freeplay/musica.db"),
    ]
    fp_bin = fp_bin or _find_freeplay_bin()
    if fp_bin:
        # Soporte para instalacion editable/clon local (<repo>/.venv/bin/freeplay -> <repo>/musica.db)
        real_bin = os.path.realpath(fp_bin)
        venv_dir = os.path.dirname(os.path.dirname(real_bin))
        repo_dir = os.path.dirname(venv_dir)
        candidates.append(os.path.join(repo_dir, "musica.db"))
    for path in candidates:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def _scan_freeplay_offline_files(exts):
    xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs = [
        os.path.expanduser("~/.local/share/termusic/offline"),
        os.path.join(xdg_data, "termusic", "offline"),
        os.path.join(xdg_data, "freeplay", "offline"),
        os.path.expanduser("~/.local/share/freeplay/offline"),
    ]
    seen_dirs = set()
    by_id = {}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        real_d = os.path.realpath(d)
        if real_d in seen_dirs:
            continue
        seen_dirs.add(real_d)
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            continue
        for fname in entries:
            if not fname.lower().endswith(exts):
                continue
            full = os.path.join(d, fname)
            try:
                if os.path.isfile(full) and os.path.getsize(full) > 0:
                    vid = os.path.splitext(fname)[0]
                    by_id.setdefault(vid, full)
            except OSError:
                continue
    return by_id


def scan_freeplay(exts, allow_urls=False):
    """Carga automaticamente la biblioteca y playlists de FreePlay (GersonAAM/freeplay)."""
    fp_bin = _find_freeplay_bin()
    db_path = _find_freeplay_db(fp_bin)
    offline_by_id = _scan_freeplay_offline_files(exts)
    detected = bool(fp_bin or db_path or offline_by_id)
    if not detected:
        return False, [], []

    library = []
    playlists = []
    seen_local_paths = set()

    if db_path:
        conn = None
        try:
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.5)
            except sqlite3.Error:
                conn = sqlite3.connect(db_path, timeout=1.5)
            conn.row_factory = sqlite3.Row
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(canciones);").fetchall()}
            if {"youtube_id", "titulo"}.issubset(cols):
                has_local = "ruta_local" in cols
                has_url = "url_permanente" in cols
                has_dur = "duracion" in cols
                has_chan = "canal" in cols
                rows = conn.execute(
                    "SELECT * FROM canciones ORDER BY agregado_en DESC, id DESC;"
                ).fetchall()
                by_song_id = {}
                for r in rows:
                    vid = r["youtube_id"] or ""
                    local_path = r["ruta_local"] if has_local else None
                    resolved_local = None
                    if local_path and local_path.lower().endswith(exts):
                        try:
                            if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
                                resolved_local = local_path
                        except OSError:
                            pass
                    if not resolved_local and vid in offline_by_id:
                        resolved_local = offline_by_id[vid]

                    if resolved_local:
                        source = resolved_local
                        is_remote = False
                        seen_local_paths.add(os.path.realpath(resolved_local))
                    elif allow_urls and has_url and (r["url_permanente"] or "").startswith(("http://", "https://")):
                        source = r["url_permanente"]
                        is_remote = True
                    else:
                        continue

                    dur_ms = max(0, int((r["duracion"] if has_dur else 0) or 0)) * 1000
                    chan = r["canal"] if has_chan else ""
                    track = SongTrack(
                        source=source,
                        name=_format_freeplay_title(r["titulo"], chan),
                        duration_ms=dur_ms,
                        is_remote=is_remote,
                        origin="freeplay",
                    )
                    library.append(track)
                    by_song_id[r["id"]] = track

                pl_tables = {
                    r["name"]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table';"
                    ).fetchall()
                }
                if {"playlists", "playlist_canciones"}.issubset(pl_tables) and by_song_id:
                    pl_rows = conn.execute(
                        "SELECT id, nombre FROM playlists ORDER BY nombre COLLATE NOCASE ASC;"
                    ).fetchall()
                    rel_rows = conn.execute(
                        "SELECT playlist_id, cancion_id FROM playlist_canciones "
                        "ORDER BY playlist_id ASC, posicion ASC;"
                    ).fetchall()
                    pl_map = collections.defaultdict(list)
                    for rel in rel_rows:
                        tr = by_song_id.get(rel["cancion_id"])
                        if tr is not None:
                            pl_map[rel["playlist_id"]].append(tr)
                    for pl in pl_rows:
                        pl_tracks = pl_map.get(pl["id"], [])
                        if pl_tracks:
                            playlists.append((_clean_song_title(pl["nombre"]), pl_tracks))
        except (sqlite3.Error, OSError, ValueError, KeyError):
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    # Si hay archivos descargados en offline/ que no estaban en musica.db, incluirlos tambien
    for vid, path in offline_by_id.items():
        if os.path.realpath(path) not in seen_local_paths:
            library.append(SongTrack(path, _clean_song_title(vid), 0, False, "freeplay"))

    return detected, library, playlists


class MciBackend:
    """Reproductor nativo de Windows (winmm / MCI), sin dependencias."""
    exts = (".mp3", ".wav", ".wma", ".m4a")
    supports_urls = False
    ALIAS = "terminochi_song"

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._mci = ctypes.windll.winmm.mciSendStringW
        self._mci.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, wintypes.HANDLE]
        self._mci.restype = wintypes.DWORD
        self._buf = ctypes.create_unicode_buffer(128)
        self._open = False

    def _cmd(self, command):
        err = self._mci(command, self._buf, 127, None)
        return err, self._buf.value

    def load(self, path, duration_ms=0):
        self.unload()
        if path.startswith(("http://", "https://")) or not os.path.isfile(path):
            return False
        err, _ = self._cmd(f'open "{path}" type mpegvideo alias {self.ALIAS}')
        self._open = err == 0
        if self._open:
            self._cmd(f"set {self.ALIAS} time format milliseconds")
        return self._open

    def play(self):
        self._cmd(f"play {self.ALIAS}")

    def pause(self):
        self._cmd(f"pause {self.ALIAS}")

    def resume(self):
        err, _ = self._cmd(f"resume {self.ALIAS}")
        if err:
            self._cmd(f"play {self.ALIAS}")

    def unload(self):
        if self._open:
            self._cmd(f"close {self.ALIAS}")
            self._open = False

    def is_finished(self):
        if not self._open:
            return True
        err, mode = self._cmd(f"status {self.ALIAS} mode")
        return err != 0 or mode == "stopped"

    def last_failed(self):
        return False

    def progress(self):
        """(posicion_ms, duracion_ms) o None."""
        if not self._open:
            return None
        e1, pos = self._cmd(f"status {self.ALIAS} position")
        e2, length = self._cmd(f"status {self.ALIAS} length")
        if e1 or e2 or not pos.isdigit() or not length.isdigit():
            return None
        return int(pos), int(length)


class PygameBackend:
    """Linux / macOS si pygame esta instalado (pip install pygame)."""
    exts = (".mp3", ".ogg", ".wav", ".flac")
    supports_urls = False

    def __init__(self):
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame
        pygame.mixer.init()
        self._music = pygame.mixer.music
        self._length = 0

    def load(self, path, duration_ms=0):
        if path.startswith(("http://", "https://")):
            return False
        try:
            self._music.load(path)
            self._length = max(0, int(duration_ms or 0))
            return True
        except Exception:
            return False

    def play(self):
        self._music.play()

    def pause(self):
        self._music.pause()

    def resume(self):
        self._music.unpause()

    def unload(self):
        self._music.stop()

    def is_finished(self):
        return not self._music.get_busy()

    def last_failed(self):
        return False

    def progress(self):
        pos = self._music.get_pos()
        return (pos, self._length) if pos >= 0 else None


class ExternalPlayerBackend:
    """Linux / macOS sin instalar nada: usa un reproductor del sistema
    (mpv, ffplay, vlc, mpg123, pw-play, paplay o afplay) como proceso aparte."""
    import signal as _signal

    # (programa, argumentos, extensiones que soporta)
    PLAYERS = [
        ("mpv", ["--no-video", "--really-quiet", "--no-terminal"],
         (".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus", ".wma", ".webm")),
        ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"],
         (".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus", ".wma", ".webm")),
        ("cvlc", ["--play-and-exit", "--no-video", "-q"],
         (".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus", ".wma", ".webm")),
        ("afplay", [], (".mp3", ".wav", ".m4a", ".flac")),
        ("mpg123", ["-q"], (".mp3",)),
        ("pw-play", [], (".wav", ".ogg", ".flac")),
        ("paplay", [], (".wav", ".ogg", ".flac")),
    ]

    def __init__(self):
        for name, args, exts in self.PLAYERS:
            exe = shutil.which(name)
            if exe:
                self.player_name = name
                self.cmd = [exe] + args
                self.exts = exts
                break
        else:
            raise RuntimeError("no hay reproductor de audio")
        self._ffprobe = shutil.which("ffprobe")
        self._ytdlp = _find_ytdlp() if self.player_name == "mpv" else None
        self.supports_urls = bool(self.player_name == "mpv" and self._ytdlp)
        self._proc = None
        self._path = None
        self._is_url = False
        self._length = 0
        self._started = 0.0
        self._paused_at = None
        import atexit
        atexit.register(self.unload)

    def _duration(self, path):
        if not self._ffprobe:
            return 0
        try:
            out = subprocess.run(
                [self._ffprobe, "-v", "quiet", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", path],
                capture_output=True, text=True, timeout=3).stdout
            return int(float(out.strip()) * 1000)
        except (ValueError, OSError, subprocess.SubprocessError):
            return 0

    def load(self, path, duration_ms=0):
        self.unload()
        is_url = path.startswith(("http://", "https://"))
        if is_url:
            if not self.supports_urls:
                return False
            self._path = path
            self._is_url = True
            self._length = max(0, int(duration_ms or 0))
            return True
        if not os.path.isfile(path):
            return False
        self._path = path
        self._is_url = False
        self._length = int(duration_ms) if duration_ms and duration_ms > 0 else self._duration(path)
        return True

    def play(self):
        self.unload_proc()
        cmd = list(self.cmd)
        env = None
        if self.player_name == "mpv":
            if self._is_url and self._ytdlp:
                cmd += [
                    "--ytdl=yes",
                    "--ytdl-format=bestaudio/best",
                    f"--script-opts=ytdl_hook-ytdl_path={self._ytdlp}",
                ]
                env = os.environ.copy()
                yt_dir = os.path.dirname(self._ytdlp)
                env["PATH"] = yt_dir + os.pathsep + env.get("PATH", "")
            else:
                cmd.append("--ytdl=no")
        cmd.append(self._path)
        try:
            # sesion propia: Ctrl+C en el juego no mata la cancion a medias
            self._proc = subprocess.Popen(
                cmd, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            self._proc = None
        self._started = time.monotonic()
        self._paused_at = None

    def _signal_proc(self, sig):
        if self._proc and self._proc.poll() is None:
            try:
                os.killpg(self._proc.pid, sig)
            except OSError:
                try:
                    os.kill(self._proc.pid, sig)
                except OSError:
                    pass

    def pause(self):
        if self._paused_at is None:
            self._signal_proc(self._signal.SIGSTOP)
            self._paused_at = time.monotonic()

    def resume(self):
        if self._paused_at is not None:
            self._signal_proc(self._signal.SIGCONT)
            self._started += time.monotonic() - self._paused_at
            self._paused_at = None

    def unload_proc(self):
        if self._proc:
            self._signal_proc(self._signal.SIGCONT)
            self._signal_proc(self._signal.SIGTERM)
            try:
                self._proc.wait(timeout=1)
            except Exception:
                self._signal_proc(self._signal.SIGKILL)
            self._proc = None

    def unload(self):
        self.unload_proc()
        self._paused_at = None

    def is_finished(self):
        return self._proc is None or self._proc.poll() is not None

    def last_failed(self):
        return bool(self._proc is not None and self._proc.poll() not in (None, 0))

    def progress(self):
        if not self._proc:
            return None
        now = self._paused_at if self._paused_at is not None else time.monotonic()
        pos = int((now - self._started) * 1000)
        if self._length:
            pos = min(pos, self._length)
        return pos, self._length


def make_backend():
    if IS_WINDOWS:
        candidates = (MciBackend,)
    elif any(shutil.which(p) for p in ("mpv", "ffplay", "cvlc")):
        # Preferir reproductor completo del sistema (soporta .opus/.m4a y FreePlay)
        candidates = (ExternalPlayerBackend, PygameBackend)
    else:
        candidates = (PygameBackend, ExternalPlayerBackend)
    for backend in candidates:
        try:
            return backend()
        except Exception:
            pass
    return None


class MusicPlayer:
    def __init__(self):
        self.backend = make_backend()
        self.collections = []  # [(key, etiqueta, [SongTrack, ...]), ...]
        self.col_index = 0
        self._base_tracks = []
        self.tracks = []
        self.songs = []
        self.names = []  # nombres listos para mostrar, en el mismo orden que songs
        self.index = 0
        self.shuffle = False
        self.state = "stopped"  # stopped | playing | paused
        self.freeplay_detected = False
        self.freeplay_count = 0
        self.last_error = None
        self._skip_remote_until = 0.0
        self._next_check = 0.0
        self._progress = None
        self._next_progress = 0.0
        self.scan()

    def _sync_lists(self):
        self.songs = [t.source for t in self.tracks]
        self.names = [t.name for t in self.tracks]

    def scan(self):
        os.makedirs(MUSIC_DIR, exist_ok=True)
        exts = self.backend.exts if self.backend else (".mp3", ".wav", ".opus", ".m4a", ".ogg", ".flac")
        allow_urls = bool(self.backend and getattr(self.backend, "supports_urls", False))
        prev_col_key = self.collections[self.col_index][0] if self.collections else None
        current_src = self.tracks[self.index].source if self.tracks and 0 <= self.index < len(self.tracks) else None

        files = sorted((f for f in os.listdir(MUSIC_DIR) if f.lower().endswith(exts)), key=str.lower)
        local_tracks = [
            SongTrack(os.path.join(MUSIC_DIR, f), _clean_song_title(os.path.splitext(f)[0]), 0, False, "local")
            for f in files
        ]

        fp_detected, fp_tracks, fp_playlists = scan_freeplay(exts, allow_urls=allow_urls)
        self.freeplay_detected = fp_detected
        self.freeplay_count = len(fp_tracks)

        cols = []
        if fp_tracks and local_tracks:
            cols.append(("all", "FreePlay + music", fp_tracks + local_tracks))
            cols.append(("freeplay", "FreePlay", fp_tracks))
        elif fp_tracks:
            cols.append(("freeplay", "FreePlay", fp_tracks))

        if fp_tracks:
            fp_offline = [t for t in fp_tracks if not t.is_remote]
            if 0 < len(fp_offline) < len(fp_tracks):
                cols.append(("fp_offline", "FreePlay Offline", fp_offline))
            for pl_name, pl_tracks in fp_playlists:
                cols.append((f"pl:{pl_name}", f"FP · {pl_name}", pl_tracks))

        if local_tracks or not cols:
            cols.append(("local", "Carpeta music", local_tracks))

        self.collections = cols
        if prev_col_key:
            for idx, (k, _, _) in enumerate(cols):
                if k == prev_col_key:
                    self.col_index = idx
                    break
            else:
                self.col_index = 0
        else:
            self.col_index = 0

        new_base = list(self.collections[self.col_index][2])
        old_sources = [t.source for t in self._base_tracks]
        new_sources = [t.source for t in new_base]
        self._base_tracks = new_base

        if self.shuffle and self.tracks and set(old_sources) == set(new_sources):
            by_src = {t.source: t for t in new_base}
            self.tracks = [by_src[t.source] for t in self.tracks if t.source in by_src]
        elif self.shuffle and new_base:
            rest = list(new_base)
            random.shuffle(rest)
            self.tracks = rest
        else:
            self.tracks = list(new_base)

        self._sync_lists()
        if current_src in self.songs:
            self.index = self.songs.index(current_src)
        else:
            self.index = min(self.index, max(0, len(self.songs) - 1))

    def collection_label(self):
        return self.collections[self.col_index][1] if self.collections else "Carpeta music"

    def box_header(self):
        if not self.collections:
            return " ♪ Reproduciendo "
        key, label, _ = self.collections[self.col_index]
        if key == "local" and not self.freeplay_count:
            return " ♪ Reproduciendo "
        return f" ♪ {label} "

    def cycle_collection(self):
        if len(self.collections) <= 1:
            return self.collection_label()
        was_active = self.state in ("playing", "paused")
        self.col_index = (self.col_index + 1) % len(self.collections)
        self._base_tracks = list(self.collections[self.col_index][2])
        if self.shuffle and len(self._base_tracks) > 1:
            shuffled = list(self._base_tracks)
            random.shuffle(shuffled)
            self.tracks = shuffled
        else:
            self.tracks = list(self._base_tracks)
        self._sync_lists()
        self.index = 0
        if was_active and self.tracks:
            self.play_index(0, manual=True)
        elif not self.tracks and self.backend:
            self.backend.unload()
            self.state = "stopped"
        return self.collection_label()

    def toggle_shuffle(self):
        self.shuffle = not self.shuffle
        if not self._base_tracks:
            return self.shuffle
        cur = self.tracks[self.index] if self.tracks and 0 <= self.index < len(self.tracks) else None
        if self.shuffle and len(self._base_tracks) > 1:
            rest = [t for t in self._base_tracks if t != cur]
            random.shuffle(rest)
            self.tracks = ([cur] + rest) if cur else rest
            self.index = 0
        else:
            self.tracks = list(self._base_tracks)
            self.index = self.tracks.index(cur) if cur in self.tracks else 0
        self._sync_lists()
        return self.shuffle

    @property
    def playing(self):
        return self.state == "playing"

    def name(self):
        return self.names[self.index] if self.names else ""

    def play_index(self, i, step=1, manual=False):
        self.last_error = None
        if not self.backend or not self.tracks:
            return False
        if manual:
            self._skip_remote_until = 0.0
        skip_remote = time.monotonic() < self._skip_remote_until
        n = len(self.tracks)
        for k in range(n):
            j = (i + k * step) % n
            tr = self.tracks[j]
            if skip_remote and tr.is_remote:
                continue
            if self.backend.load(tr.source, tr.duration_ms):
                self.backend.play()
                self.index = j
                self.state = "playing"
                self._next_check = time.monotonic() + (2.0 if tr.is_remote else 1.0)
                self._next_progress = 0.0
                return True
        if skip_remote:
            self.last_error = "offline"
        self.state = "stopped"
        return False

    def toggle(self):
        if self.state == "playing":
            self.backend.pause()
            self.state = "paused"
        elif self.state == "paused":
            self.backend.resume()
            self.state = "playing"
        else:
            self.play_index(self.index, manual=True)

    def next(self, manual=False):
        self.play_index(self.index + 1, manual=manual)

    def prev(self, manual=False):
        self.play_index(self.index - 1, step=-1, manual=manual)

    def update(self, now):
        if self.state == "playing" and now >= self._next_check:
            self._next_check = now + 0.5
            if self.backend.is_finished():
                cur = self.tracks[self.index] if self.tracks and 0 <= self.index < len(self.tracks) else None
                if cur and cur.is_remote and self.backend.last_failed():
                    self._skip_remote_until = now + 90.0
                self.next(manual=False)

    def progress(self, now):
        if self.state == "stopped" or not self.backend:
            return None
        if now >= self._next_progress:
            self._next_progress = now + 0.5
            self._progress = self.backend.progress()
        return self._progress

    def close(self):
        if self.backend:
            self.backend.unload()


# --------------------------------------------------------------------------
# Guardado, necesidades reales, notificaciones y segundo plano
# --------------------------------------------------------------------------

SUN_WARN_SECONDS = 900.0         # 15 min seguidos al sol en el jardin
LONELY_SECONDS = 1200.0          # 20 min sin interactuar
MIN_NOTIF_INTERVAL = 600.0       # minimo 10 min entre notificaciones normales
STUBBORN_NOTIF_INTERVAL = 30.0   # cada 30 s cuando tiene terquedad
DAEMON_TICK_SECONDS = 15.0

FOOD_DURATION = 7200.0           # ~2h para pasar de 100% a 0% de comida
STARVE_LEAVE_SECONDS = 10800.0   # 3h sin comer -> se va de casa y no regresa
HAPPY_DURATION = 7200.0          # ~2h de felicidad
ENERGY_RESTED_DURATION = 14400.0 # hasta 4h de energia si ha dormido bien
ENERGY_SLEEPY_DURATION = 7200.0  # ~2h si lleva mucho tiempo sin dormir
AWAKE_SLEEPY_SECONDS = 7200.0    # 2h despierto sin descansar
STUBBORN_START_SECONDS = 60.0    # 1 min con la barra de felicidad vacia -> terquedad
MAX_STOCKED_FRUITS = 5

FRUITS = [f for f in FOODS if f[1] == "fruta"]
FOOD_BY_NAME = {f[0]: f for f in FOODS}

NEEDS_NOTIFS = {
    "hungry": [
        "estoy hambrient@ 🥺 ¿me das una frutita?",
        "mi pancita hace ruiditos... ¡tengo hambre! 🍎",
        "¿tendrás una manzanita por ahí? estoy hambrient@ 🍌",
        "¡hora de comer! ya me rugió la panza...",
        "tengo mucha hambre, ¿comemos algo rico?",
    ],
    "tired": [
        "tengo mucho sueñito... ¿me llevas a la habitación a descansar? 💤",
        "mis patitas ya están cansadas, quiero ir a mi camita...",
        "*bosteza* necesito una siestecita en la habitación 😴",
        "estoy muy cansadit@... llévame a descansar un ratito",
    ],
    "sun": [
        "hace mucho sol, dejame entrar ☀️",
        "uff, qué calor hace aquí afuera... ¿vamos a la habitación?",
        "ya tomé mucho solcito, ¡quiero entrar a descansar! 🌤️",
        "el sol está muy fuerte... ¡déjame entrar a la sombrita!",
    ],
    "lonely": [
        "te extrañoo 💕 ¿me haces unos cariñitos?",
        "me siento solit@ aquí... ¡pásate a saludarme! 🥺",
        "¿sigues ahí? te estoy esperando con muchas ganas 💖",
        "hola... solo pasaba a decirte que te extrañoo mucho",
        "me siento un poquito solit@... ¿me das un abracito?",
    ],
    "play": [
        "ven a jugar conmigo con la pelota ⚽",
        "estoy aburridit@... ¡ven a jugar un ratito!",
        "¡boing, boing! quiero jugar a la pelota contigo 🐾",
        "¿hacemos una pausita? ¡ven a jugar conmigo!",
    ],
    "music": [
        "pon me algo de musica para bailar 🎵",
        "tengo ganas de bailar... ¡ponme una canción! 🎶",
        "¿y si ponemos algo de música? quiero bailar un ratito",
        "ponme algo de música, prometo hacer mis mejores pasos ♫",
    ],
    "boot": [
        "¡qué alegría verte encender la PC! te extrañoo 💕",
        "¡hola! ya desperté contigo, pásate a saludarme 🐾",
        "¡buenos días! aquí estoy esperándote en tu terminal ✨",
    ],
    "stubborn_play": [
        "¡oye! ¡ven a jugar conmigo yaaa! 😤",
        "¡no me ignores! juega conmigo con la pelota ⚽",
        "¡hmph! sigo esperando... ¡ven a jugar conmigo! 😒",
        "¡juega conmigo, juega conmigo, juega conmigo! 🐾",
        "estoy muy terco hoy... ¡solo se me quita si juegas conmigo!",
    ],
    "stubborn_idle": [
        "¡hmph! no necesito nada pero igual ven a jugar conmigo 😤",
        "ya comí y todo, pero ¡hazme caso! 😒",
        "¿qué haces? ¡ven a verme aunque esté bien! 🐾",
        "¡oye! ponme atención o te seguiré avisando cada 30 segundos 😤",
    ],
}

STUBBORN_MUSIC_PHRASES = [
    "¡Hmph! A {n} no le gusta «{song}»... ¡cambia de canción!",
    "¡Qué música más aburrida! {n} quiere que pongas otra.",
    "{n} se cruza de patitas: «¡cambia «{song}», no quiero bailar esa!»",
]


def clamp(v):
    return max(0.0, min(100.0, v))


def apply_needs_tick(s, dt, is_music_playing=False):
    """Avanza hambre, sueno, felicidad, plato y terquedad. Devuelve fruta comida o None."""
    if dt <= 0:
        return None
    ate_fruit = None
    if s.get("mode") == "needs":
        # Al escuchar musica el desgaste es muy suave para poder usar Terminochi
        # como reproductor de fondo mientras haces tus cosas sin atenderlo a cada rato.
        hunger_factor = 0.35 if is_music_playing else 1.0
        s["food"] -= dt * (100.0 / FOOD_DURATION) * hunger_factor

        # Energia y sueno: hasta 4h si descanso; ~2h si lleva >=2h sin dormir
        if s["place"] == "jardin":
            pace = 0.25 if is_music_playing else 1.0
            s["sun_seconds"] = s.get("sun_seconds", 0.0) + dt * pace
            s["awake_seconds"] = s.get("awake_seconds", 0.0) + dt * pace
            dur = ENERGY_SLEEPY_DURATION if s["awake_seconds"] >= AWAKE_SLEEPY_SECONDS else ENERGY_RESTED_DURATION
            s["energy"] -= dt * (100.0 / dur) * (0.45 if is_music_playing else 1.0)
            sun_penalty = 1.5 if s["sun_seconds"] >= SUN_WARN_SECONDS else 0.0
            sad = dt * (100.0 / HAPPY_DURATION) + (dt / 120.0 * sun_penalty)
        else:
            s["sun_seconds"] = 0.0
            s["energy"] += dt / (32.0 if is_music_playing else 24.0)  # sigue descansando en la habitacion
            s["awake_seconds"] = max(0.0, s.get("awake_seconds", 0.0) - dt * (4.0 if is_music_playing else 6.0))
            sad = dt * (100.0 / (HAPPY_DURATION * 1.2))

        if s["food"] < 25:
            sad += dt / 90.0
        if s["energy"] < 20 and s["place"] == "jardin":
            sad += dt / 100.0
        if is_music_playing:
            s["happiness"] += dt / 3.0
        s["happiness"] -= sad

        for k in ("food", "happiness", "energy"):
            s[k] = clamp(s[k])

        # Si le dejaron frutas en el plato, come una automaticamente cuando tiene hambre
        stocked = s.get("stocked_food") or []
        if s["food"] <= 35.0 and stocked:
            fruit_name = stocked.pop(0)
            info = FOOD_BY_NAME.get(fruit_name)
            gain = info[3] if info else 10
            s["food"] = clamp(s["food"] + gain)
            s["happiness"] = clamp(s["happiness"] + (10 if fruit_name == s.get("favorite") else 4))
            s["starving_seconds"] = 0.0
            ate_fruit = fruit_name

        # 3 horas con comida en 0% -> se va de la casa para no volver (pausado mientras suena musica)
        if s["food"] <= 0.0:
            if not is_music_playing:
                s["starving_seconds"] = s.get("starving_seconds", 0.0) + dt
                if s["starving_seconds"] >= STARVE_LEAVE_SECONDS:
                    s["left_home"] = True
        else:
            s["starving_seconds"] = 0.0

        # Terquedad (estadistica secreta): empieza tras 1 minuto con felicidad vacia (0%)
        if s["happiness"] <= 0.0:
            s["empty_happy_seconds"] = s.get("empty_happy_seconds", 0.0) + dt
            if s["empty_happy_seconds"] >= STUBBORN_START_SECONDS:
                s["stubbornness"] = clamp(s.get("stubbornness", 0.0) + dt / 12.0)
        else:
            s["empty_happy_seconds"] = 0.0
            if (s["place"] == "jardin" or is_music_playing) and s["happiness"] > 85.0 and s.get("stubbornness", 0.0) > 0.0:
                s["stubbornness"] = max(0.0, s["stubbornness"] - dt / (6.0 if is_music_playing else 4.0))
    else:
        s["food"] -= dt / (120.0 if is_music_playing else 8.0)
        sad = dt / 10 * (2 if s["food"] < 25 else 1)
        if s["place"] == "jardin":
            sad -= dt / 30
            s["energy"] -= dt / (150.0 if is_music_playing else 12.0)
        else:
            s["energy"] += dt / (12.0 if is_music_playing else 5.0)
        if is_music_playing:
            s["happiness"] += dt / 3
        s["happiness"] -= sad
        for k in ("food", "happiness", "energy"):
            s[k] = clamp(s[k])
    return ate_fruit


def pick_notification(s, now_epoch, startup=False):
    """Elige una notificacion tierna segun el estado actual, o None."""
    if s.get("mode") != "needs" or s.get("left_home"):
        return None
    stubborn = float(s.get("stubbornness", 0.0))
    last_notif = float(s.get("last_notif", 0.0))
    interval = STUBBORN_NOTIF_INTERVAL if stubborn > 0.0 else MIN_NOTIF_INTERVAL
    if not startup and now_epoch - last_notif < interval:
        return None

    candidates = []
    if stubborn > 0.0 and s["happiness"] <= 0.0:
        candidates.append("stubborn_play")
    if s["food"] < 40:
        candidates.append("hungry")
    if s["place"] == "jardin" and s.get("sun_seconds", 0.0) >= SUN_WARN_SECONDS:
        candidates.append("sun")
    if (s["energy"] < 35 or s.get("awake_seconds", 0.0) >= AWAKE_SLEEPY_SECONDS) and s["place"] == "jardin":
        candidates.append("tired")

    idle = now_epoch - float(s.get("last_interaction", now_epoch))
    if s["happiness"] < 55 or idle >= LONELY_SECONDS:
        candidates.append("lonely")
    if s["energy"] >= 25 and s["food"] >= 15 and (s["happiness"] < 65 or idle >= 900.0):
        candidates.append("play")
    if idle >= 1500.0 or s["happiness"] < 70:
        candidates.append("music")

    if stubborn > 0.0:
        if "stubborn_play" not in candidates:
            candidates.append("stubborn_play")
        if len(candidates) <= 1:
            candidates.append("stubborn_idle")

    if not candidates and startup:
        candidates.append("boot")
    if not candidates:
        return None

    last_kind = s.get("last_notif_kind", "")
    if len(candidates) > 1 and candidates[0] == last_kind:
        kind = candidates[1]
    else:
        kind = candidates[0]
    msg = random.choice(NEEDS_NOTIFS[kind])
    species_label = PETS[s["species"]]["label"].lower()
    title = f"{s['name']} (tu {species_label} de Terminochi)"
    return kind, title, msg


def needs_greeting(s):
    """Mensaje inicial tierno al abrir el juego en modo 'Con necesidades'."""
    n = s["name"]
    if s["food"] < 30:
        return f"¡Hola! {n} está muy hambrient@ y te estaba esperando para comer."
    if s["place"] == "jardin" and s.get("sun_seconds", 0.0) >= SUN_WARN_SECONDS:
        return f"¡Uf! {n} lleva mucho rato al sol. Dice: «¡hace mucho sol, déjame entrar!»"
    if s["energy"] < 30 and s["place"] == "jardin":
        return f"{n} tiene mucho sueñito... llévalo a la habitación para que descanse."
    if s["happiness"] < 40:
        return f"¡{n} te extrañaba mucho! Dale cariñitos o jueguen con la pelota."
    return f"¡Hola de nuevo, {n}! Qué alegría verte por aquí."


def _win_no_window_flags():
    if not IS_WINDOWS:
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def send_notification(title, body):
    """Envia una notificacion de escritorio nativa (Windows, Linux o macOS)."""
    try:
        if IS_WINDOWS:
            env = os.environ.copy()
            env["TERMINOCHI_NOTIF_TITLE"] = title
            env["TERMINOCHI_NOTIF_BODY"] = body
            ps_script = (
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                "$t = $env:TERMINOCHI_NOTIF_TITLE; "
                "$b = $env:TERMINOCHI_NOTIF_BODY; "
                "try { "
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
                "$et = [System.Security.SecurityElement]::Escape($t); "
                "$eb = [System.Security.SecurityElement]::Escape($b); "
                "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
                "$xml.LoadXml('<toast><visual><binding template=\"ToastText02\"><text id=\"1\">' + $et + '</text><text id=\"2\">' + $eb + '</text></binding></visual></toast>'); "
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
                "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast) "
                "} catch { "
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                "$n.Visible = $true; "
                "$n.ShowBalloonTip(7000, $t, $b, [System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Seconds 2; $n.Dispose() "
                "}"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_win_no_window_flags(), timeout=12,
            )
            return True
        if IS_MAC:
            osa = f'display notification {json.dumps(body)} with title {json.dumps(title)}'
            subprocess.run(["osascript", "-e", osa], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
            return True
        if shutil.which("notify-send"):
            subprocess.run(
                ["notify-send", "-a", "Terminochi", title, body],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
            )
            return True
        if shutil.which("gdbus"):
            subprocess.run(
                [
                    "gdbus", "call", "--session",
                    "--dest", "org.freedesktop.Notifications",
                    "--object-path", "/org/freedesktop/Notifications",
                    "--method", "org.freedesktop.Notifications.Notify",
                    "Terminochi", "0", "", title, body, "[]", "{}", "8000",
                ],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
            )
            return True
        if shutil.which("zenity"):
            subprocess.run(
                ["zenity", "--notification", f"--text={title}: {body}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
            )
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def _daemon_python():
    exe = sys.executable
    if IS_WINDOWS:
        pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(pw):
            return pw
    return exe


def _autostart_paths():
    if IS_MAC:
        return os.path.expanduser("~/Library/LaunchAgents/com.terminochi.daemon.plist")
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(cfg, "autostart", "terminochi.desktop")


def install_autostart():
    """Registra el demonio de Terminochi para iniciarse al encender la PC."""
    py = _daemon_python()
    script = os.path.abspath(__file__)
    try:
        if IS_WINDOWS:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "Terminochi", 0, winreg.REG_SZ, f'"{py}" "{script}" --daemon')
            return True
        if IS_MAC:
            plist = _autostart_paths()
            os.makedirs(os.path.dirname(plist), exist_ok=True)
            content = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                '<plist version="1.0"><dict>\n'
                '  <key>Label</key><string>com.terminochi.daemon</string>\n'
                '  <key>ProgramArguments</key><array>\n'
                f'    <string>{py}</string><string>{script}</string><string>--daemon</string>\n'
                '  </array>\n'
                '  <key>RunAtLoad</key><true/>\n'
                '</dict></plist>\n'
            )
            with open(plist, "w", encoding="utf-8") as f:
                f.write(content)
            return True
        desktop = _autostart_paths()
        os.makedirs(os.path.dirname(desktop), exist_ok=True)
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Terminochi\n"
            "Comment=Tu mascota virtual con necesidades reales en segundo plano\n"
            f'Exec="{py}" "{script}" --daemon\n'
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        with open(desktop, "w", encoding="utf-8") as f:
            f.write(content)
        return True
    except OSError:
        return False


def uninstall_autostart():
    """Elimina el inicio automatico del demonio al encender la PC."""
    try:
        if IS_WINDOWS:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, "Terminochi")
                except FileNotFoundError:
                    pass
            return True
        path = _autostart_paths()
        if os.path.exists(path):
            os.remove(path)
        return True
    except OSError:
        return False


def is_pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if IS_WINDOWS:
        try:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_lock_pid(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return int(data.get("pid", 0))
    except (OSError, ValueError, TypeError):
        return 0


def is_lock_active(path):
    pid = _read_lock_pid(path)
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if is_pid_alive(pid):
        return True
    remove_lock(path)
    return False


def acquire_lock(path):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "ts": time.time()}, f)
    except OSError:
        pass


def remove_lock(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def ensure_daemon_running():
    """Lanza el proceso en segundo plano si la partida es 'needs' y no esta corriendo."""
    if is_lock_active(DAEMON_LOCK_FILE):
        return
    cmd = [_daemon_python(), os.path.abspath(__file__), "--daemon"]
    try:
        if IS_WINDOWS:
            flags = (_win_no_window_flags()
                     | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
            subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True,
            )
        else:
            subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
            )
    except OSError:
        pass


def stop_daemon():
    """Detiene el proceso en segundo plano si esta activo."""
    pid = _read_lock_pid(DAEMON_LOCK_FILE)
    if pid and pid != os.getpid() and is_pid_alive(pid):
        try:
            if IS_WINDOWS:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=_win_no_window_flags(), timeout=5,
                )
            else:
                import signal
                os.kill(pid, signal.SIGTERM)
        except (OSError, subprocess.SubprocessError):
            pass
    remove_lock(DAEMON_LOCK_FILE)


def run_daemon():
    """Bucle silencioso en segundo plano para el modo 'Con necesidades'."""
    if is_lock_active(DAEMON_LOCK_FILE):
        return 0
    save = load_save()
    if not save or save.get("mode") != "needs":
        return 0

    acquire_lock(DAEMON_LOCK_FILE)
    try:
        if save.get("left_home"):
            uninstall_autostart()
            return 0
        # Espera unos segundos al arranque de sesion antes de mandar el saludo inicial
        startup_pending = (time.time() - float(save.get("last_seen", 0.0))) > 600.0
        boot_wait_until = time.monotonic() + 30.0
        last_tick = time.monotonic()
        last_save = last_tick
        was_ui_open = False

        while True:
            if is_lock_active(UI_LOCK_FILE):
                was_ui_open = True
                time.sleep(3.0)
                last_tick = time.monotonic()
                continue

            if was_ui_open:
                was_ui_open = False
                startup_pending = False
                save = load_save()
                if not save or save.get("mode") != "needs" or save.get("left_home"):
                    break
                last_tick = time.monotonic()

            time.sleep(DAEMON_TICK_SECONDS)
            if is_lock_active(UI_LOCK_FILE):
                was_ui_open = True
                continue

            fresh = load_save()
            if not fresh or fresh.get("mode") != "needs" or fresh.get("left_home"):
                break
            # Si la partida fue modificada externamente desde otro sitio, recarga
            if float(fresh.get("last_seen", 0.0)) > float(save.get("last_seen", 0.0)) + 1.0:
                save = fresh

            now_mono = time.monotonic()
            now_epoch = time.time()
            dt = min(120.0, max(0.0, now_mono - last_tick))
            last_tick = now_mono

            ate_fruit = apply_needs_tick(save, dt, is_music_playing=False)
            save["play_seconds"] += dt

            if save.get("left_home"):
                species_label = PETS[save["species"]]["label"].lower()
                send_notification(
                    f"{save['name']} (tu {species_label} de Terminochi)",
                    f"Me fui de casa porque pasé 3 horas sin comer... cuida mucho a tu próxima mascota 💔",
                )
                write_save(save)
                uninstall_autostart()
                break

            if ate_fruit:
                rem = len(save.get("stocked_food") or [])
                species_label = PETS[save["species"]]["label"].lower()
                send_notification(
                    f"{save['name']} (tu {species_label} de Terminochi)",
                    f"¡Ñam! Me comí la {ate_fruit.lower()} que me dejaste (quedan {rem} frutas) 🍎",
                )
                save["last_notif"] = now_epoch
                save["last_notif_kind"] = "ate_stocked"
                write_save(save)
                last_save = now_mono
                continue

            startup_ready = startup_pending and now_mono >= boot_wait_until
            notif = pick_notification(save, now_epoch, startup=startup_ready)
            if notif:
                kind, title, body = notif
                if send_notification(title, body):
                    save["last_notif"] = now_epoch
                    save["last_notif_kind"] = kind
                    startup_pending = False
                    write_save(save)
                    last_save = now_mono
            elif startup_ready:
                startup_pending = False

            if now_mono - last_save >= 60.0:
                write_save(save)
                last_save = now_mono
    except KeyboardInterrupt:
        pass
    finally:
        if save and save.get("mode") == "needs" and not is_lock_active(UI_LOCK_FILE):
            try:
                write_save(save)
            except OSError:
                pass
        remove_lock(DAEMON_LOCK_FILE)
    return 0


def load_save():
    try:
        with open(SAVE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("species") in PETS and data.get("name"):
            data.setdefault("place", "jardin")
            data.setdefault("mode", "relax")
            if data["mode"] not in ("relax", "needs"):
                data["mode"] = "relax"
            for key in ("food", "happiness", "energy"):
                data[key] = float(data.get(key, 70))
            for key in ("play_seconds", "sun_seconds", "starving_seconds",
                        "awake_seconds", "empty_happy_seconds", "stubbornness",
                        "ball_play_seconds"):
                data[key] = float(data.get(key, 0.0))
            stocked = data.get("stocked_food", [])
            if not isinstance(stocked, list):
                stocked = []
            data["stocked_food"] = [
                f for f in stocked
                if isinstance(f, str) and f in FOOD_BY_NAME and FOOD_BY_NAME[f][1] == "fruta"
            ][:MAX_STOCKED_FRUITS]
            data["left_home"] = bool(data.get("left_home", False))
            now_epoch = time.time()
            data.setdefault("last_interaction", now_epoch)
            data.setdefault("last_seen", now_epoch)
            data.setdefault("last_notif", 0.0)
            data.setdefault("last_notif_kind", "")
            data.setdefault("favorite", random.choice([f[0] for f in FOODS if f[1] == "fruta"]))
            data.setdefault("hated", random.choice([f[0] for f in FOODS if f[1] == "verdura"]))
            hs = data.get("high_scores")
            if not isinstance(hs, dict):
                hs = {}
            data["high_scores"] = {
                "snake": int(hs.get("snake", 0) or 0),
                "snake_len": int(hs.get("snake_len", 3) or 3),
                "pong": int(hs.get("pong", 0) or 0),
                "pong_coop": int(hs.get("pong_coop", 0) or 0),
                "breakout": int(hs.get("breakout", 0) or 0),
                "invaders": int(hs.get("invaders", 0) or 0),
            }
            return data
    except (OSError, ValueError, TypeError):
        pass
    return None


def write_save(data):
    data["last_seen"] = time.time()
    out = {k: round(v, 2) if isinstance(v, float) else v for k, v in data.items()}
    tmp = SAVE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SAVE_FILE)


def new_save(species, name, mode="relax"):
    now_epoch = time.time()
    return {
        "species": species,
        "name": name,
        "mode": mode,
        "place": "jardin",
        "food": 70.0,
        "happiness": 80.0,
        "energy": 80.0,
        "play_seconds": 0.0,
        "sun_seconds": 0.0,
        "starving_seconds": 0.0,
        "awake_seconds": 0.0,
        "empty_happy_seconds": 0.0,
        "stubbornness": 0.0,
        "ball_play_seconds": 0.0,
        "stocked_food": [],
        "left_home": False,
        "last_interaction": now_epoch,
        "last_seen": now_epoch,
        "last_notif": 0.0,
        "last_notif_kind": "",
        "favorite": random.choice([f[0] for f in FOODS if f[1] == "fruta"]),
        "hated": random.choice([f[0] for f in FOODS if f[1] == "verdura"]),
        "high_scores": {
            "snake": 0,
            "snake_len": 3,
            "pong": 0,
            "pong_coop": 0,
            "breakout": 0,
            "invaders": 0,
        },
        "created": time.strftime("%Y-%m-%d %H:%M"),
    }


# --------------------------------------------------------------------------
# Pantallas de inicio: elegir mascota y nombre
# --------------------------------------------------------------------------

def title_lines():
    lines = [""]
    indent = " " * ((SCENE_W + 2 - len(TITLE[0])) // 2)
    for i, row in enumerate(TITLE):
        lines.append(indent + fg([219, 213, 177, 141][i]) + BOLD + row + RESET)
    return lines


def idle_sprite(species, eyes, now, cheeks=" "):
    pet = PETS[species]
    if now % 3 < 0.2:
        eyes = "-"
    lines, _ = compose_sprite(species, "stand", eyes, eyes, pet["mouth"], cheeks, int(now * 2) % 2)
    return lines


def choose_species(keys):
    sel = 0
    col_w = 34
    while True:
        now = time.monotonic()
        lines = title_lines()
        lines += ["", "   " + COL["text"] + "¡Bienvenido! Elige a tu mascota bebé:" + RESET, ""]
        sprites = []
        for i, key in enumerate(PET_ORDER):
            spr = idle_sprite(key, "^" if i == sel else "o", now + i, "*" if i == sel else " ")
            sprites.append([""] * (10 - len(spr)) + list(spr))
        for row in range(10):
            line = ""
            for i, key in enumerate(PET_ORDER):
                color = fg(PETS[key]["color"]) + BOLD if i == sel else COL["dim"]
                cell = (" " * 9 + sprites[i][row]).ljust(col_w)
                if i == sel:
                    cell = cell.replace("*", COL["blush"] + "*" + color)
                line += color + cell + RESET
            lines.append(line)
        lines.append("")
        label_line = ""
        for i, key in enumerate(PET_ORDER):
            label = PETS[key]["label"]
            if i == sel:
                text = f" ▶ {label} ◀ "
                label_line += " " * 9 + INVERSE + fg(PETS[key]["color"]) + text + RESET + " " * (col_w - 9 - len(text))
            else:
                label_line += COL["dim"] + (" " * 12 + label).ljust(col_w) + RESET
        lines.append(label_line)
        lines += ["", "   " + COL["dim"] + "←/→ elegir   ·   Enter confirmar" + RESET]
        draw(lines)

        key = keys.get_key(0.1)
        if key == "LEFT":
            sel = (sel - 1) % len(PET_ORDER)
        elif key == "RIGHT":
            sel = (sel + 1) % len(PET_ORDER)
        elif key == "ENTER":
            return PET_ORDER[sel]


def choose_name(keys, species):
    name = ""
    pet = PETS[species]
    while True:
        now = time.monotonic()
        lines = title_lines()
        lines += ["", "   " + COL["text"] + f"¿Cómo se llamará tu {pet['label'].lower()}?" + RESET, ""]
        for row in idle_sprite(species, "^", now):
            lines.append(" " * 12 + fg(pet["color"]) + BOLD + row + RESET)
        cursor = "_" if now % 1 < 0.5 else " "
        lines += ["", "   Nombre: " + INVERSE + f" {name}{cursor}".ljust(14) + RESET, ""]
        lines.append("   " + COL["dim"] + "Escribe el nombre y presiona Enter   ·   Esc para volver" + RESET)
        draw(lines)

        key = keys.get_key(0.1)
        if key == "ENTER" and name.strip():
            return name.strip()
        if key == "ESC":
            return None
        if key == "BACKSPACE":
            name = name[:-1]
        elif key and len(key) == 1 and key.isprintable() and len(name) < 12:
            name += key


MODE_OPTIONS = [
    (
        "relax",
        "Modo tranquilo",
        [
            "Solo vive mientras juegas.",
            "Sin segundo plano ni avisos.",
            "Ideal para pasar el rato.",
        ],
    ),
    (
        "needs",
        "Con necesidades",
        [
            "Hambre, juego y descanso real.",
            "Vive en segundo plano al encender",
            "tu PC y manda notificaciones.",
        ],
    ),
]


def choose_mode(keys, species, name):
    sel = 0
    pet = PETS[species]
    card_w = 40
    while True:
        now = time.monotonic()
        lines = title_lines()
        lines += ["", "   " + COL["text"] + f"Elige cómo quieres cuidar a {name} ({pet['label'].lower()}):" + RESET, ""]
        spr = idle_sprite(species, "^", now, "*")
        for row in spr:
            lines.append(" " * ((SCENE_W - 14) // 2) + fg(pet["color"]) + BOLD + row + RESET)
        lines.append("")

        cards = []
        for i, (_, label, desc) in enumerate(MODE_OPTIONS):
            active = i == sel
            bcol = fg(219) + BOLD if active else COL["dim"]
            tcol = fg(156) + BOLD if active else COL["text"]
            title_txt = f" ▸ {label} ◂ " if active else f"   {label}   "
            top = bcol + "┌" + "─" * (card_w - 2) + "┐" + RESET
            head = bcol + "│" + RESET + pad(" " + tcol + title_txt + RESET, card_w - 2) + bcol + "│" + RESET
            sep = bcol + "├" + "─" * (card_w - 2) + "┤" + RESET
            body = [
                bcol + "│" + RESET + pad(" " + (COL["text"] if active else COL["dim"]) + d + RESET, card_w - 2) + bcol + "│" + RESET
                for d in desc
            ]
            bot = bcol + "└" + "─" * (card_w - 2) + "┘" + RESET
            cards.append([top, head, sep] + body + [bot])

        gap = " " * 6
        indent = " " * ((SCENE_W + 2 - (card_w * 2 + len(gap))) // 2)
        for r in range(len(cards[0])):
            lines.append(indent + cards[0][r] + gap + cards[1][r])

        lines += ["", "   " + COL["dim"] + "←/→ elegir modo   ·   Enter confirmar   ·   Esc volver" + RESET]
        draw(lines)

        key = keys.get_key(0.1)
        if key in ("LEFT", "RIGHT", "UP", "DOWN"):
            sel = 1 - sel
        elif key == "ENTER":
            return MODE_OPTIONS[sel][0]
        elif key == "ESC":
            return None


def show_left_home(keys, save):
    species = save["species"]
    pet = PETS[species]
    while True:
        now = time.monotonic()
        lines = title_lines()
        lines += ["", "   " + fg(203) + BOLD + f"{save['name']} se fue de casa..." + RESET, ""]
        for row in idle_sprite(species, ".", now, " "):
            lines.append(" " * 12 + COL["dim"] + row + RESET)
        lines += [
            "",
            "   " + COL["text"] + f"Tu {pet['label'].lower()} pasó más de 3 horas sin comer y se marchó para no volver." + RESET,
            "   " + COL["dim"] + "Recuerda dejarle hasta 5 frutas en su plato si vas a dejar la PC encendida." + RESET,
            "",
            "   " + fg(219) + "Presiona Enter para iniciar una nueva partida..." + RESET,
        ]
        draw(lines)
        key = keys.get_key(0.1)
        if key == "ENTER":
            return


# --------------------------------------------------------------------------
# Consola retro: lista de juegos y Snake responsivo
# --------------------------------------------------------------------------

ARCADE_GAMES = [
    {
        "id": "snake",
        "title": "Snake",
        "subtitle": "La Serpiente Tragona",
        "tag": "Arcade · Clásico",
        "color": 82,
        "desc": (
            "Guía a la serpiente por la pantalla para comer frutas deliciosas "
            "y crecer sin chocar contra los bordes ni tu propia cola. "
            "¡La fruta favorita de tu mascota otorga doble puntaje!"
        ),
        "controls": "Flechas/WASD: mover · P: pausa · Esc: volver",
    },
    {
        "id": "pong",
        "title": "Pong Neón",
        "subtitle": "vs Mascota o 2J Local",
        "tag": "Deportes · 1-2 Jugadores",
        "color": 51,
        "desc": (
            "¡Juega un duelo a 7 puntos contra tu mascota, o haz equipo en modo "
            "Cooperativo Local (y Duelo 2J) en el mismo teclado sumando rachas y gemas estelares!"
        ),
        "controls": "J1: W/S · J2: ↑/↓ · M: modo · P: pausa · Esc: volver",
    },
    {
        "id": "breakout",
        "title": "Breakout / Arkanoid",
        "subtitle": "Muro Arcoíris y Cápsulas",
        "tag": "Acción · Rompebloques",
        "color": 214,
        "desc": (
            "Destruye filas de ladrillos neón con tu nave Vaus y atrapa cápsulas "
            "de colores que caen: Expandir [E], Multibola x3 [M], Vida extra [V] y Bono [B]."
        ),
        "controls": "←/→ o A/D: mover · Espacio/↑: lanzar · P: pausa · Esc: volver",
    },
    {
        "id": "invaders",
        "title": "Space Invaders",
        "subtitle": "Defensa Galáctica Neón",
        "tag": "Disparos · Galáctico",
        "color": 201,
        "desc": (
            "Defiende la galaxia de escuadrones alienígenas de colores, protégete tras "
            "los escudos de energía esmeralda y derriba el OVNI misterioso para ganar bonos."
        ),
        "controls": "←/→ o A/D: nave · Espacio/↑/W: láser · P: pausa · Esc: volver",
    },
]

SNAKE_DIRS = {
    "UP": (0, -1), "w": (0, -1), "W": (0, -1),
    "DOWN": (0, 1), "s": (0, 1), "S": (0, 1),
    "LEFT": (-1, 0), "a": (-1, 0), "A": (-1, 0),
    "RIGHT": (1, 0), "d": (1, 0), "D": (1, 0),
}
SNAKE_EYES = {(1, 0): " :", (-1, 0): ": ", (0, -1): "''", (0, 1): ".."}


class SnakeGame:
    """Juego clasico de Snake totalmente responsivo al tamano de la terminal y al teclado."""

    MIN_TERM_W = 32
    MIN_TERM_H = 13

    def __init__(self, host_game):
        self.host = host_game
        self.keys = host_game.keys
        self.save = host_game.save
        self.pet = host_game.pet
        self.term_size = None
        self.board_w = 24
        self.board_h = 16
        init_size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        _, bw, bh, _ = self.compute_layout(init_size.columns, init_size.lines)
        self.board_w, self.board_h = bw, bh
        self.best_session_score = 0
        self.any_new_record = False
        self.played_rounds = 0
        self.reset_round()

    def compute_layout(self, cols, rows):
        too_small = cols < self.MIN_TERM_W or rows < self.MIN_TERM_H
        if too_small:
            return True, self.board_w, self.board_h, False
        side_panel = cols >= 76 and rows >= 18
        if side_panel:
            side_w = 28
            avail_px = cols - side_w - 6
            bw = max(12, min(44, avail_px // 2))
            bh = max(10, min(28, rows - 5))
        else:
            bw = max(8, min(42, (cols - 4) // 2))
            bh = max(6, min(28, rows - 5))
        return False, bw, bh, side_panel

    def reset_round(self):
        cx = max(3, self.board_w // 2)
        cy = self.board_h // 2
        self.snake = collections.deque([(cx, cy), (cx - 1, cy), (cx - 2, cy)])
        self.direction = (1, 0)
        self.turn_queue = collections.deque(maxlen=2)
        self.pending_growth = 0
        self.score = 0
        self.fruits_eaten = 0
        self.paused = False
        self.game_over = False
        self.won = False
        self.new_record = False
        self.last_eat_msg = ""
        self.last_eat_color = 46
        self.eat_flash_until = 0.0
        self.fruit = FRUITS[0]
        self.fruit_pos = (0, 0)
        self.spawn_fruit()
        self.next_step = time.monotonic() + 0.25
        self.played_rounds += 1

    def adapt_board(self, new_w, new_h):
        if (new_w, new_h) == (self.board_w, self.board_h):
            return
        if self.snake:
            max_x = max(x for x, _ in self.snake)
            max_y = max(y for _, y in self.snake)
            shift_x = max(0, max_x - (new_w - 1))
            shift_y = max(0, max_y - (new_h - 1))
            orig_len = len(self.snake) + self.pending_growth
            shifted = collections.deque()
            for x, y in self.snake:
                nx = max(0, min(new_w - 1, x - shift_x))
                ny = max(0, min(new_h - 1, y - shift_y))
                if not shifted or shifted[-1] != (nx, ny):
                    shifted.append((nx, ny))
            self.snake = shifted
            self.pending_growth = max(0, orig_len - len(self.snake))
        self.board_w, self.board_h = new_w, new_h
        fx, fy = self.fruit_pos
        if not (0 <= fx < new_w and 0 <= fy < new_h) or self.fruit_pos in self.snake:
            self.spawn_fruit()

    def spawn_fruit(self):
        occupied = set(self.snake)
        free = [
            (x, y)
            for y in range(self.board_h)
            for x in range(self.board_w)
            if (x, y) not in occupied
        ]
        if not free:
            self.won = True
            self.game_over = True
            return
        self.fruit_pos = random.choice(free)
        self.fruit = random.choice(FRUITS)

    def step_interval(self):
        return max(0.058, 0.128 - self.fruits_eaten * 0.0022)

    def speed_level(self):
        return min(10, 1 + self.fruits_eaten // 4)

    def queue_turn(self, nd):
        ref = self.turn_queue[-1] if self.turn_queue else self.direction
        if nd != ref and (nd[0] + ref[0], nd[1] + ref[1]) != (0, 0):
            self.turn_queue.append(nd)
            return True
        return False

    def step(self, now):
        if self.turn_queue:
            self.direction = self.turn_queue.popleft()
        hx, hy = self.snake[0]
        dx, dy = self.direction
        nx, ny = hx + dx, hy + dy

        if not (0 <= nx < self.board_w and 0 <= ny < self.board_h):
            self.finish_round()
            return

        will_eat = (nx, ny) == self.fruit_pos
        will_grow = will_eat or self.pending_growth > 0
        body = list(self.snake) if will_grow else list(self.snake)[:-1]
        if (nx, ny) in body:
            self.finish_round()
            return

        self.snake.appendleft((nx, ny))
        if will_eat:
            fname, _, fcol, _ = self.fruit
            is_fav = fname == self.save.get("favorite")
            pts = 20 if is_fav else 10
            self.score += pts
            self.fruits_eaten += 1
            self.best_session_score = max(self.best_session_score, self.score)
            self.last_eat_msg = f"¡{fname}! +{pts}" + (" *" if is_fav else "")
            self.last_eat_color = fcol
            self.eat_flash_until = now + 1.1

            self.save["happiness"] = clamp(self.save["happiness"] + (4.0 if is_fav else 2.0))
            if self.save.get("mode") == "needs" and self.save.get("stubbornness", 0.0) > 0.0:
                self.save["stubbornness"] = max(0.0, self.save["stubbornness"] - 4.0)
            self.save["last_interaction"] = time.time()

            hs = self.save.setdefault("high_scores", {"snake": 0, "snake_len": 3})
            if self.score > hs.get("snake", 0):
                hs["snake"] = self.score
                self.new_record = True
                self.any_new_record = True
            hs["snake_len"] = max(hs.get("snake_len", 3), len(self.snake) + self.pending_growth)
            self.spawn_fruit()
        elif self.pending_growth > 0:
            self.pending_growth -= 1
        else:
            self.snake.pop()

    def finish_round(self):
        self.game_over = True
        self.best_session_score = max(self.best_session_score, self.score)
        hs = self.save.setdefault("high_scores", {"snake": 0, "snake_len": 3})
        if self.score > hs.get("snake", 0):
            hs["snake"] = self.score
            self.new_record = True
            self.any_new_record = True
        hs["snake_len"] = max(hs.get("snake_len", 3), len(self.snake))
        self.host.save_game()

    def render_cells_span(self, y, x0, x1, seg_map, snake_len):
        parts = []
        cur = None
        fname, _, fcol, _ = self.fruit
        is_fav = fname == self.save.get("favorite")
        for x in range(x0, x1):
            pos = (x, y)
            if pos in seg_map:
                idx = seg_map[pos]
                if idx == 0:
                    if self.game_over and not self.won:
                        style, txt = bg(196) + fg(226) + BOLD, "XX"
                    else:
                        style, txt = bg(82) + fg(16) + BOLD, SNAKE_EYES[self.direction]
                elif idx == snake_len - 1:
                    style, txt = bg(28), "  "
                elif idx % 2 == 1:
                    style, txt = bg(40), "  "
                else:
                    style, txt = bg(34), "  "
            elif pos == self.fruit_pos:
                if is_fav:
                    style, txt = bg(fcol) + fg(226) + BOLD, " *"
                else:
                    style, txt = bg(fcol) + fg(46) + BOLD, " '"
            else:
                style = bg(234) if (x + y) % 2 == 0 else bg(233)
                txt = "  "
            if style != cur:
                parts.append(RESET + style)
                cur = style
            parts.append(txt)
        parts.append(RESET)
        return "".join(parts)

    def overlay_box(self):
        max_cells = max(6, self.board_w - 2)
        ov_cells = min(max_cells, 17)
        ov_w = ov_cells * 2
        inner = ov_w - 2
        if self.game_over:
            bcol = fg(46) + BOLD if self.won else fg(203) + BOLD
            title = "¡¡VICTORIA!!" if self.won else "¡FIN DEL JUEGO!"
            rec = "¡NUEVO RÉCORD!" if self.new_record else f"Récord: {self.save['high_scores']['snake']}"
            rec_col = fg(226) + BOLD if self.new_record else COL["dim"]
            content = [
                fg(226) + BOLD + title.center(inner) + RESET,
                COL["text"] + f"Puntaje: {self.score}".center(inner) + RESET,
                rec_col + rec[:inner].center(inner) + RESET,
                fg(156) + "Enter/R: otra vez"[:inner].center(inner) + RESET,
                COL["dim"] + "Esc: volver"[:inner].center(inner) + RESET,
            ]
        elif self.paused:
            bcol = fg(220) + BOLD
            content = [
                fg(220) + BOLD + "❚❚ EN PAUSA".center(inner) + RESET,
                COL["text"] + "P / Espacio: seguir"[:inner].center(inner) + RESET,
                COL["dim"] + "Esc: salir al menú"[:inner].center(inner) + RESET,
            ]
        else:
            return None

        top = bcol + "╔" + "═" * inner + "╗" + RESET
        bot = bcol + "╚" + "═" * inner + "╝" + RESET
        rows = [top] + [
            bcol + "║" + RESET + bg(16) + fit_pad(line, inner) + RESET + bcol + "║" + RESET
            for line in content
        ] + [bot]
        if len(rows) > self.board_h:
            rows = [top, rows[1], rows[-2], bot][:self.board_h]
        start_y = max(0, (self.board_h - len(rows)) // 2)
        start_cell = max(0, (self.board_w - ov_cells) // 2)
        return start_y, start_cell, ov_cells, rows

    def side_panel_lines(self, now, total_rows):
        side_w = 28
        inner = side_w - 2
        hs = self.save.get("high_scores", {}).get("snake", 0)
        best = max(hs, self.score)
        fname, _, fcol, _ = self.fruit
        is_fav = fname == self.save.get("favorite")
        bdr = fg(45)

        def row_box(txt=""):
            return bdr + "│" + RESET + fit_pad(txt, inner) + bdr + "│" + RESET

        top = bdr + "┌─" + fg(82) + BOLD + " CONSOLA · SNAKE " + RESET + bdr + "─" * (inner - 18) + "┐" + RESET
        sep = bdr + "├" + "─" * inner + "┤" + RESET
        bot = bdr + "└" + "─" * inner + "┘" + RESET

        body = [
            row_box(f" {COL['dim']}PUNTAJE{RESET}   {fg(82) + BOLD}{self.score:>6d}{RESET} pts"),
            row_box(f" {COL['dim']}RÉCORD{RESET}    {fg(226) + BOLD}{best:>6d}{RESET} pts"),
            row_box(f" {COL['dim']}LARGO{RESET}     {COL['text']}{len(self.snake):>6d}{RESET}     "),
            row_box(f" {COL['dim']}NIVEL{RESET}     {fg(213)}Nv.{self.speed_level():<3d}{RESET}"),
            sep,
            row_box(
                f" {COL['dim']}Fruta:{RESET} {bg(fcol) + (fg(226) if is_fav else fg(46)) + BOLD}"
                f"{' *' if is_fav else ' '''}{RESET} {COL['text']}{fname}{RESET}"
            ),
            row_box(
                f" {fg(226) + BOLD + '¡Favorita! +20 pts' if is_fav else COL['dim'] + 'Valor: +10 pts'}" + RESET
            ),
        ]
        if now < self.eat_flash_until and self.last_eat_msg:
            body.append(row_box(" " + fg(self.last_eat_color) + BOLD + self.last_eat_msg + RESET))
        else:
            status = "❚❚ Pausa" if self.paused else ("¡Fin!" if self.game_over else "▶ Jugando")
            body.append(row_box(f" {COL['dim']}Estado:{RESET} {fg(156)}{status}{RESET}"))

        # Si hay altura suficiente, la mascota te anima en vivo desde el panel lateral
        rem_after = (total_rows - 2) - len(body)
        head_tpl = self.pet["head"]
        if rem_after >= len(head_tpl) + 6:
            body.append(sep)
            if self.game_over and not self.won:
                l_eye, r_eye, mouth, cheek = "o", "o", "o", " "
                cheer = "¡Casi! ¿Otra partida?"
            elif now < self.eat_flash_until or self.new_record:
                l_eye, r_eye, mouth, cheek = "*", "*", "D", "*"
                cheer = "¡¡Nuevo récord!!" if self.new_record else "¡Ñam, qué rico!"
            else:
                blink = now % 3.2 < 0.18
                l_eye = r_eye = "-" if blink else "^"
                mouth = self.pet["mouth"]
                cheek = "*"
                cheer = f"¡Vamos, {self.save['name']} mira!"
            pcol = fg(self.pet["color"]) + BOLD
            rendered_head = [h.format(l=l_eye, r=r_eye, m=mouth, c=cheek) for h in head_tpl]
            head_w = max(len(r.rstrip()) for r in rendered_head)
            pad_l = " " * max(1, (inner - head_w) // 2)
            for rendered in rendered_head:
                colored = pcol + rendered + RESET
                if cheek == "*":
                    colored = colored.replace("*", COL["blush"] + "*" + pcol)
                body.append(row_box(pad_l + colored))
            body.append(row_box(" " + COL["text"] + cheer[:inner - 2] + RESET))

        ctrl_lines = [
            sep,
            row_box(f" {COL['dim']}↑↓←→ / WASD:{RESET} mover"),
            row_box(f" {COL['dim']}P:{RESET} pausa  {COL['dim']}R:{RESET} reiniciar"),
            row_box(f" {COL['dim']}Esc:{RESET} lista de juegos"),
        ]
        avail_for_fill = (total_rows - 2) - len(body) - len(ctrl_lines)
        if avail_for_fill >= 0:
            body.extend([row_box("") for _ in range(avail_for_fill)])
            body.extend(ctrl_lines)
        else:
            while len(body) < total_rows - 2:
                body.append(row_box(""))
            body = body[:total_rows - 2]

        return [top] + body + [bot]

    def render(self, now):
        size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        cols, rows = size.columns, size.lines
        if size != self.term_size:
            self.term_size = size
            clear_screen()

        too_small, bw, bh, side_panel = self.compute_layout(cols, rows)
        if too_small:
            if not self.game_over:
                self.paused = True
            msg = [
                fg(82) + BOLD + "CONSOLA RETRO · SNAKE" + RESET,
                f"Ventana pequeña ({cols}x{rows}).",
                f"Amplíala a {self.MIN_TERM_W}x{self.MIN_TERM_H} para seguir.",
                COL["dim"] + "(Partida en pausa automática)" + RESET,
            ]
            draw(center_block(msg, cols, rows))
            return

        self.adapt_board(bw, bh)
        board_px = self.board_w * 2
        bcol = fg(46) if not self.game_over else (fg(226) if self.won else fg(203))
        top_bdr = bcol + BOLD + "╔" + "═" * board_px + "╗" + RESET
        bot_bdr = bcol + BOLD + "╚" + "═" * board_px + "╝" + RESET

        seg_map = {}
        snake_len = len(self.snake)
        for idx, pos in enumerate(self.snake):
            seg_map.setdefault(pos, idx)

        ov = self.overlay_box()
        board_lines = [top_bdr]
        for y in range(self.board_h):
            if ov and ov[0] <= y < ov[0] + len(ov[3]):
                sy, sc, ov_cells, ov_rows = ov
                left_part = self.render_cells_span(y, 0, sc, seg_map, snake_len)
                right_part = self.render_cells_span(y, sc + ov_cells, self.board_w, seg_map, snake_len)
                inner_row = left_part + ov_rows[y - sy] + right_part
            else:
                inner_row = self.render_cells_span(y, 0, self.board_w, seg_map, snake_len)
            board_lines.append(bcol + BOLD + "║" + RESET + inner_row + bcol + BOLD + "║" + RESET)
        board_lines.append(bot_bdr)

        if side_panel:
            panel = self.side_panel_lines(now, len(board_lines))
            total_w = board_px + 2 + 2 + 28
            hdr_txt = f" ◈ CONSOLA RETRO ═ SNAKE ═ Juegas junto a {self.save['name']} "
            header = fit_pad(fg(82) + BOLD + hdr_txt + RESET, total_w)
            combined = [header] + [b + "  " + p for b, p in zip(board_lines, panel)]
            footer = fit_pad(
                " " + COL["dim"] + "Pantalla responsiva: redimensiona la terminal cuando quieras." + RESET,
                total_w,
            )
            combined.append(footer)
            draw(center_block(combined, cols, rows))
        else:
            box_w = board_px + 2
            hs = max(self.save.get("high_scores", {}).get("snake", 0), self.score)
            fname, _, fcol, _ = self.fruit
            is_fav = fname == self.save.get("favorite")
            hdr1 = fit_pad(
                f"{fg(82) + BOLD}SNAKE{RESET}  {COL['text']}Pts:{self.score}{RESET}  "
                f"{fg(226)}Réc:{hs}{RESET}  {COL['dim']}L:{snake_len}{RESET}",
                box_w,
            )
            hdr2 = fit_pad(
                f"{bg(fcol) + (fg(226) if is_fav else fg(46)) + BOLD}{' *' if is_fav else ' '''}{RESET} "
                f"{COL['text']}{fname}{RESET} {COL['dim']}({'+20 fav' if is_fav else '+10'}){RESET}",
                box_w,
            )
            ftr = fit_pad(COL["dim"] + "↑↓←→/WASD · P pausa · Esc menú" + RESET, box_w)
            combined = [hdr1, hdr2] + board_lines + [ftr]
            draw(center_block(combined, cols, rows))

    def handle_input(self, key, now):
        if key == "ESC":
            return False
        if self.game_over:
            if key in ("ENTER", "r", "R", " "):
                self.reset_round()
            return True
        if key in ("p", "P", " "):
            self.paused = not self.paused
            if not self.paused:
                self.next_step = now + self.step_interval()
            return True
        if key in ("r", "R"):
            self.reset_round()
            return True
        if key in SNAKE_DIRS:
            if self.paused:
                self.paused = False
                self.next_step = now + self.step_interval()
            self.queue_turn(SNAKE_DIRS[key])
        return True

    def run(self):
        clear_screen()
        last = last_save = time.monotonic()
        while True:
            now = time.monotonic()
            wait = 0.05 if (self.paused or self.game_over) else max(0.005, min(0.025, self.next_step - now))
            pressed = drain_keys(self.keys, wait)
            now = time.monotonic()
            for k in pressed:
                if not self.handle_input(k, now):
                    self.host.save_game()
                    clear_screen()
                    return self.best_session_score, self.any_new_record

            dt = min(1.0, max(0.0, now - last))
            last = now
            self.save["play_seconds"] += dt
            apply_needs_tick(self.save, dt * 0.35, is_music_playing=True)
            self.host.music.update(now)

            if not self.paused and not self.game_over and now >= self.next_step:
                self.step(now)
                self.next_step = now + self.step_interval()

            if now - last_save > AUTOSAVE_SECONDS:
                self.host.save_game()
                last_save = now

            self.render(now)


# ---------- Utilidades compartidas para juegos arcade coloridos ----------

ARCADE_BG = bg(233)


def make_arcade_canvas(w, h, bg_a=bg(233), bg_b=None):
    if bg_b is None:
        return [[(" ", bg_a) for _ in range(w)] for _ in range(h)]
    return [
        [(" ", bg_a if (x + y) % 2 == 0 else bg_b) for x in range(w)]
        for y in range(h)
    ]


def canvas_put(canvas, x, y, text, style):
    h = len(canvas)
    if not (0 <= y < h):
        return
    row = canvas[y]
    w = len(row)
    for i, ch in enumerate(text):
        cx = x + i
        if 0 <= cx < w:
            row[cx] = (ch, style)


def canvas_overlay(canvas, border_fg, lines):
    h = len(canvas)
    w = len(canvas[0]) if h else 0
    if w < 14 or h < 5:
        return
    ov_w = min(w - 2, max(22, max(vis_len(l) for l in lines) + 4))
    inner = ov_w - 2
    bstyle = bg(16) + fg(border_fg) + BOLD
    box_rows = [
        ("╔" + "═" * inner + "╗", None),
        *[("║", fit_pad(l, inner)) for l in lines],
        ("╚" + "═" * inner + "╝", None),
    ]
    if len(box_rows) > h:
        box_rows = [box_rows[0], *box_rows[1:max(2, h - 1)], box_rows[-1]][:h]
    sy = max(0, (h - len(box_rows)) // 2)
    sx = max(0, (w - ov_w) // 2)
    for ry, (frame, content) in enumerate(box_rows):
        ty = sy + ry
        if ty >= h:
            break
        if content is None:
            canvas_put(canvas, sx, ty, frame, bstyle)
        else:
            canvas_put(canvas, sx, ty, "║", bstyle)
            # parse content ANSI into per-cell styles over bg(16)
            plain_x = 0
            cur_ansi = bg(16) + COL["text"]
            pos = 0
            for m in ANSI_RE.finditer(content):
                chunk = content[pos:m.start()]
                for ch in chunk:
                    if plain_x < inner:
                        canvas[ty][sx + 1 + plain_x] = (ch, cur_ansi)
                        plain_x += 1
                tok = m.group(0)
                if tok == RESET:
                    cur_ansi = bg(16) + COL["text"]
                else:
                    cur_ansi += tok
                pos = m.end()
            for ch in content[pos:]:
                if plain_x < inner:
                    canvas[ty][sx + 1 + plain_x] = (ch, cur_ansi)
                    plain_x += 1
            while plain_x < inner:
                canvas[ty][sx + 1 + plain_x] = (" ", bg(16))
                plain_x += 1
            canvas_put(canvas, sx + 1 + inner, ty, "║", bstyle)


def canvas_to_lines(canvas, border_fg):
    w = len(canvas[0]) if canvas else 0
    bdr = fg(border_fg) + BOLD
    out = [bdr + "╔" + "═" * w + "╗" + RESET]
    for row in canvas:
        parts = [bdr + "║"]
        cur = None
        for ch, style in row:
            if style != cur:
                parts.append(RESET + style)
                cur = style
            parts.append(ch)
        parts.append(RESET + bdr + "║" + RESET)
        out.append("".join(parts))
    out.append(bdr + "╚" + "═" * w + "╝" + RESET)
    return out


def build_arcade_side_panel(title, title_fg, border_fg, stat_rows, ctrl_rows, pet, save, now, total_rows, mood, cheer):
    side_w = 28
    inner = side_w - 2
    bdr = fg(border_fg)

    def row_box(txt=""):
        return bdr + "│" + RESET + fit_pad(txt, inner) + bdr + "│" + RESET

    hdr = f" {title} "[:inner - 2]
    top = bdr + "┌─" + fg(title_fg) + BOLD + hdr + RESET + bdr + "─" * max(0, inner - 1 - len(hdr)) + "┐" + RESET
    sep = bdr + "├" + "─" * inner + "┤" + RESET
    bot = bdr + "└" + "─" * inner + "┘" + RESET

    body = [sep if r == "---" else row_box(r) for r in stat_rows]
    head_tpl = pet["head"]
    rem_after = (total_rows - 2) - len(body)
    if rem_after >= len(head_tpl) + len(ctrl_rows) + 3:
        body.append(sep)
        if mood == "sad":
            l_eye, r_eye, mouth, cheek = "o", "o", "o", " "
        elif mood == "excited":
            l_eye, r_eye, mouth, cheek = "*", "*", "D", "*"
        else:
            blink = now % 3.2 < 0.18
            l_eye = r_eye = "-" if blink else "^"
            mouth = pet["mouth"]
            cheek = "*"
        pcol = fg(pet["color"]) + BOLD
        rendered_head = [h.format(l=l_eye, r=r_eye, m=mouth, c=cheek) for h in head_tpl]
        head_w = max(len(r.rstrip()) for r in rendered_head)
        pad_l = " " * max(1, (inner - head_w) // 2)
        for rendered in rendered_head:
            colored = pcol + rendered + RESET
            if cheek == "*":
                colored = colored.replace("*", COL["blush"] + "*" + pcol)
            body.append(row_box(pad_l + colored))
        body.append(row_box(" " + COL["text"] + cheer[:inner - 2] + RESET))

    ctrl_formatted = [sep] + [row_box(c) for c in ctrl_rows]
    avail_fill = (total_rows - 2) - len(body) - len(ctrl_formatted)
    if avail_fill >= 0:
        body.extend([row_box("") for _ in range(avail_fill)])
        body.extend(ctrl_formatted)
    else:
        while len(body) < total_rows - 2:
            body.append(row_box(""))
        body = body[:total_rows - 2]
    return [top] + body + [bot]


def reward_pet_arcade(save, pts_happy=2.0):
    save["happiness"] = clamp(save["happiness"] + pts_happy)
    if save.get("mode") == "needs" and save.get("stubbornness", 0.0) > 0.0:
        save["stubbornness"] = max(0.0, save["stubbornness"] - pts_happy * 1.5)
    save["last_interaction"] = time.time()


# --------------------------------------------------------------------------
# Juego 2: Pong colorido (vs Mascota / Cooperativo Local / Duelo 2J)
# --------------------------------------------------------------------------

PONG_MODES = [
    ("vs_pet", "1J vs Mascota", "Duelo a 7 pts contra tu mascota (W/S o ↑/↓)"),
    ("coop", "2J Cooperativo", "Equipo local: J1 (W/S) + J2 (↑/↓) suman racha y gemas"),
    ("versus_2p", "2J Duelo Local", "1 vs 1 en el mismo teclado: J1 (W/S) vs J2 (↑/↓)"),
]
PONG_TRAIL_COLS = [226, 214, 208, 197, 201, 51]
PONG_GEM_COLS = [46, 226, 201, 51, 208, 118]


class PongGame:
    """Pong neon colorido: contra la mascota o cooperativo/duelo local con el teclado."""

    MIN_TERM_W = 36
    MIN_TERM_H = 13
    WIN_GOALS = 7

    def __init__(self, host_game):
        self.host = host_game
        self.keys = host_game.keys
        self.save = host_game.save
        self.pet = host_game.pet
        self.term_size = None
        self.court_w = 56
        self.court_h = 18
        init_size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        _, cw, ch, _ = self.compute_layout(init_size.columns, init_size.lines)
        self.court_w, self.court_h = cw, ch
        self.mode_idx = 0
        self.mode_kind = "vs_pet"
        self.choosing_mode = True
        self.best_session_score = 0
        self.any_new_record = False
        self.sparks = []
        self.reset_match()

    def compute_layout(self, cols, rows):
        if cols < self.MIN_TERM_W or rows < self.MIN_TERM_H:
            return True, self.court_w, self.court_h, False
        side_panel = cols >= 76 and rows >= 18
        if side_panel:
            cw = max(32, min(78, cols - 28 - 6))
            ch = max(12, min(26, rows - 5))
        else:
            cw = max(28, min(74, cols - 4))
            ch = max(9, min(24, rows - 6))
        return False, cw, ch, side_panel

    def paddle_h(self):
        base = 4 if self.court_h < 16 else 5
        return base + 1 if self.mode_kind == "coop" else base

    def reset_match(self):
        self.score_l = 0
        self.score_r = 0
        self.points = 0
        self.rally = 0
        self.best_rally = 0
        self.coop_lives = 3
        self.paused = False
        self.game_over = False
        self.winner_text = ""
        self.new_record = False
        self.flash_msg = ""
        self.flash_col = 51
        self.flash_until = 0.0
        ph = self.paddle_h()
        self.pad_l = float((self.court_h - ph) // 2)
        self.pad_r = float((self.court_h - ph) // 2)
        self.gems = []
        self.sparks = []
        if self.mode_kind == "coop":
            self.spawn_gem()
            self.spawn_gem()
        self.serve_ball(direction=random.choice((-1, 1)))

    def serve_ball(self, direction=1):
        self.bx = float(self.court_w) / 2.0
        self.by = float(self.court_h) / 2.0
        ang = random.uniform(-0.42, 0.42)
        spd = 26.0 if self.court_w >= 48 else 20.0
        self.vx = direction * spd * math.cos(ang)
        self.vy = spd * 0.55 * math.sin(ang)
        self.trail = collections.deque(maxlen=5)
        self.serve_pause_until = time.monotonic() + 0.45

    def spawn_gem(self):
        if len(self.gems) >= 3 or self.court_w < 20:
            return
        gx = random.randint(self.court_w // 4, (self.court_w * 3) // 4)
        gy = random.randint(1, max(1, self.court_h - 2))
        gcol = random.choice(PONG_GEM_COLS)
        gch = random.choice(("✦", "*", "♦")) if False else random.choice(("*", "+", "o"))
        self.gems.append([gx, gy, gcol, gch])

    def adapt_court(self, new_w, new_h):
        if (new_w, new_h) == (self.court_w, self.court_h):
            return
        rx = new_w / max(1, self.court_w)
        ry = new_h / max(1, self.court_h)
        self.court_w, self.court_h = new_w, new_h
        ph = self.paddle_h()
        self.pad_l = max(0.0, min(float(new_h - ph), self.pad_l * ry))
        self.pad_r = max(0.0, min(float(new_h - ph), self.pad_r * ry))
        self.bx = max(3.0, min(float(new_w - 4), self.bx * rx))
        self.by = max(0.0, min(float(new_h - 1), self.by * ry))
        for g in self.gems:
            g[0] = max(6, min(new_w - 7, int(g[0] * rx)))
            g[1] = max(1, min(new_h - 2, int(g[1] * ry)))

    def add_sparks(self, x, y, col):
        now = time.monotonic()
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, -1), (0, 1)):
            self.sparks.append([x + dx, y + dy, col, now + 0.22])

    def record_key(self):
        return "pong_coop" if self.mode_kind == "coop" else "pong"

    def check_record(self):
        if self.mode_kind == "versus_2p":
            return
        key = self.record_key()
        hs = self.save.setdefault("high_scores", {})
        if self.points > hs.get(key, 0):
            hs[key] = self.points
            self.new_record = True
            self.any_new_record = True
        self.best_session_score = max(self.best_session_score, self.points)

    def update(self, dt, now):
        self.sparks = [s for s in self.sparks if now < s[3]]
        if self.choosing_mode or self.paused or self.game_over:
            return

        ph = self.paddle_h()
        # IA de la mascota cuando juegas contra ella
        if self.mode_kind == "vs_pet":
            center_r = self.pad_r + ph / 2.0
            if self.vx > 0:
                wobble = math.sin(now * 3.7) * 0.75
                target = self.by + wobble
                ai_speed = (15.5 + min(5.0, self.rally * 0.35)) * (1.1 if self.score_r < self.score_l else 1.0)
            else:
                target = self.court_h / 2.0
                ai_speed = 8.0
            diff = target - center_r
            if abs(diff) > 0.45:
                step_y = math.copysign(min(abs(diff), ai_speed * dt), diff)
                self.pad_r = max(0.0, min(float(self.court_h - ph), self.pad_r + step_y))

        if now < self.serve_pause_until:
            return

        self.trail.appendleft((int(round(self.bx)), int(round(self.by))))
        substeps = max(1, int(max(abs(self.vx * dt), abs(self.vy * dt)) * 1.5) + 1)
        sdt = dt / substeps
        for _ in range(substeps):
            self.bx += self.vx * sdt
            self.by += self.vy * sdt

            if self.by <= 0.0:
                self.by = 0.0
                self.vy = abs(self.vy)
            elif self.by >= self.court_h - 1.0:
                self.by = float(self.court_h - 1)
                self.vy = -abs(self.vy)

            # Colision paleta izquierda (x = 2..3)
            if self.vx < 0 and 1.6 <= self.bx <= 3.6:
                if self.pad_l - 0.6 <= self.by <= self.pad_l + ph - 0.4:
                    rel = ((self.by - self.pad_l) / max(1.0, ph - 1.0)) * 2.0 - 1.0
                    spd = min(52.0, math.hypot(self.vx, self.vy * 1.6) * 1.045 + 0.6)
                    self.vx = abs(spd * math.cos(rel * 0.65))
                    self.vy = spd * 0.58 * math.sin(rel * 0.85)
                    self.bx = 3.7
                    self.on_paddle_hit(now, left=True)

            # Colision paleta derecha (x = court_w - 4 .. court_w - 3)
            rx_pad = self.court_w - 4
            if self.vx > 0 and rx_pad - 0.6 <= self.bx <= rx_pad + 1.4:
                if self.pad_r - 0.6 <= self.by <= self.pad_r + ph - 0.4:
                    rel = ((self.by - self.pad_r) / max(1.0, ph - 1.0)) * 2.0 - 1.0
                    spd = min(52.0, math.hypot(self.vx, self.vy * 1.6) * 1.045 + 0.6)
                    self.vx = -abs(spd * math.cos(rel * 0.65))
                    self.vy = spd * 0.58 * math.sin(rel * 0.85)
                    self.bx = rx_pad - 0.7
                    self.on_paddle_hit(now, left=False)

            # Gemas de bonificacion en modo cooperativo
            if self.mode_kind == "coop" and self.gems:
                ibx, iby = int(round(self.bx)), int(round(self.by))
                hit_idx = None
                for idx, (gx, gy, gcol, _) in enumerate(self.gems):
                    if abs(ibx - gx) <= 1 and abs(iby - gy) <= 1:
                        hit_idx = idx
                        self.points += 25
                        self.flash_msg = "¡Gema estelar! +25"
                        self.flash_col = gcol
                        self.flash_until = now + 1.0
                        self.add_sparks(gx, gy, gcol)
                        reward_pet_arcade(self.save, 2.0)
                        self.check_record()
                        break
                if hit_idx is not None:
                    self.gems.pop(hit_idx)
                    self.spawn_gem()

            # Punto / salida por los bordes laterales
            if self.bx < 0.0:
                self.on_ball_missed(missed_left=True, now=now)
                break
            if self.bx > self.court_w - 1.0:
                self.on_ball_missed(missed_left=False, now=now)
                break

    def on_paddle_hit(self, now, left):
        self.rally += 1
        self.best_rally = max(self.best_rally, self.rally)
        col = 51 if left else (self.pet["color"] if self.mode_kind == "vs_pet" else 201)
        self.add_sparks(int(round(self.bx)), int(round(self.by)), col)
        if self.mode_kind == "coop":
            self.points += 10 + min(20, (self.rally // 5) * 5)
            self.flash_msg = f"¡Racha x{self.rally}!"
            self.flash_col = PONG_TRAIL_COLS[self.rally % len(PONG_TRAIL_COLS)]
            self.flash_until = now + 0.7
            if self.rally % 3 == 0:
                reward_pet_arcade(self.save, 1.5)
            if len(self.gems) < 3 and self.rally % 4 == 0:
                self.spawn_gem()
            self.check_record()
        elif self.mode_kind == "vs_pet" and left:
            self.points += 2
            self.check_record()

    def on_ball_missed(self, missed_left, now):
        if self.mode_kind == "coop":
            self.coop_lives -= 1
            self.rally = 0
            if self.coop_lives <= 0:
                self.game_over = True
                self.winner_text = f"¡Gran equipo! {self.points} pts"
                self.check_record()
                self.host.save_game()
            else:
                self.flash_msg = f"¡Cuidado! Vidas: {self.coop_lives}"
                self.flash_col = 203
                self.flash_until = now + 1.1
                self.serve_ball(direction=1 if missed_left else -1)
            return

        if missed_left:
            self.score_r += 1
            who = self.save["name"] if self.mode_kind == "vs_pet" else "Jugador 2"
            self.flash_msg = f"¡Punto de {who}!"
            self.flash_col = self.pet["color"] if self.mode_kind == "vs_pet" else 201
        else:
            self.score_l += 1
            if self.mode_kind == "vs_pet":
                self.points += 25 + min(25, self.rally * 2)
                reward_pet_arcade(self.save, 3.0)
                self.check_record()
            self.flash_msg = "¡Punto para J1!"
            self.flash_col = 51
        self.flash_until = now + 1.1
        self.rally = 0

        if self.score_l >= self.WIN_GOALS or self.score_r >= self.WIN_GOALS:
            self.game_over = True
            if self.mode_kind == "vs_pet":
                if self.score_l > self.score_r:
                    self.points += 50
                    self.winner_text = f"¡Ganaste {self.score_l}-{self.score_r}!"
                    reward_pet_arcade(self.save, 6.0)
                else:
                    self.winner_text = f"¡{self.save['name']} ganó {self.score_r}-{self.score_l}!"
                    reward_pet_arcade(self.save, 4.0)
                self.check_record()
            else:
                win_p = "Jugador 1" if self.score_l > self.score_r else "Jugador 2"
                self.winner_text = f"¡{win_p} gana {self.score_l}-{self.score_r}!"
                self.best_session_score = max(self.best_session_score, max(self.score_l, self.score_r) * 20)
                reward_pet_arcade(self.save, 4.0)
            self.host.save_game()
        else:
            self.serve_ball(direction=1 if missed_left else -1)

    def move_paddle(self, left, delta):
        ph = self.paddle_h()
        if left:
            self.pad_l = max(0.0, min(float(self.court_h - ph), self.pad_l + delta))
        else:
            self.pad_r = max(0.0, min(float(self.court_h - ph), self.pad_r + delta))

    def handle_input(self, key, now):
        if key == "ESC":
            if not self.choosing_mode and (self.game_over or self.paused):
                self.choosing_mode = True
                return True
            return False

        if self.choosing_mode:
            if key in ("UP", "LEFT", "w", "W", "a", "A"):
                self.mode_idx = (self.mode_idx - 1) % len(PONG_MODES)
            elif key in ("DOWN", "RIGHT", "s", "S", "d", "D"):
                self.mode_idx = (self.mode_idx + 1) % len(PONG_MODES)
            elif key in ("ENTER", " "):
                self.mode_kind = PONG_MODES[self.mode_idx][0]
                self.choosing_mode = False
                self.reset_match()
            return True

        if key in ("m", "M"):
            self.choosing_mode = True
            return True

        if self.game_over:
            if key in ("ENTER", "r", "R", " "):
                self.reset_match()
            return True

        if key in ("p", "P"):
            self.paused = not self.paused
            return True

        step_rows = 2.0
        if self.mode_kind == "vs_pet":
            if key in ("w", "W", "UP"):
                self.move_paddle(True, -step_rows)
            elif key in ("s", "S", "DOWN"):
                self.move_paddle(True, step_rows)
        else:
            if key in ("w", "W"):
                self.move_paddle(True, -step_rows)
            elif key in ("s", "S"):
                self.move_paddle(True, step_rows)
            elif key in ("UP", "i", "I"):
                self.move_paddle(False, -step_rows)
            elif key in ("DOWN", "k", "K"):
                self.move_paddle(False, step_rows)
        return True

    def render(self, now):
        size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        cols, rows = size.columns, size.lines
        if size != self.term_size:
            self.term_size = size
            clear_screen()

        too_small, cw, ch, side_panel = self.compute_layout(cols, rows)
        if too_small:
            self.paused = True
            draw(center_block([
                fg(51) + BOLD + "CONSOLA RETRO · PONG" + RESET,
                f"Ventana pequeña ({cols}x{rows}). Usa al menos {self.MIN_TERM_W}x{self.MIN_TERM_H}.",
            ], cols, rows))
            return

        self.adapt_court(cw, ch)
        canvas = make_arcade_canvas(self.court_w, self.court_h, bg(233))

        # Red central multicolor neon
        mid_x = self.court_w // 2
        net_cols = (45, 141, 213, 51)
        for y in range(self.court_h):
            if y % 2 == 0:
                canvas_put(canvas, mid_x, y, "┊", ARCADE_BG + fg(net_cols[(y // 2) % len(net_cols)]))

        # Marcador grande en la parte superior de la cancha
        if self.mode_kind == "coop":
            hearts = "♥" * self.coop_lives + "·" * max(0, 3 - self.coop_lives)
            hud_mid = f" CO-OP: {self.points} pts  {hearts} "
            canvas_put(canvas, max(1, mid_x - len(hud_mid) // 2), 1, hud_mid, ARCADE_BG + fg(226) + BOLD)
        else:
            sl = f"{self.score_l}"
            sr = f"{self.score_r}"
            canvas_put(canvas, max(4, mid_x - 4 - len(sl)), 1, sl, ARCADE_BG + fg(51) + BOLD)
            rcol = self.pet["color"] if self.mode_kind == "vs_pet" else 201
            canvas_put(canvas, min(self.court_w - 5, mid_x + 5), 1, sr, ARCADE_BG + fg(rcol) + BOLD)

        # Gemas cooperativas
        for gx, gy, gcol, gch in self.gems:
            canvas_put(canvas, gx, gy, gch, ARCADE_BG + fg(gcol) + BOLD)

        # Destellos de impacto
        for sx, sy, scol, _ in self.sparks:
            canvas_put(canvas, sx, sy, "*", ARCADE_BG + fg(scol) + BOLD)

        # Paleta izquierda (Cian neon) y derecha (Mascota o Magenta neon)
        ph = self.paddle_h()
        pl_y = int(round(self.pad_l))
        pr_y = int(round(self.pad_r))
        r_color = self.pet["color"] if self.mode_kind == "vs_pet" else 201
        r_tip = 229 if self.mode_kind == "vs_pet" else 219
        for dy in range(ph):
            ly = pl_y + dy
            if 0 <= ly < self.court_h:
                c_l = 87 if dy in (0, ph - 1) else 51
                canvas_put(canvas, 2, ly, "██", ARCADE_BG + fg(c_l) + BOLD)
            ry = pr_y + dy
            if 0 <= ry < self.court_h:
                c_r = r_tip if dy in (0, ph - 1) else r_color
                canvas_put(canvas, self.court_w - 4, ry, "██", ARCADE_BG + fg(c_r) + BOLD)

        # Estela arcoiris + pelota brillante
        if not self.choosing_mode:
            for idx, (tx, ty) in enumerate(self.trail):
                tcol = PONG_TRAIL_COLS[(idx + self.rally) % len(PONG_TRAIL_COLS)]
                tch = "•" if idx < 2 else "·"
                canvas_put(canvas, tx, ty, tch, ARCADE_BG + fg(tcol))
            bcol = PONG_TRAIL_COLS[self.rally % len(PONG_TRAIL_COLS)]
            canvas_put(canvas, int(round(self.bx)), int(round(self.by)), "●", ARCADE_BG + fg(bcol) + BOLD)

        # Dialogos superpuestos (Seleccion de modo / Pausa / Fin)
        if self.choosing_mode:
            ov_lines = [fg(51) + BOLD + "ELIGE MODO DE PONG" + RESET, ""]
            for idx, (_, mtitle, mdesc) in enumerate(PONG_MODES):
                if idx == self.mode_idx:
                    ov_lines.append(fg(226) + BOLD + f"▸ {mtitle}" + RESET)
                    ov_lines.append(COL["dim"] + f"  {mdesc[:max(18, self.court_w - 10)]}" + RESET)
                else:
                    ov_lines.append(COL["text"] + f"  {mtitle}" + RESET)
            ov_lines.append("")
            ov_lines.append(fg(156) + "↑/↓ elegir · Enter jugar · Esc menú" + RESET)
            canvas_overlay(canvas, 51, ov_lines)
        elif self.game_over:
            rec_key = self.record_key()
            rec_val = self.save.get("high_scores", {}).get(rec_key, 0)
            ov_lines = [
                fg(226) + BOLD + self.winner_text + RESET,
                COL["text"] + f"Mejor racha: {self.best_rally} toques" + RESET,
            ]
            if self.mode_kind != "versus_2p":
                rec_str = "¡NUEVO RÉCORD!" if self.new_record else f"Récord: {rec_val} pts"
                ov_lines.append((fg(82) + BOLD if self.new_record else COL["dim"]) + rec_str + RESET)
            ov_lines.append(fg(156) + "Enter/R: revancha · M: modo" + RESET)
            ov_lines.append(COL["dim"] + "Esc: volver" + RESET)
            canvas_overlay(canvas, 201, ov_lines)
        elif self.paused:
            canvas_overlay(canvas, 220, [
                fg(220) + BOLD + "❚❚ PONG EN PAUSA" + RESET,
                COL["text"] + "P: continuar · M: cambiar modo" + RESET,
                COL["dim"] + "Esc: volver" + RESET,
            ])

        border_col = PONG_TRAIL_COLS[self.rally % len(PONG_TRAIL_COLS)] if self.rally >= 4 else 51
        board_lines = canvas_to_lines(canvas, border_col)

        if side_panel:
            hs = self.save.get("high_scores", {})
            if self.mode_kind == "coop":
                mode_lbl = "Cooperativo 2J"
                best = max(hs.get("pong_coop", 0), self.points)
                stat_rows = [
                    f" {COL['dim']}MODO{RESET}    {fg(201) + BOLD}{mode_lbl}{RESET}",
                    f" {COL['dim']}PUNTOS{RESET}  {fg(82) + BOLD}{self.points:>7d}{RESET}",
                    f" {COL['dim']}RÉCORD{RESET}  {fg(226) + BOLD}{best:>7d}{RESET}",
                    f" {COL['dim']}RACHA{RESET}   {fg(51) + BOLD}{self.rally:>4d}{RESET} (máx {self.best_rally})",
                    f" {COL['dim']}VIDAS{RESET}   {fg(196) + BOLD}{'♥ ' * self.coop_lives}{RESET}",
                ]
                ctrl_rows = [
                    f" {fg(51)}J1 (Izq):{RESET} W / S",
                    f" {fg(201)}J2 (Der):{RESET} ↑ / ↓",
                    f" {COL['dim']}P:{RESET} pausa  {COL['dim']}M:{RESET} modo",
                    f" {COL['dim']}Esc:{RESET} salir",
                ]
            elif self.mode_kind == "versus_2p":
                stat_rows = [
                    f" {COL['dim']}MODO{RESET}    {fg(213) + BOLD}Duelo 2J{RESET}",
                    f" {fg(51) + BOLD}J1 (W/S){RESET}    {self.score_l:>3d} / {self.WIN_GOALS}",
                    f" {fg(201) + BOLD}J2 (↑/↓){RESET}    {self.score_r:>3d} / {self.WIN_GOALS}",
                    f" {COL['dim']}RACHA{RESET}   {fg(226)}{self.rally:>4d}{RESET} toques",
                ]
                ctrl_rows = [
                    f" {fg(51)}J1 (Izq):{RESET} W / S",
                    f" {fg(201)}J2 (Der):{RESET} ↑ / ↓",
                    f" {COL['dim']}P:{RESET} pausa  {COL['dim']}M:{RESET} modo",
                    f" {COL['dim']}Esc:{RESET} salir",
                ]
            else:
                best = max(hs.get("pong", 0), self.points)
                stat_rows = [
                    f" {COL['dim']}MODO{RESET}    {fg(51) + BOLD}vs {self.save['name'][:10]}{RESET}",
                    f" {fg(51) + BOLD}TÚ{RESET}: {self.score_l}   {fg(self.pet['color']) + BOLD}{self.save['name'][:8]}{RESET}: {self.score_r}",
                    f" {COL['dim']}PUNTOS{RESET}  {fg(82) + BOLD}{self.points:>7d}{RESET}",
                    f" {COL['dim']}RÉCORD{RESET}  {fg(226) + BOLD}{best:>7d}{RESET}",
                    f" {COL['dim']}RACHA{RESET}   {fg(213)}{self.rally:>4d}{RESET} toques",
                ]
                ctrl_rows = [
                    f" {fg(51)}Mover:{RESET} W/S o ↑/↓",
                    f" {COL['dim']}M:{RESET} cambiar modo (2J)",
                    f" {COL['dim']}P:{RESET} pausa  {COL['dim']}Esc:{RESET} salir",
                ]

            if now < self.flash_until and self.flash_msg:
                stat_rows += ["---", " " + fg(self.flash_col) + BOLD + self.flash_msg[:24] + RESET]

            mood = "excited" if (self.rally >= 5 or self.new_record) else ("sad" if self.game_over and self.coop_lives == 0 else "happy")
            cheer = ("¡Qué peloteo!" if self.rally >= 5
                     else (f"¡Juguemos, {self.save['name']}!" if self.mode_kind == "vs_pet" else "¡Vamos equipo!"))
            panel = build_arcade_side_panel(
                "CONSOLA · PONG", 51, 45, stat_rows, ctrl_rows,
                self.pet, self.save, now, len(board_lines), mood, cheer,
            )
            total_w = self.court_w + 2 + 2 + 28
            header = fit_pad(fg(51) + BOLD + f" ◈ CONSOLA RETRO ═ PONG NEÓN ═ con {self.save['name']} " + RESET, total_w)
            footer = fit_pad(" " + COL["dim"] + "J1: W/S · J2: ↑/↓ · M: modo vs mascota / cooperativo local" + RESET, total_w)
            draw(center_block([header] + [b + "  " + p for b, p in zip(board_lines, panel)] + [footer], cols, rows))
        else:
            box_w = self.court_w + 2
            hdr = fit_pad(
                f"{fg(51) + BOLD}PONG{RESET}  "
                + (f"{fg(226)}Co-op:{self.points} ♥{self.coop_lives}{RESET}" if self.mode_kind == "coop"
                   else f"{fg(51)}J1:{self.score_l}{RESET}-{fg(201)}J2:{self.score_r}{RESET} Racha:{self.rally}"),
                box_w,
            )
            ftr = fit_pad(COL["dim"] + "J1:W/S · J2:↑/↓ · M:modo · P:pausa · Esc:menú" + RESET, box_w)
            draw(center_block([hdr] + board_lines + [ftr], cols, rows))

    def run(self):
        clear_screen()
        last = last_save = time.monotonic()
        while True:
            pressed = drain_keys(self.keys, 0.025)
            now = time.monotonic()
            for k in pressed:
                if not self.handle_input(k, now):
                    self.host.save_game()
                    clear_screen()
                    return self.best_session_score, self.any_new_record

            dt = min(0.08, max(0.0, now - last))
            last = now
            self.save["play_seconds"] += dt
            apply_needs_tick(self.save, dt * 0.35, is_music_playing=True)
            self.host.music.update(now)
            self.update(dt, now)

            if now - last_save > AUTOSAVE_SECONDS:
                self.host.save_game()
                last_save = now

            self.render(now)


# --------------------------------------------------------------------------
# Juego 3: Breakout / Arkanoid colorido y responsivo
# --------------------------------------------------------------------------

ARKANOID_ROWS = [
    (220, 16, 2, 30),  # Oro/Plata resistente (2 golpes)
    (196, 255, 1, 25), # Rojo neon
    (208, 16, 1, 20),  # Naranja vivo
    (226, 16, 1, 15),  # Amarillo brillante
    (46, 16, 1, 15),   # Verde lima
    (51, 16, 1, 10),   # Cian electrico
]
ARKANOID_CAPSULES = [
    ("E", 39, "¡Cápsula Expandir!"),
    ("M", 201, "¡¡Multibola x3!!"),
    ("V", 46, "¡Vida extra ♥!"),
    ("B", 226, "¡Bono estelar +50!"),
]
BALL_PALETTE = [226, 51, 201, 118, 214]


class BreakoutGame:
    """Breakout / Arkanoid arcoiris con capsulas de poder y diseno responsivo."""

    MIN_TERM_W = 36
    MIN_TERM_H = 14

    def __init__(self, host_game):
        self.host = host_game
        self.keys = host_game.keys
        self.save = host_game.save
        self.pet = host_game.pet
        self.term_size = None
        self.court_w = 56
        self.court_h = 20
        init_size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        _, cw, ch, _ = self.compute_layout(init_size.columns, init_size.lines)
        self.court_w, self.court_h = cw, ch
        self.best_session_score = 0
        self.any_new_record = False
        self.reset_game()

    def compute_layout(self, cols, rows):
        if cols < self.MIN_TERM_W or rows < self.MIN_TERM_H:
            return True, self.court_w, self.court_h, False
        side_panel = cols >= 76 and rows >= 18
        if side_panel:
            cw = max(32, min(78, cols - 28 - 6))
            ch = max(14, min(26, rows - 5))
        else:
            cw = max(28, min(74, cols - 4))
            ch = max(10, min(24, rows - 6))
        return False, cw, ch, side_panel

    def base_pad_w(self):
        return 11 if self.court_w >= 50 else 9

    def reset_game(self):
        self.score = 0
        self.lives = 3
        self.level = 1
        self.paused = False
        self.game_over = False
        self.new_record = False
        self.flash_msg = ""
        self.flash_col = 51
        self.flash_until = 0.0
        self.sparks = []
        self.capsules = []
        self.expand_until = 0.0
        self.pad_w = self.base_pad_w()
        self.pad_x = float((self.court_w - self.pad_w) // 2)
        self.build_bricks()
        self.dock_ball()

    def build_bricks(self):
        self.bricks = []
        bw = 6 if self.court_w >= 48 else 5
        ncols = max(4, (self.court_w - 4) // bw)
        total_bw = ncols * bw
        x_start = (self.court_w - total_bw) // 2
        nrows = 6 if self.court_h >= 16 else 4
        for r in range(nrows):
            bg_c, fg_c, hp, pts = ARKANOID_ROWS[r % len(ARKANOID_ROWS)]
            if self.level >= 2 and (r + self.level) % 3 == 0:
                hp = 2
            for c in range(ncols):
                if self.level % 3 == 2 and (r + c) % 5 == 0 and r > 0:
                    continue
                alt_bg = 201 if (bg_c == 51 and c % 2 == 1) else bg_c
                alt_fg = 255 if alt_bg == 201 else fg_c
                bx = x_start + c * bw
                by = 2 + r
                self.bricks.append({
                    "x": bx, "y": by, "w": bw,
                    "bg": alt_bg, "fg": alt_fg,
                    "hp": hp, "max_hp": hp, "pts": pts,
                })

    def dock_ball(self):
        self.launched = False
        bx = self.pad_x + self.pad_w / 2.0
        by = float(self.court_h - 3)
        self.balls = [[bx, by, 18.0, -13.0, 226]]

    def launch_ball(self):
        if self.launched:
            return
        self.launched = True
        spd = 25.0 + min(8.0, (self.level - 1) * 2.0)
        ang = random.uniform(-0.45, 0.45)
        self.balls[0][2] = spd * math.sin(ang) * 1.35
        if abs(self.balls[0][2]) < 5.0:
            self.balls[0][2] = 7.5 if ang >= 0 else -7.5
        self.balls[0][3] = -abs(spd * 0.58 * math.cos(ang))

    def adapt_court(self, new_w, new_h):
        if (new_w, new_h) == (self.court_w, self.court_h):
            return
        rx = new_w / max(1, self.court_w)
        ry = new_h / max(1, self.court_h)
        self.court_w, self.court_h = new_w, new_h
        self.pad_x = max(0.0, min(float(new_w - self.pad_w), self.pad_x * rx))
        for b in self.balls:
            b[0] = max(1.0, min(float(new_w - 2), b[0] * rx))
            b[1] = max(1.0, min(float(new_h - 3), b[1] * ry))
        if not self.launched and self.balls:
            self.balls[0][0] = self.pad_x + self.pad_w / 2.0
            self.balls[0][1] = float(self.court_h - 3)
        # Reajustar ladrillos proporcionalmente sin superponerse
        bw = 6 if new_w >= 48 else 5
        for br in self.bricks:
            br["x"] = max(1, min(new_w - bw - 1, int(round(br["x"] * rx))))
            br["w"] = bw
            br["y"] = max(1, min(new_h - 6, br["y"]))

    def check_record(self):
        hs = self.save.setdefault("high_scores", {})
        if self.score > hs.get("breakout", 0):
            hs["breakout"] = self.score
            self.new_record = True
            self.any_new_record = True
        self.best_session_score = max(self.best_session_score, self.score)

    def add_sparks(self, x, y, col):
        until = time.monotonic() + 0.22
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            self.sparks.append([x + dx, y + dy, col, until])

    def apply_capsule(self, kind, col, label, now):
        self.flash_msg = label
        self.flash_col = col
        self.flash_until = now + 1.2
        reward_pet_arcade(self.save, 2.0)
        if kind == "E":
            self.pad_w = min(self.court_w - 6, self.base_pad_w() + 5)
            self.pad_x = max(0.0, min(float(self.court_w - self.pad_w), self.pad_x - 2))
            self.expand_until = now + 18.0
        elif kind == "M":
            if not self.launched:
                self.launch_ball()
            if self.balls and len(self.balls) < 5:
                bx, by, vx, vy, _ = self.balls[0]
                spd = max(18.0, math.hypot(vx, vy))
                self.balls.append([bx, by, -spd * 0.7, -abs(vy), 51])
                self.balls.append([bx, by, spd * 0.7, -abs(vy), 201])
        elif kind == "V":
            self.lives = min(5, self.lives + 1)
        elif kind == "B":
            self.score += 50
            self.check_record()

    def update(self, dt, now):
        self.sparks = [s for s in self.sparks if now < s[3]]
        if self.paused or self.game_over:
            return

        if self.expand_until and now >= self.expand_until:
            self.expand_until = 0.0
            self.pad_w = self.base_pad_w()
            self.pad_x = max(0.0, min(float(self.court_w - self.pad_w), self.pad_x))

        if not self.launched:
            if self.balls:
                self.balls[0][0] = self.pad_x + self.pad_w / 2.0
                self.balls[0][1] = float(self.court_h - 3)
            return

        # Actualizar capsulas que caen
        pad_y = self.court_h - 2
        kept_caps = []
        for cap in self.capsules:
            cap[1] += 7.5 * dt
            cx, cy, kind, ccol, clbl = cap
            if int(round(cy)) == pad_y and self.pad_x - 1.0 <= cx <= self.pad_x + self.pad_w:
                self.apply_capsule(kind, ccol, clbl, now)
            elif cy < self.court_h:
                kept_caps.append(cap)
        self.capsules = kept_caps

        # Actualizar todas las bolas activas
        alive_balls = []
        for ball in self.balls:
            bx, by, vx, vy, bcol = ball
            steps = max(1, int(max(abs(vx * dt), abs(vy * dt)) * 1.6) + 1)
            sdt = dt / steps
            lost = False
            for _ in range(steps):
                prev_x, prev_y = bx, by
                bx += vx * sdt
                by += vy * sdt

                if bx <= 0.5:
                    bx = 0.5
                    vx = abs(vx)
                elif bx >= self.court_w - 1.5:
                    bx = self.court_w - 1.5
                    vx = -abs(vx)
                if by <= 0.5:
                    by = 0.5
                    vy = abs(vy)

                # Rebote con paleta Vaus (fila court_h - 2)
                if vy > 0 and pad_y - 0.75 <= by <= pad_y + 0.45:
                    if self.pad_x - 0.8 <= bx <= self.pad_x + self.pad_w + 0.2:
                        rel = ((bx - self.pad_x) / max(1.0, float(self.pad_w))) * 2.0 - 1.0
                        rel = max(-0.92, min(0.92, rel))
                        spd = min(38.0, math.hypot(vx * 0.72, vy * 1.25) * 1.015 + 0.2)
                        vx = spd * 1.35 * math.sin(rel * 1.05)
                        vy = -max(8.5, abs(spd * 0.65 * math.cos(rel * 0.85)))
                        by = pad_y - 0.8

                # Colision con ladrillos arcoiris
                ibx, iby = int(round(bx)), int(round(by))
                hit_brick = None
                for br in self.bricks:
                    if br["y"] == iby and br["x"] <= ibx < br["x"] + br["w"]:
                        hit_brick = br
                        break
                if hit_brick is not None:
                    if int(round(prev_y)) != hit_brick["y"]:
                        vy = -vy
                    else:
                        vx = -vx
                    hit_brick["hp"] -= 1
                    self.add_sparks(ibx, iby, hit_brick["bg"])
                    if hit_brick["hp"] <= 0:
                        self.bricks.remove(hit_brick)
                        self.score += hit_brick["pts"]
                        reward_pet_arcade(self.save, 1.0)
                        self.check_record()
                        if len(self.capsules) < 3 and random.random() < 0.22:
                            kind, ccol, clbl = random.choice(ARKANOID_CAPSULES)
                            self.capsules.append([float(ibx), float(iby), kind, ccol, clbl])
                    else:
                        self.score += 5
                        self.check_record()

                if by >= self.court_h - 0.2:
                    lost = True
                    break

            if not lost:
                alive_balls.append([bx, by, vx, vy, bcol])

        self.balls = alive_balls
        if not self.bricks:
            self.score += 100 * self.level
            self.level += 1
            self.flash_msg = f"¡¡Nivel {self.level}!! +Bono"
            self.flash_col = 46
            self.flash_until = now + 1.5
            reward_pet_arcade(self.save, 5.0)
            self.check_record()
            self.capsules.clear()
            self.build_bricks()
            self.dock_ball()
            return

        if not self.balls:
            self.lives -= 1
            self.capsules.clear()
            if self.lives <= 0:
                self.game_over = True
                self.check_record()
                self.host.save_game()
            else:
                self.flash_msg = f"Bola perdida · Vidas: {self.lives}"
                self.flash_col = 203
                self.flash_until = now + 1.0
                self.dock_ball()

    def handle_input(self, key, now):
        if key == "ESC":
            return False
        if self.game_over:
            if key in ("ENTER", "r", "R", " "):
                self.reset_game()
            return True
        if key in ("p", "P"):
            self.paused = not self.paused
            return True
        if key in ("r", "R"):
            self.reset_game()
            return True
        step_x = 4.0 if self.court_w >= 48 else 3.0
        if key in ("LEFT", "a", "A"):
            self.pad_x = max(0.0, self.pad_x - step_x)
        elif key in ("RIGHT", "d", "D"):
            self.pad_x = min(float(self.court_w - self.pad_w), self.pad_x + step_x)
        elif key in (" ", "UP", "w", "W", "ENTER"):
            if self.paused:
                self.paused = False
            elif not self.launched:
                self.launch_ball()
        return True

    def render(self, now):
        size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        cols, rows = size.columns, size.lines
        if size != self.term_size:
            self.term_size = size
            clear_screen()

        too_small, cw, ch, side_panel = self.compute_layout(cols, rows)
        if too_small:
            self.paused = True
            draw(center_block([
                fg(214) + BOLD + "CONSOLA RETRO · BREAKOUT / ARKANOID" + RESET,
                f"Ventana pequeña ({cols}x{rows}). Usa al menos {self.MIN_TERM_W}x{self.MIN_TERM_H}.",
            ], cols, rows))
            return

        self.adapt_court(cw, ch)
        canvas = make_arcade_canvas(self.court_w, self.court_h, bg(233))

        # Dibujar ladrillos arcoiris
        for br in self.bricks:
            bw = br["w"]
            fill_ch = "=" if br["hp"] == br["max_hp"] else "-"
            txt = "[" + fill_ch * max(1, bw - 3) + "] " if bw >= 5 else "[" + fill_ch * max(1, bw - 2) + "]"
            bstyle = bg(br["bg"]) + fg(br["fg"]) + BOLD
            canvas_put(canvas, br["x"], br["y"], txt[:bw - 1], bstyle)
            if br["x"] + bw - 1 < self.court_w:
                canvas[br["y"]][br["x"] + bw - 1] = (" ", ARCADE_BG)

        # Capsulas de poder cayendo
        for cx, cy, kind, ccol, _ in self.capsules:
            canvas_put(canvas, int(round(cx)) - 1, int(round(cy)), f"[{kind}]", bg(ccol) + fg(16) + BOLD)

        # Chispas de colores al romper ladrillos
        for sx, sy, scol, _ in self.sparks:
            canvas_put(canvas, sx, sy, "*", ARCADE_BG + fg(scol) + BOLD)

        # Nave/Paleta Vaus con bordes rojos/ambar y nucleo cian
        px = int(round(self.pad_x))
        py = self.court_h - 2
        canvas_put(canvas, px, py, "◄", bg(196) + fg(226) + BOLD)
        if self.pad_w > 2:
            core_col = 39 if self.expand_until else 45
            canvas_put(canvas, px + 1, py, "═" * (self.pad_w - 2), bg(core_col) + fg(255) + BOLD)
        canvas_put(canvas, px + self.pad_w - 1, py, "►", bg(196) + fg(226) + BOLD)

        # Bolas brillantes
        for bx, by, _, _, bcol in self.balls:
            canvas_put(canvas, int(round(bx)), int(round(by)), "●", ARCADE_BG + fg(bcol) + BOLD)

        if not self.launched and not self.game_over and not self.paused:
            msg = "Espacio / ↑ para lanzar"
            canvas_put(canvas, max(1, (self.court_w - len(msg)) // 2), self.court_h - 4, msg, ARCADE_BG + fg(226))

        if self.game_over:
            best = self.save.get("high_scores", {}).get("breakout", 0)
            rec_txt = "¡NUEVO RÉCORD!" if self.new_record else f"Récord: {best} pts"
            canvas_overlay(canvas, 208, [
                fg(208) + BOLD + "¡FIN DE LA PARTIDA!" + RESET,
                COL["text"] + f"Puntaje: {self.score} · Nivel {self.level}" + RESET,
                (fg(82) + BOLD if self.new_record else COL["dim"]) + rec_txt + RESET,
                fg(156) + "Enter/R: otra vez" + RESET,
                COL["dim"] + "Esc: volver" + RESET,
            ])
        elif self.paused:
            canvas_overlay(canvas, 220, [
                fg(220) + BOLD + "❚❚ ARKANOID EN PAUSA" + RESET,
                COL["text"] + "P / Espacio: continuar" + RESET,
                COL["dim"] + "Esc: volver" + RESET,
            ])

        board_lines = canvas_to_lines(canvas, 208)

        if side_panel:
            best = max(self.save.get("high_scores", {}).get("breakout", 0), self.score)
            stat_rows = [
                f" {COL['dim']}PUNTAJE{RESET}  {fg(226) + BOLD}{self.score:>7d}{RESET}",
                f" {COL['dim']}RÉCORD{RESET}   {fg(82) + BOLD}{best:>7d}{RESET}",
                f" {COL['dim']}NIVEL{RESET}    {fg(51) + BOLD}Nv.{self.level:<4d}{RESET}",
                f" {COL['dim']}BLOQUES{RESET}  {fg(208)}{len(self.bricks):>7d}{RESET}",
                f" {COL['dim']}VIDAS{RESET}    {fg(196) + BOLD}{'♥ ' * self.lives}{RESET}",
                "---",
                f" {bg(39) + fg(16) + BOLD}[E]{RESET} Expandir  {bg(201) + fg(16) + BOLD}[M]{RESET} x3",
                f" {bg(46) + fg(16) + BOLD}[V]{RESET} +1 Vida   {bg(226) + fg(16) + BOLD}[B]{RESET} +50",
            ]
            if now < self.flash_until and self.flash_msg:
                stat_rows.append(" " + fg(self.flash_col) + BOLD + self.flash_msg[:24] + RESET)
            ctrl_rows = [
                f" {COL['dim']}←/→ o A/D:{RESET} mover nave",
                f" {COL['dim']}Espacio/↑:{RESET} lanzar bola",
                f" {COL['dim']}P:{RESET} pausa  {COL['dim']}Esc:{RESET} salir",
            ]
            mood = "excited" if (len(self.balls) > 1 or now < self.flash_until) else ("sad" if self.game_over else "happy")
            cheer = "¡¡Multibola!!" if len(self.balls) > 1 else f"¡Rompe todo, {self.save['name']}!"
            panel = build_arcade_side_panel(
                "ARKANOID", 208, 214, stat_rows, ctrl_rows,
                self.pet, self.save, now, len(board_lines), mood, cheer,
            )
            total_w = self.court_w + 2 + 2 + 28
            header = fit_pad(fg(214) + BOLD + f" ◈ CONSOLA RETRO ═ BREAKOUT / ARKANOID ═ Nivel {self.level} " + RESET, total_w)
            footer = fit_pad(" " + COL["dim"] + "Atrapa las cápsulas de colores [E] [M] [V] [B] con tu nave Vaus." + RESET, total_w)
            draw(center_block([header] + [b + "  " + p for b, p in zip(board_lines, panel)] + [footer], cols, rows))
        else:
            box_w = self.court_w + 2
            best = max(self.save.get("high_scores", {}).get("breakout", 0), self.score)
            hdr = fit_pad(
                f"{fg(214) + BOLD}ARKANOID{RESET} Pts:{self.score} Réc:{best} Nv:{self.level} {fg(196)}{'♥' * self.lives}{RESET}",
                box_w,
            )
            ftr = fit_pad(COL["dim"] + "←/→ o A/D mover · Espacio lanzar · P pausa · Esc menú" + RESET, box_w)
            draw(center_block([hdr] + board_lines + [ftr], cols, rows))

    def run(self):
        clear_screen()
        last = last_save = time.monotonic()
        while True:
            pressed = drain_keys(self.keys, 0.025)
            now = time.monotonic()
            for k in pressed:
                if not self.handle_input(k, now):
                    self.host.save_game()
                    clear_screen()
                    return self.best_session_score, self.any_new_record

            dt = min(0.06, max(0.0, now - last))
            last = now
            self.save["play_seconds"] += dt
            apply_needs_tick(self.save, dt * 0.35, is_music_playing=True)
            self.host.music.update(now)
            self.update(dt, now)

            if now - last_save > AUTOSAVE_SECONDS:
                self.host.save_game()
                last_save = now

            self.render(now)


# --------------------------------------------------------------------------
# Juego 4: Space Invaders colorido y responsivo
# --------------------------------------------------------------------------

INVADER_TIERS = [
    (201, ("/oo\\", "\\oo/"), 30),  # Comandante magenta neon
    (51, ("<@@>", "{@@}"), 20),     # Crucero cian electrico
    (82, ("/^^\\", "\\^^/"), 15),   # Vibora verde lima
    (214, ("[~~]", "(~~)"), 10),    # Explorador ambar solar
]


class SpaceInvadersGame:
    """Space Invaders colorido con escudos de energia, OVNI misterioso y diseno responsivo."""

    MIN_TERM_W = 38
    MIN_TERM_H = 15

    def __init__(self, host_game):
        self.host = host_game
        self.keys = host_game.keys
        self.save = host_game.save
        self.pet = host_game.pet
        self.term_size = None
        self.court_w = 58
        self.court_h = 20
        init_size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        _, cw, ch, _ = self.compute_layout(init_size.columns, init_size.lines)
        self.court_w, self.court_h = cw, ch
        self.best_session_score = 0
        self.any_new_record = False
        self.reset_game()

    def compute_layout(self, cols, rows):
        if cols < self.MIN_TERM_W or rows < self.MIN_TERM_H:
            return True, self.court_w, self.court_h, False
        side_panel = cols >= 78 and rows >= 18
        if side_panel:
            cw = max(34, min(78, cols - 28 - 6))
            ch = max(14, min(26, rows - 5))
        else:
            cw = max(30, min(74, cols - 4))
            ch = max(11, min(24, rows - 6))
        return False, cw, ch, side_panel

    def reset_game(self):
        self.score = 0
        self.lives = 3
        self.wave = 1
        self.paused = False
        self.game_over = False
        self.new_record = False
        self.flash_msg = ""
        self.flash_col = 201
        self.flash_until = 0.0
        self.invuln_until = 0.0
        self.ship_x = self.court_w // 2 - 2
        self.player_shots = []
        self.enemy_shots = []
        self.sparks = []
        self.ufo = None  # [x_float, dir]
        self.next_ufo_at = time.monotonic() + 9.0
        self.last_fire_at = 0.0
        self.build_stars()
        self.build_shields()
        self.spawn_wave()

    def build_stars(self):
        rng = random.Random(42)
        self.stars = [
            (rng.randrange(max(1, self.court_w)), rng.randrange(max(1, self.court_h)), rng.choice((237, 239, 60, 96)))
            for _ in range(max(12, (self.court_w * self.court_h) // 35))
        ]

    def build_shields(self):
        self.shields = {}
        sy = self.court_h - 4
        if sy < 7:
            return
        n_bunkers = 4 if self.court_w >= 48 else 3
        span = self.court_w - 8
        for i in range(n_bunkers):
            cx = 4 + int(round((i + 0.5) * span / n_bunkers)) - 2
            for dx in range(5):
                x = cx + dx
                if 1 <= x < self.court_w - 1:
                    self.shields[(x, sy)] = 3
                    if dx in (0, 4) and sy + 1 < self.court_h - 2:
                        self.shields[(x, sy + 1)] = 2

    def spawn_wave(self):
        self.aliens = []
        ncols = max(4, min(9, (self.court_w - 10) // 6))
        nrows = 4 if self.court_h >= 16 else 3
        start_x = max(2, (self.court_w - (ncols * 6 - 2)) // 2)
        for r in range(nrows):
            col_c, sprites, pts = INVADER_TIERS[r % len(INVADER_TIERS)]
            for c in range(ncols):
                self.aliens.append({
                    "x": start_x + c * 6,
                    "y": 2 + r * 2 if self.court_h >= 19 else 2 + r,
                    "col": col_c,
                    "sprites": sprites,
                    "pts": pts,
                })
        self.initial_alien_count = max(1, len(self.aliens))
        self.fleet_dir = 1
        self.anim_frame = 0
        self.next_march = time.monotonic() + 0.55
        self.next_enemy_shot = time.monotonic() + 0.9

    def adapt_court(self, new_w, new_h):
        if (new_w, new_h) == (self.court_w, self.court_h):
            return
        rx = new_w / max(1, self.court_w)
        dy = new_h - self.court_h
        self.court_w, self.court_h = new_w, new_h
        self.ship_x = max(1, min(new_w - 6, int(round(self.ship_x * rx))))
        for a in self.aliens:
            a["x"] = max(1, min(new_w - 5, int(round(a["x"] * rx))))
            a["y"] = max(1, min(new_h - 5, a["y"]))
        new_shields = {}
        for (sx, sy), hp in self.shields.items():
            nx = max(1, min(new_w - 2, int(round(sx * rx))))
            ny = max(4, min(new_h - 3, sy + dy))
            new_shields[(nx, ny)] = hp
        self.shields = new_shields
        self.build_stars()

    def check_record(self):
        hs = self.save.setdefault("high_scores", {})
        if self.score > hs.get("invaders", 0):
            hs["invaders"] = self.score
            self.new_record = True
            self.any_new_record = True
        self.best_session_score = max(self.best_session_score, self.score)

    def add_explosion(self, x, y, col):
        until = time.monotonic() + 0.25
        for dx, dy, ch in ((-1, 0, "*"), (0, 0, "#"), (1, 0, "*"), (0, -1, "+"), (0, 1, "+")):
            self.sparks.append([x + dx, y + dy, col, ch, until])

    def march_interval(self):
        ratio = len(self.aliens) / float(self.initial_alien_count)
        base = max(0.11, 0.48 * ratio + 0.08 - (self.wave - 1) * 0.03)
        return max(0.08, base)

    def fire_laser(self, now):
        if len(self.player_shots) >= 3 or now - self.last_fire_at < 0.14:
            return
        self.last_fire_at = now
        self.player_shots.append([float(self.ship_x + 2), float(self.court_h - 3)])

    def update(self, dt, now):
        self.sparks = [s for s in self.sparks if now < s[4]]
        if self.paused or self.game_over:
            return

        # Aparicion y movimiento del OVNI misterioso
        if self.ufo is None and now >= self.next_ufo_at and self.court_h >= 14:
            d = random.choice((-1, 1))
            ux = 0.0 if d == 1 else float(self.court_w - 5)
            self.ufo = [ux, d]
        elif self.ufo is not None:
            self.ufo[0] += self.ufo[1] * 14.0 * dt
            if self.ufo[0] < -5 or self.ufo[0] > self.court_w + 1:
                self.ufo = None
                self.next_ufo_at = now + random.uniform(10.0, 16.0)

        # Disparos del jugador subiendo
        kept_pshots = []
        for shot in self.player_shots:
            prev_y = int(round(shot[1]))
            shot[1] -= 26.0 * dt
            cur_y = int(round(shot[1]))
            sx = int(round(shot[0]))
            consumed = False
            for cy in range(prev_y, cur_y - 1, -1):
                if (sx, cy) in self.shields:
                    self.shields[(sx, cy)] -= 1
                    if self.shields[(sx, cy)] <= 0:
                        del self.shields[(sx, cy)]
                    consumed = True
                    break
                if self.ufo is not None and cy == 1:
                    ux = int(round(self.ufo[0]))
                    if ux <= sx <= ux + 4:
                        self.score += 100
                        self.flash_msg = "¡¡OVNI MISTERIOSO +100!!"
                        self.flash_col = 226
                        self.flash_until = now + 1.4
                        self.add_explosion(sx, 1, 196)
                        self.ufo = None
                        self.next_ufo_at = now + random.uniform(11.0, 17.0)
                        reward_pet_arcade(self.save, 3.0)
                        self.check_record()
                        consumed = True
                        break
                hit_a = None
                for a in self.aliens:
                    if a["y"] == cy and a["x"] <= sx <= a["x"] + 3:
                        hit_a = a
                        break
                if hit_a is not None:
                    self.aliens.remove(hit_a)
                    self.score += hit_a["pts"]
                    self.add_explosion(hit_a["x"] + 1, hit_a["y"], hit_a["col"])
                    reward_pet_arcade(self.save, 0.8)
                    self.check_record()
                    consumed = True
                    break
            if not consumed and shot[1] >= 0.0:
                kept_pshots.append(shot)
        self.player_shots = kept_pshots

        if not self.aliens:
            self.score += 100 * self.wave
            self.wave += 1
            self.flash_msg = f"¡¡Oleada {self.wave}!! +Bono"
            self.flash_col = 82
            self.flash_until = now + 1.5
            self.enemy_shots.clear()
            self.player_shots.clear()
            reward_pet_arcade(self.save, 5.0)
            self.check_record()
            self.build_shields()
            self.spawn_wave()
            return

        # Marcha sincronizada del escuadron alienigena
        if now >= self.next_march:
            self.anim_frame = 1 - self.anim_frame
            min_x = min(a["x"] for a in self.aliens)
            max_x = max(a["x"] + 3 for a in self.aliens)
            if (self.fleet_dir > 0 and max_x + 2 >= self.court_w - 1) or (self.fleet_dir < 0 and min_x - 2 <= 0):
                self.fleet_dir = -self.fleet_dir
                for a in self.aliens:
                    a["y"] += 1
                    for dx in range(4):
                        self.shields.pop((a["x"] + dx, a["y"]), None)
            else:
                for a in self.aliens:
                    a["x"] += self.fleet_dir * 2
            self.next_march = now + self.march_interval()

            if any(a["y"] >= self.court_h - 2 for a in self.aliens):
                self.lives = 0
                self.game_over = True
                self.check_record()
                self.host.save_game()
                return

        # Disparos de plasma alienigena
        if now >= self.next_enemy_shot and self.aliens and len(self.enemy_shots) < 4 + min(3, self.wave):
            by_col = {}
            for a in self.aliens:
                col_key = a["x"] // 4
                if col_key not in by_col or a["y"] > by_col[col_key]["y"]:
                    by_col[col_key] = a
            shooter = random.choice(list(by_col.values()))
            self.enemy_shots.append([float(shooter["x"] + 1), float(shooter["y"] + 1), shooter["col"]])
            self.next_enemy_shot = now + max(0.32, 0.95 - self.wave * 0.08)

        ship_y = self.court_h - 2
        kept_eshots = []
        for es in self.enemy_shots:
            prev_y = int(round(es[1]))
            es[1] += 13.5 * dt
            cur_y = int(round(es[1]))
            ex = int(round(es[0]))
            hit = False
            for cy in range(prev_y, cur_y + 1):
                if (ex, cy) in self.shields:
                    self.shields[(ex, cy)] -= 1
                    if self.shields[(ex, cy)] <= 0:
                        del self.shields[(ex, cy)]
                    self.add_explosion(ex, cy, 46)
                    hit = True
                    break
                if cy == ship_y and self.ship_x <= ex <= self.ship_x + 4 and now >= self.invuln_until:
                    self.lives -= 1
                    self.invuln_until = now + 1.4
                    self.add_explosion(self.ship_x + 2, ship_y, 196)
                    hit = True
                    if self.lives <= 0:
                        self.game_over = True
                        self.check_record()
                        self.host.save_game()
                    else:
                        self.flash_msg = f"¡Impacto! Escudo: {self.lives} ♥"
                        self.flash_col = 196
                        self.flash_until = now + 1.1
                    break
            if not hit and es[1] < self.court_h:
                kept_eshots.append(es)
        self.enemy_shots = kept_eshots

    def handle_input(self, key, now):
        if key == "ESC":
            return False
        if self.game_over:
            if key in ("ENTER", "r", "R"):
                self.reset_game()
            return True
        if key in ("p", "P"):
            self.paused = not self.paused
            return True
        if key in ("r", "R"):
            self.reset_game()
            return True
        if key in ("LEFT", "a", "A"):
            self.ship_x = max(1, self.ship_x - 3)
        elif key in ("RIGHT", "d", "D"):
            self.ship_x = min(self.court_w - 6, self.ship_x + 3)
        elif key in (" ", "UP", "w", "W", "ENTER"):
            if self.paused:
                self.paused = False
            else:
                self.fire_laser(now)
        return True

    def render(self, now):
        size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        cols, rows = size.columns, size.lines
        if size != self.term_size:
            self.term_size = size
            clear_screen()

        too_small, cw, ch, side_panel = self.compute_layout(cols, rows)
        if too_small:
            self.paused = True
            draw(center_block([
                fg(201) + BOLD + "CONSOLA RETRO · SPACE INVADERS" + RESET,
                f"Ventana pequeña ({cols}x{rows}). Usa al menos {self.MIN_TERM_W}x{self.MIN_TERM_H}.",
            ], cols, rows))
            return

        self.adapt_court(cw, ch)
        canvas = make_arcade_canvas(self.court_w, self.court_h, bg(233))

        # Fondo estelar centelleante
        for i, (sx, sy, scol) in enumerate(self.stars):
            if 0 <= sx < self.court_w and 0 <= sy < self.court_h:
                ch_star = "·" if (int(now * 2) + i) % 5 else "."
                canvas_put(canvas, sx, sy, ch_star, ARCADE_BG + fg(scol))

        # OVNI misterioso multicolor
        if self.ufo is not None:
            ux = int(round(self.ufo[0]))
            ucol = 196 if int(now * 8) % 2 == 0 else 226
            canvas_put(canvas, ux, 1, "<=O=>", ARCADE_BG + fg(ucol) + BOLD)

        # Escuadron alienigena multicolor animado
        for a in self.aliens:
            spr = a["sprites"][self.anim_frame]
            canvas_put(canvas, a["x"], a["y"], spr, ARCADE_BG + fg(a["col"]) + BOLD)

        # Escudos esmeralda destructibles
        for (bx, by), hp in self.shields.items():
            bch, bcol = {3: ("█", 46), 2: ("▓", 40), 1: ("▒", 28)}.get(hp, ("░", 22))
            canvas_put(canvas, bx, by, bch, ARCADE_BG + fg(bcol) + BOLD)

        # Disparos laser del jugador (amarillo/cian brillante) y plasma enemigo
        for px, py in self.player_shots:
            canvas_put(canvas, int(round(px)), int(round(py)), "│", ARCADE_BG + fg(226) + BOLD)
        for ex, ey, ecol in self.enemy_shots:
            pch = "v" if int(now * 10) % 2 == 0 else ":"
            canvas_put(canvas, int(round(ex)), int(round(ey)), pch, ARCADE_BG + fg(ecol) + BOLD)

        # Explosiones de colores
        for sx, sy, scol, sch, _ in self.sparks:
            canvas_put(canvas, sx, sy, sch, ARCADE_BG + fg(scol) + BOLD)

        # Nave estelar del jugador /=A=\
        if not self.game_over:
            blink_off = now < self.invuln_until and int(now * 14) % 2 == 0
            if not blink_off:
                sy = self.court_h - 2
                canvas_put(canvas, self.ship_x, sy, "/", ARCADE_BG + fg(51) + BOLD)
                canvas_put(canvas, self.ship_x + 1, sy, "=", ARCADE_BG + fg(201) + BOLD)
                canvas_put(canvas, self.ship_x + 2, sy, "A", ARCADE_BG + fg(226) + BOLD)
                canvas_put(canvas, self.ship_x + 3, sy, "=", ARCADE_BG + fg(201) + BOLD)
                canvas_put(canvas, self.ship_x + 4, sy, "\\", ARCADE_BG + fg(51) + BOLD)

        if self.game_over:
            best = self.save.get("high_scores", {}).get("invaders", 0)
            rec_txt = "¡NUEVO RÉCORD!" if self.new_record else f"Récord: {best} pts"
            canvas_overlay(canvas, 201, [
                fg(201) + BOLD + "¡INVASIÓN COMPLETADA!" + RESET,
                COL["text"] + f"Puntaje: {self.score} · Oleada {self.wave}" + RESET,
                (fg(82) + BOLD if self.new_record else COL["dim"]) + rec_txt + RESET,
                fg(156) + "Enter/R: reintentar" + RESET,
                COL["dim"] + "Esc: volver" + RESET,
            ])
        elif self.paused:
            canvas_overlay(canvas, 220, [
                fg(220) + BOLD + "❚❚ INVADERS EN PAUSA" + RESET,
                COL["text"] + "P: continuar" + RESET,
                COL["dim"] + "Esc: volver" + RESET,
            ])

        board_lines = canvas_to_lines(canvas, 201)

        if side_panel:
            best = max(self.save.get("high_scores", {}).get("invaders", 0), self.score)
            stat_rows = [
                f" {COL['dim']}PUNTAJE{RESET}  {fg(82) + BOLD}{self.score:>7d}{RESET}",
                f" {COL['dim']}RÉCORD{RESET}   {fg(226) + BOLD}{best:>7d}{RESET}",
                f" {COL['dim']}OLEADA{RESET}   {fg(51) + BOLD}#{self.wave:<6d}{RESET}",
                f" {COL['dim']}ALIENS{RESET}   {fg(201)}{len(self.aliens):>7d}{RESET}",
                f" {COL['dim']}VIDAS{RESET}    {fg(196) + BOLD}{'♥ ' * self.lives}{RESET}",
                "---",
                f" {fg(201) + BOLD}/oo\\{RESET} +30   {fg(51) + BOLD}<@@>{RESET} +20",
                f" {fg(82) + BOLD}/^^\\{RESET} +15   {fg(196) + BOLD}<=O=>{RESET} +100",
            ]
            if now < self.flash_until and self.flash_msg:
                stat_rows.append(" " + fg(self.flash_col) + BOLD + self.flash_msg[:24] + RESET)
            ctrl_rows = [
                f" {COL['dim']}←/→ o A/D:{RESET} mover nave",
                f" {COL['dim']}Espacio/↑/W:{RESET} disparar",
                f" {COL['dim']}P:{RESET} pausa  {COL['dim']}Esc:{RESET} salir",
            ]
            mood = "excited" if (self.ufo is not None or now < self.flash_until) else ("sad" if self.game_over else "happy")
            cheer = "¡¡Mira el OVNI!!" if self.ufo is not None else f"¡Piu piu, {self.save['name']}!"
            panel = build_arcade_side_panel(
                "SPACE INVADERS", 201, 141, stat_rows, ctrl_rows,
                self.pet, self.save, now, len(board_lines), mood, cheer,
            )
            total_w = self.court_w + 2 + 2 + 28
            header = fit_pad(fg(201) + BOLD + f" ◈ CONSOLA RETRO ═ SPACE INVADERS ═ Oleada {self.wave} " + RESET, total_w)
            footer = fit_pad(" " + COL["dim"] + "Dispara con Espacio / ↑ / W · Cúbrete tras los escudos verdes." + RESET, total_w)
            draw(center_block([header] + [b + "  " + p for b, p in zip(board_lines, panel)] + [footer], cols, rows))
        else:
            box_w = self.court_w + 2
            best = max(self.save.get("high_scores", {}).get("invaders", 0), self.score)
            hdr = fit_pad(
                f"{fg(201) + BOLD}INVADERS{RESET} Pts:{self.score} Réc:{best} Ol:{self.wave} {fg(196)}{'♥' * self.lives}{RESET}",
                box_w,
            )
            ftr = fit_pad(COL["dim"] + "←/→ o A/D nave · Espacio/↑ láser · P pausa · Esc menú" + RESET, box_w)
            draw(center_block([hdr] + board_lines + [ftr], cols, rows))

    def run(self):
        clear_screen()
        last = last_save = time.monotonic()
        while True:
            pressed = drain_keys(self.keys, 0.025)
            now = time.monotonic()
            for k in pressed:
                if not self.handle_input(k, now):
                    self.host.save_game()
                    clear_screen()
                    return self.best_session_score, self.any_new_record

            dt = min(0.06, max(0.0, now - last))
            last = now
            self.save["play_seconds"] += dt
            apply_needs_tick(self.save, dt * 0.35, is_music_playing=True)
            self.host.music.update(now)
            self.update(dt, now)

            if now - last_save > AUTOSAVE_SECONDS:
                self.host.save_game()
                last_save = now

            self.render(now)


def _mini_crt_preview(game_id, now):
    """Genera 2 filas coloridas de 7 columnas para la mini TV del selector de cartuchos."""
    step = int(now * 3.5)
    if game_id == "pong":
        bx = [1, 2, 3, 4, 5, 4, 3, 2][step % 8]
        by = [0, 0, 1, 1, 0, 0, 1, 1][step % 8]
        rows = []
        for r in (0, 1):
            line = ""
            for c in range(7):
                if c == 0 and r == (0 if step % 4 < 2 else 1):
                    line += bg(16) + fg(51) + BOLD + "█" + RESET
                elif c == 6 and r == by:
                    line += bg(16) + fg(201) + BOLD + "█" + RESET
                elif c == bx and r == by:
                    line += bg(16) + fg(226) + BOLD + "●" + RESET
                elif c == 3:
                    line += bg(16) + fg(141) + "┊" + RESET
                else:
                    line += bg(16) + " " + RESET
            rows.append(line)
        return rows
    if game_id == "breakout":
        brick_cols = (196, 208, 226, 46, 51, 201, 220)
        row0 = "".join(bg(brick_cols[c]) + fg(16) + BOLD + "=" + RESET for c in range(7))
        px = [1, 2, 3, 4, 3, 2][step % 6]
        row1 = ""
        for c in range(7):
            if c == px:
                row1 += bg(16) + fg(226) + BOLD + "●" + RESET
            elif px - 1 <= c <= px + 1:
                row1 += bg(16) + fg(51) + BOLD + "═" + RESET
            else:
                row1 += bg(16) + " " + RESET
        return [row0, row1]
    if game_id == "invaders":
        a_off = step % 2
        row0 = bg(16) + (" " * a_off) + fg(201) + BOLD + "v" + fg(51) + " @" + fg(82) + " w" + (" " * (2 - a_off)) + RESET
        sx = [1, 2, 3, 4, 3, 2][step % 6]
        row1 = ""
        for c in range(7):
            if c == sx:
                row1 += bg(16) + fg(226) + BOLD + "A" + RESET
            elif c == sx - 1:
                row1 += bg(16) + fg(51) + "/" + RESET
            elif c == sx + 1:
                row1 += bg(16) + fg(51) + "\\" + RESET
            else:
                row1 += bg(16) + " " + RESET
        return [row0, row1]
    crt = CRT_SNAKE_FRAMES[step % len(CRT_SNAKE_FRAMES)]
    out = []
    for dy in (0, 1):
        seg = ""
        for ch in crt[dy]:
            c = COL["crt_fruit"] if ch == "•" else (COL["crt"] if ch != " " else COL["crt_bg"])
            seg += c + ch + RESET
        out.append(seg)
    return out


def run_games_menu(host_game):
    """Menu retro responsivo con la lista de juegos disponibles en la consola."""
    sel = 0
    items = list(ARCADE_GAMES) + [{"id": "back", "title": "Volver", "subtitle": "Regresar con tu mascota", "color": 219}]
    term_size = None
    last = time.monotonic()
    clear_screen()

    game_runners = {
        "snake": ("Snake", SnakeGame),
        "pong": ("Pong", PongGame),
        "breakout": ("Arkanoid", BreakoutGame),
        "invaders": ("Space Invaders", SpaceInvadersGame),
    }

    while True:
        now = time.monotonic()
        dt = min(1.0, max(0.0, now - last))
        last = now
        host_game.save["play_seconds"] += dt
        apply_needs_tick(host_game.save, dt * 0.35, is_music_playing=host_game.music.playing)
        host_game.music.update(now)

        size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        cols, rows = size.columns, size.lines
        if size != term_size:
            term_size = size
            clear_screen()

        hs = host_game.save.get("high_scores", {})
        cur_item = items[sel]
        accent_col = cur_item.get("color", 45)

        def record_summary(gid):
            if gid == "snake":
                return f"{fg(226) + BOLD}Récord: {hs.get('snake', 0)} pts{RESET}   {COL['dim']}Mejor largo: {hs.get('snake_len', 3)}{RESET}"
            if gid == "pong":
                return (
                    f"{fg(226) + BOLD}vs Mascota: {hs.get('pong', 0)} pts{RESET}"
                    f"   {fg(201)}Co-op 2J: {hs.get('pong_coop', 0)} pts{RESET}"
                )
            if gid == "breakout":
                return f"{fg(226) + BOLD}Récord: {hs.get('breakout', 0)} pts{RESET}"
            if gid == "invaders":
                return f"{fg(226) + BOLD}Récord: {hs.get('invaders', 0)} pts{RESET}"
            return ""

        box_w = max(38, min(94, cols - 2))
        inner = box_w - 2
        bcol = fg(accent_col) + BOLD
        top = bcol + "╔" + "═" * inner + "╗" + RESET
        sep = bcol + "╠" + "═" * inner + "╣" + RESET
        bot = bcol + "╚" + "═" * inner + "╝" + RESET

        def b_row(txt=""):
            return bcol + "║" + RESET + fit_pad(txt, inner) + bcol + "║" + RESET

        lines = [
            top,
            b_row(" " + fg(accent_col) + BOLD + "◈ CONSOLA RETRO DE TERMINOCHI ═ LISTA DE JUEGOS" + RESET),
            sep,
        ]

        wide = inner >= 74 and rows >= 19
        if wide:
            left_w = 34
            right_w = inner - left_w - 3
            compact_list = rows < 24
            left_rows = [COL["dim"] + " Selecciona un cartucho:" + RESET, ""]
            for idx, item in enumerate(items):
                active = idx == sel
                ic = item.get("color", 82)
                prefix = " ▸ " if active else "   "
                if item["id"] == "back":
                    label = f"{prefix}↩ Volver"
                    styled = (bg(219) + fg(16) + BOLD + fit_pad(label, left_w - 2) + RESET
                              if active else COL["dim"] + label + RESET)
                else:
                    label = f"{prefix}{idx + 1}. {item['title']}"
                    styled = (bg(ic) + fg(16) + BOLD + fit_pad(label, left_w - 2) + RESET
                              if active else fg(ic) + BOLD + label + RESET)
                left_rows.append(" " + styled)
                if item["id"] != "back" and not compact_list:
                    left_rows.append("    " + COL["dim"] + item["subtitle"][:left_w - 5] + RESET)

            right_rows = []
            if cur_item["id"] == "back":
                right_rows.append(fg(219) + BOLD + "Volver a Terminochi" + RESET)
                right_rows.append("")
                right_rows.append(COL["text"] + f"Regresa a cuidar a {host_game.save['name']}." + RESET)
            else:
                right_rows.append(
                    fg(accent_col) + BOLD + f"Cartucho #{sel + 1}: {cur_item['title']}" + RESET
                    + "  " + fg(213) + f"[{cur_item['tag']}]" + RESET
                )
                right_rows.append(record_summary(cur_item["id"]))
                right_rows.append("")
                crt_rows = _mini_crt_preview(cur_item["id"], now)
                right_rows.append(COL["console"] + "  .=========." + RESET)
                right_rows.append(COL["console"] + "  |" + RESET + crt_rows[0] + COL["console"] + "|o|" + RESET)
                right_rows.append(COL["console"] + "  |" + RESET + crt_rows[1] + COL["console"] + "|=|" + RESET)
                right_rows.append(COL["console"] + "  '========='" + RESET)
                right_rows.append("")
                for wline in textwrap.wrap(cur_item["desc"], max(20, right_w - 2))[:4]:
                    right_rows.append(COL["text"] + wline + RESET)
                right_rows.append("")
                for cline in textwrap.wrap(cur_item["controls"], max(20, right_w - 2))[:2]:
                    right_rows.append(COL["dim"] + cline + RESET)

            n_rows = max(len(left_rows), len(right_rows))
            left_rows += [""] * (n_rows - len(left_rows))
            right_rows += [""] * (n_rows - len(right_rows))
            for lr, rr in zip(left_rows, right_rows):
                lines.append(
                    b_row(fit_pad(lr, left_w) + COL["dim"] + " │ " + RESET + fit_pad(rr, right_w))
                )
        else:
            for idx, item in enumerate(items):
                active = idx == sel
                ic = item.get("color", 82)
                if item["id"] == "back":
                    txt = " ▸ Volver " if active else "   Volver"
                    lines.append(b_row(" " + (bg(219) + fg(16) + BOLD + txt + RESET if active else COL["dim"] + txt + RESET)))
                else:
                    txt = f" ▸ {idx + 1}. {item['title']} · {item['subtitle']} " if active else f"   {idx + 1}. {item['title']}"
                    lines.append(b_row(" " + (bg(ic) + fg(16) + BOLD + txt[:inner - 2] + RESET if active else fg(ic) + BOLD + txt + RESET)))
            lines.append(sep)
            if cur_item["id"] != "back":
                lines.append(b_row(" " + record_summary(cur_item["id"])))
                if rows >= 17:
                    for wline in textwrap.wrap(cur_item["desc"], max(20, inner - 3))[:2]:
                        lines.append(b_row(" " + COL["text"] + wline + RESET))
            else:
                lines.append(b_row(" " + COL["dim"] + f"Regresar con {host_game.save['name']}." + RESET))

        lines.append(sep)
        lines.append(b_row(" " + COL["dim"] + "↑/↓ elegir juego · Enter iniciar · Esc volver" + RESET))
        lines.append(bot)
        draw(center_block(lines, cols, rows))

        key = host_game.keys.get_key(0.08)
        if key in ("UP", "LEFT", "w", "W", "a", "A"):
            sel = (sel - 1) % len(items)
        elif key in ("DOWN", "RIGHT", "s", "S", "d", "D"):
            sel = (sel + 1) % len(items)
        elif key == "ESC":
            clear_screen()
            return None
        elif key == "ENTER":
            picked = items[sel]["id"]
            if picked == "back":
                clear_screen()
                return None
            if picked in game_runners:
                glabel, gcls = game_runners[picked]
                instance = gcls(host_game)
                score, beat = instance.run()
                term_size = None
                last = time.monotonic()
                if score > 0:
                    host_game.last_arcade_result = (glabel, score, beat)




# --------------------------------------------------------------------------
# Juego principal
# --------------------------------------------------------------------------

MAIN_BUTTONS = ["Comer", "Acariciar", "Pelota", "Jugar", "Lugar", "Música", "Salir"]
BUTTON_HELP = {
    "Comer": "Elige una fruta o verdura para darle de comer.",
    "Acariciar": "Dale cariñitos: sube su felicidad.",
    "Pelota": "Jueguen con la pelota (sube la felicidad, gasta energía).",
    "Jugar": "Consola retro: juega Snake, Pong (vs mascota o 2J), Arkanoid o Space Invaders.",
    "Lugar": "Cambia entre el jardín (divertido) y la habitación (descanso).",
    "Música": "Reproductor: carga tu carpeta 'music' y FreePlay automáticamente.",
    "Salir": "Guarda la partida y cierra el juego.",
}
INNER = SCENE_W
MIN_COLS, MIN_ROWS = INNER + 2, 29
MIN_RESP_COLS, MIN_RESP_ROWS = 54, 19
AUTOSAVE_SECONDS = 20  # las acciones y la salida guardan al instante
SIDE = COL["border"] + "║" + RESET
HR_MID = COL["border"] + "╠" + "═" * INNER + "╣" + RESET
STATS_W = 40
BOX_W = INNER - STATS_W - 2
BOX_BOTTOM = COL["dim"] + "└" + "─" * (BOX_W - 2) + "┘" + RESET


def mmss(ms):
    s = int(ms // 1000)
    return f"{s // 60:02d}:{s % 60:02d}"


class Game:
    def __init__(self, keys, save):
        self.keys = keys
        self.save = save
        self.pet = PETS[save["species"]]
        self.music = MusicPlayer()
        self.mode = "main"  # main | food | bowl | music
        self.sel = 0
        self.food_sel = 0
        self.bowl_sel = 0
        self.music_sel = 1
        self.action = None  # dict: kind, start, end, ...
        self.last_arcade_result = None
        self.msg_text = ""
        if save["play_seconds"] > 1:
            greeting = (needs_greeting(save) if save.get("mode") == "needs"
                        else f"¡Hola de nuevo, {save['name']}!")
        else:
            greeting = f"¡{save['name']} acaba de nacer! Cuídalo mucho."
        if self.music.freeplay_count:
            greeting += f" ♪ FreePlay conectado ({self.music.freeplay_count} canciones)."
        self.say(greeting)
        self.running = True
        self.last_song = None
        self.complained_song = None
        self.next_music_complaint = 0.0
        self.term_size = None

    # ---------- estado ----------

    def say(self, text):
        """Guarda el mensaje y genera su version envuelta para el ancho estandar."""
        self.msg_text = text
        wrapped = textwrap.wrap(text, INNER - 2)[:2]
        wrapped += [""] * (2 - len(wrapped))
        self.msg_lines = [self.border(" " + COL["text"] + w + RESET) for w in wrapped]

    def format_msg_lines(self, inner_w, msg_h=2):
        wrapped = textwrap.wrap(self.msg_text, max(20, inner_w - 2))[:msg_h]
        wrapped += [""] * (msg_h - len(wrapped))
        return [self.border(" " + COL["text"] + w + RESET, inner_w) for w in wrapped]

    def start_action(self, kind, duration, **data):
        now = time.monotonic()
        self.action = dict(kind=kind, start=now, end=now + duration, **data)

    def tick(self, dt, now):
        s = self.save
        s["play_seconds"] += dt
        ate_fruit = apply_needs_tick(s, dt, is_music_playing=self.music.playing)
        if s.get("left_home"):
            self.running = False
            return
        if ate_fruit:
            rem = len(s.get("stocked_food") or [])
            self.say(f"¡Ñam! {s['name']} se comió la {ate_fruit.lower()} que le dejaste (quedan {rem}).")

        # Jugar a la pelota mas de 1 minuto reduce la terquedad
        if s.get("mode") == "needs" and self.action and self.action["kind"] == "ball":
            prev = s.get("ball_play_seconds", 0.0)
            s["ball_play_seconds"] = prev + dt
            if s["ball_play_seconds"] >= 60.0 and s.get("stubbornness", 0.0) > 0.0:
                if prev < 60.0:
                    s["stubbornness"] = max(0.0, s["stubbornness"] - 30.0)
                    self.say(f"¡Qué divertido! Jugar más de 1 minuto le quitó lo terco a {s['name']}.")
                else:
                    s["stubbornness"] = max(0.0, s["stubbornness"] - dt * 2.0)

        if self.action and now >= self.action["end"]:
            self.action = None

        if self.music.name() != self.last_song and self.music.state != "stopped":
            self.last_song = self.music.name()
            self.say(f"♪ Ahora suena «{self.last_song}» y {s['name']} empieza a bailar.")

        if (s.get("mode") == "needs" and self.music.playing
                and s.get("stubbornness", 0.0) >= 15.0 and not self.action):
            song = self.music.name()
            if song != self.complained_song or now >= self.next_music_complaint:
                self.complained_song = song
                self.next_music_complaint = now + 12.0
                self.say(random.choice(STUBBORN_MUSIC_PHRASES).format(n=s["name"], song=song))

    def save_game(self):
        try:
            write_save(self.save)
        except OSError:
            self.say("No se pudo guardar la partida :(")

    # ---------- acciones ----------

    def feed(self, food):
        name, kind, color, gain = food
        s = self.save
        s["last_interaction"] = time.time()

        # En modo 'needs', darle una fruta extra estando lleno reduce la terquedad
        if s.get("mode") == "needs" and s["food"] >= 95:
            if kind == "fruta" and s.get("stubbornness", 0.0) > 0.0:
                s["stubbornness"] = max(0.0, s["stubbornness"] - 25.0)
                s["happiness"] = clamp(s["happiness"] + 5)
                self.start_action("eat", 2.6, color=color, eyes=("^", "^"), mouth="D", hop=True)
                self.say(f"{s['name']} ya estaba llenito, pero agradece esa {name.lower()} extra... ¡se pone menos terco!")
                self.save_game()
                return

        # Si esta terco, puede rechazar comidas
        if s.get("mode") == "needs" and s.get("stubbornness", 0.0) >= 15.0 and s["food"] < 95:
            if random.random() < min(0.8, s["stubbornness"] / 100.0):
                self.start_action("eat", 2.0, color=color, eyes=(">", "<"), mouth="n", hop=False)
                self.say(f"¡Hmph! {s['name']} está terco y rechazó la {name.lower()}... juega con él primero.")
                self.save_game()
                return

        if s["food"] >= 95:
            rid = "full"
        elif name == s["favorite"]:
            rid = "fav"
        elif name == s["hated"]:
            rid = random.choice(["ugh", "spit"])
        else:
            rid = random.choice(FRUIT_POOL if kind == "fruta" else VEG_POOL)
        text, l, r, m, hap, en = REACTIONS[rid]
        if rid != "full":
            s["food"] = clamp(s["food"] + gain)
            s["starving_seconds"] = 0.0
        s["happiness"] = clamp(s["happiness"] + hap)
        s["energy"] = clamp(s["energy"] + en)
        self.start_action("eat", 2.6, color=color, eyes=(l, r), mouth=m, hop=rid in ("fav", "hop", "power"))
        self.say(f"{s['name']} come {name.lower()}: {text}")
        self.save_game()

    def leave_fruit(self, food):
        name, _, _, _ = food
        s = self.save
        stocked = s.setdefault("stocked_food", [])
        if len(stocked) >= MAX_STOCKED_FRUITS:
            self.say(f"El plato ya tiene el máximo de {MAX_STOCKED_FRUITS} frutas.")
            return
        stocked.append(name)
        s["last_interaction"] = time.time()
        self.say(f"Dejaste {name.lower()} en el plato para cuando no estés ({len(stocked)}/{MAX_STOCKED_FRUITS}).")
        self.save_game()

    def remove_last_fruit(self):
        s = self.save
        stocked = s.setdefault("stocked_food", [])
        if not stocked:
            self.say("El plato ya está vacío.")
            return
        removed = stocked.pop()
        self.say(f"Quitaste {removed.lower()} del plato ({len(stocked)}/{MAX_STOCKED_FRUITS}).")
        self.save_game()

    def caress(self):
        s = self.save
        s["happiness"] = clamp(s["happiness"] + 10)
        s["last_interaction"] = time.time()
        self.start_action("pet", 2.8)
        self.say(f"{s['name']} {random.choice(PET_PHRASES)}... {self.pet['sound']}")
        self.save_game()

    def play_ball(self):
        s = self.save
        if s.get("mode") == "needs" and s["food"] < 15:
            self.say(f"{s['name']} tiene demasiada hambre para jugar... ¡dale algo de comer primero!")
            return
        if s["energy"] < 15:
            self.say(f"{s['name']} está muy cansadito para jugar... llévalo a la habitación a descansar.")
            return
        s["happiness"] = clamp(s["happiness"] + 15)
        cost_en = 6 if s.get("mode") == "needs" else 12
        cost_food = 2 if s.get("mode") == "needs" else 5
        s["energy"] = clamp(s["energy"] - cost_en)
        s["food"] = clamp(s["food"] - cost_food)
        s["last_interaction"] = time.time()
        self.start_action("ball", 10.0)
        self.say(random.choice(BALL_PHRASES).format(n=s["name"]))
        self.save_game()

    def switch_place(self):
        s = self.save
        was_sunny = s.get("sun_seconds", 0.0) >= SUN_WARN_SECONDS
        s["place"] = "habitacion" if s["place"] == "jardin" else "jardin"
        s["last_interaction"] = time.time()
        if s["place"] == "jardin":
            if s.get("mode") == "needs" and s["happiness"] > 85.0 and s.get("stubbornness", 0.0) > 0.0:
                s["stubbornness"] = max(0.0, s["stubbornness"] - 20.0)
                self.say(f"¡Qué lindo paseo! {s['name']} sale feliz al jardín y se le quita lo terco.")
            else:
                self.say(f"{s['name']} sale al jardín a tomar el sol. ¡Aquí se divierte más!")
        else:
            s["sun_seconds"] = 0.0
            if s.get("mode") == "needs" and was_sunny:
                self.say(f"¡Qué fresquito! {s['name']} entra a descansar de tanto sol.")
            else:
                self.say(f"{s['name']} entra a su habitación. Aquí recupera energía.")
        self.save_game()

    def open_arcade(self):
        self.last_arcade_result = None
        self.save["last_interaction"] = time.time()
        run_games_menu(self)
        self.term_size = None
        clear_screen()
        if self.last_arcade_result:
            gname, score, beat = self.last_arcade_result
            if beat:
                self.start_action("cheer", 2.8)
                self.say(f"¡¡Nuevo récord de {score} pts en {gname}!! {self.save['name']} da saltitos de emoción.")
            else:
                self.start_action("cheer", 1.8)
                self.say(f"¡Qué buena partida de {gname} ({score} pts)! {self.save['name']} se divirtió mucho contigo.")
        else:
            self.say(f"{self.save['name']} vuelve de mirar los juegos de la consola retro.")
        self.save_game()

    # ---------- teclado ----------

    def food_menu_labels(self):
        if self.save.get("mode") == "needs":
            return [f[0] for f in FOODS] + ["Dejar fruta", "Volver"]
        return FOOD_LABELS

    def bowl_menu_labels(self):
        return [f[0] for f in FRUITS] + ["Quitar", "Volver"]

    def music_menu_items(self):
        m = self.music
        play = "❚❚ Pausa" if m.playing else "▶ Play"
        shuf = "⇄ Aleatorio" if m.shuffle else "⇄ Orden"
        shuf_help = ("Modo aleatorio activado · Enter para orden normal"
                     if m.shuffle else "Orden normal · Enter para mezclar canciones")
        items = [
            ("prev", "|◀◀ Ant.", "Canción anterior"),
            ("toggle", play, "Reproducir / pausar"),
            ("next", "Sig. ▶▶|", "Canción siguiente"),
            ("shuffle", shuf, shuf_help),
        ]
        if len(m.collections) > 1:
            items.append((
                "list",
                "♪ Lista",
                f"Lista: {m.collection_label()} ({len(m.songs)} canciones) · Enter para cambiar",
            ))
        items.append(("back", "Volver", "Volver al menú"))
        return items

    def handle_key(self, key):
        if self.mode == "main":
            if key == "LEFT":
                self.sel = (self.sel - 1) % len(MAIN_BUTTONS)
            elif key == "RIGHT":
                self.sel = (self.sel + 1) % len(MAIN_BUTTONS)
            elif key == "ENTER":
                choice = MAIN_BUTTONS[self.sel]
                if choice == "Comer":
                    self.mode = "food"
                elif choice == "Acariciar":
                    self.caress()
                elif choice == "Pelota":
                    self.play_ball()
                elif choice == "Jugar":
                    self.open_arcade()
                elif choice == "Lugar":
                    self.switch_place()
                elif choice == "Música":
                    self.music.scan()
                    self.music_sel %= len(self.music_menu_items())
                    self.mode = "music"
                    if not self.music.backend:
                        self.say("No hay reproductor de audio. En Linux instala mpv o ffmpeg (o: pip install pygame).")
                    elif not self.music.songs:
                        if self.music.freeplay_detected:
                            self.say("Tu biblioteca de FreePlay y la carpeta 'music' están vacías.")
                        else:
                            self.say("La carpeta 'music' está vacía. Pon ahí tus canciones (o instala FreePlay).")
                elif choice == "Salir":
                    self.running = False
        elif self.mode == "food":
            labels = self.food_menu_labels()
            total = len(labels)
            if key == "LEFT":
                self.food_sel = (self.food_sel - 1) % total
            elif key == "RIGHT":
                self.food_sel = (self.food_sel + 1) % total
            elif key == "ESC":
                self.mode = "main"
            elif key == "ENTER":
                picked = labels[self.food_sel]
                if picked == "Volver":
                    self.mode = "main"
                elif picked == "Dejar fruta":
                    self.mode = "bowl"
                    self.bowl_sel = 0
                else:
                    self.feed(FOODS[self.food_sel])
        elif self.mode == "bowl":
            labels = self.bowl_menu_labels()
            total = len(labels)
            if key == "LEFT":
                self.bowl_sel = (self.bowl_sel - 1) % total
            elif key == "RIGHT":
                self.bowl_sel = (self.bowl_sel + 1) % total
            elif key == "ESC":
                self.mode = "main"
            elif key == "ENTER":
                picked = labels[self.bowl_sel]
                if picked == "Volver":
                    self.mode = "food"
                elif picked == "Quitar":
                    self.remove_last_fruit()
                else:
                    self.leave_fruit(FRUITS[self.bowl_sel])
        elif self.mode == "music":
            items = self.music_menu_items()
            total = len(items)
            self.music_sel %= total
            if key == "LEFT":
                self.music_sel = (self.music_sel - 1) % total
            elif key == "RIGHT":
                self.music_sel = (self.music_sel + 1) % total
            elif key == "ESC":
                self.mode = "main"
            elif key == "ENTER":
                action_id = items[self.music_sel][0]
                if action_id == "back":
                    self.mode = "main"
                    return
                if action_id == "list":
                    label = self.music.cycle_collection()
                    self.save["last_interaction"] = time.time()
                    if not self.music.playing:
                        self.say(f"♪ Lista activa: {label} ({len(self.music.songs)} canciones).")
                    return
                if action_id == "shuffle":
                    on = self.music.toggle_shuffle()
                    self.save["last_interaction"] = time.time()
                    self.say("♪ Modo aleatorio activado." if on else "♪ Reproducción en orden normal.")
                    return
                if not self.music.backend:
                    self.say("No hay reproductor de audio. En Linux instala mpv o ffmpeg (o: pip install pygame).")
                    return
                if not self.music.songs:
                    self.music.scan()
                    if not self.music.songs:
                        self.say("No hay canciones. Usa FreePlay o pon audios en la carpeta 'music'.")
                        return
                if action_id == "prev":
                    self.music.prev(manual=True)
                    self.save["last_interaction"] = time.time()
                elif action_id == "toggle":
                    self.music.toggle()
                    self.save["last_interaction"] = time.time()
                    if self.music.state == "paused":
                        self.say(f"Música en pausa. {self.save['name']} se queda esperando...")
                elif action_id == "next":
                    self.music.next(manual=True)
                    self.save["last_interaction"] = time.time()
                if self.music.state == "stopped":
                    if self.music.last_error == "offline":
                        self.say("Sin conexión para pistas online de FreePlay. Descárgalas [o] o conéctate.")
                    else:
                        self.say("No se pudo reproducir ninguna canción de esta lista.")

    # ---------- dibujo de la mascota ----------

    def mood_face(self, now):
        s = self.save
        m = self.pet["mouth"]
        if s["energy"] < 15:
            return "-", "-", ".", " "
        if s["food"] < 20:
            return "T", "T", "n", " "
        if s["happiness"] < 30:
            l, r, m = ".", ".", "n"
        elif s["happiness"] > 70:
            l, r = "^", "^"
        else:
            l, r = "o", "o"
        if now % 3.7 < 0.18:
            l, r = "-", "-"
        return l, r, m, "*" if s["happiness"] > 85 else " "

    def mood_label(self, now):
        s = self.save
        if self.music.playing:
            return "Bailando: " + DANCES[int(now * 4) // DANCE_STEPS % len(DANCES)][0]
        if s.get("mode") == "needs" and s["place"] == "habitacion" and s["energy"] < 60:
            return "Descansando zZz"
        if s["energy"] < 15:
            return "Dormido zZz"
        if s["food"] < 20:
            return "Con hambre"
        if s["happiness"] < 30:
            return "Triste"
        if s.get("mode") == "needs" and s["place"] == "jardin" and s.get("sun_seconds", 0.0) >= SUN_WARN_SECONDS:
            return "Con calor"
        return "Feliz" if s["happiness"] > 70 else "Tranquilo"

    def pet_pose(self, now):
        """Devuelve (lineas, x, fila_superior, detras, delante): detras y delante son
        listas de (x, y, texto, color) dibujadas antes y despues de la mascota."""
        species = self.save["species"]
        pet = self.pet
        cx = SCENE_W // 2
        x = cx - 7
        pose, dy, head_dx, back = "stand", 0, 0, False
        tail = int(now * 2) % 2
        behind, extras = [], []
        a = self.action

        if a and a["kind"] == "eat":
            t = now - a["start"]
            l, r = a["eyes"]
            m = a["mouth"] if int(t * 5) % 2 == 0 or t > 1.8 else "o"
            c = "*" if a["hop"] else " "
            if a["hop"] and t > 1.8:
                dy = int(abs(math.sin(t * 8)) * 2)
                pose = "up"
            bite = ["(@)", "(@", "(", ""][min(3, int(t / 0.6))]
            if bite:
                top = FLOOR_Y + 1 - pet["head_h"] - len(BODIES[pose])
                extras.append((x + 15, top + pet["mouth_row"] - 1, " ,", COL["leaf"]))
                extras.append((x + 15, top + pet["mouth_row"], bite, fg(a["color"])))
        elif a and a["kind"] == "pet":
            t = now - a["start"]
            l, r, m, c = "^", "^", pet["mouth"], "*"
            head_dx = int(round(math.sin(t * 3)))
            tail = int(t * 6) % 2
            top = FLOOR_Y + 1 - pet["head_h"] - len(BODIES[pose])
            # una manita que acaricia la cabeza
            extras.append((x + 4 + int(round(math.sin(t * 5) * 3)), top - 1, "\\_\\_\\", COL["text"]))
            for i, hx in enumerate((-4, 2, 8, 14, 19)):
                phase = (t * 0.9 + i / 5) % 1
                extras.append((x + hx + int(round(math.sin(phase * 6 + i))), top - 1 - int(phase * 5),
                               "♥", fg([204, 211, 198, 213, 205][i])))
        elif a and a["kind"] == "ball":
            t = now - a["start"]
            bx = cx + int(34 * math.sin(t * 1.6))
            by = FLOOR_Y - int(abs(math.sin(t * 4.5)) * 6)
            x = cx - 7 + int(24 * math.sin(t * 1.6 - 0.6))
            x = max(0, min(SCENE_W - PET_W, x))
            pose = "walk1" if int(t * 7) % 2 else "walk2"
            dy = int(abs(math.sin(t * 7)) * 1.5)
            head_dx = 1 if bx > x + 7 else -1
            l, r, m, c = "O", "O", "D", "*"
            extras.append((max(0, min(SCENE_W - 1, bx)), by, "O", COL["ball"]))
            if by < FLOOR_Y:
                behind.append((max(0, min(SCENE_W - 1, bx)), FLOOR_Y, ".", COL["shadow"]))
        elif a and a["kind"] == "cheer":
            t = now - a["start"]
            l, r, m, c = "*", "*", "D", "*"
            dy = int(abs(math.sin(t * 9)) * 2)
            pose = "up" if dy > 0 else "stand"
            tail = int(t * 8) % 2
        elif self.music.playing:
            step = int(now * 4)
            name, moves = DANCES[step // DANCE_STEPS % len(DANCES)]
            pose, dx, dy, head_dx, back = moves[step % DANCE_STEPS % len(moves)]
            x += dx
            l, r, m = DANCE_FACES[(step // 2) % len(DANCE_FACES)]
            c = "*"
            tail = step % 2
            extras += self.dance_extras(now, step, x, dy)
        else:
            l, r, m, c = self.mood_face(now)
            resting = (self.save["energy"] < 15 or
                       (self.save.get("mode") == "needs" and self.save["place"] == "habitacion" and self.save["energy"] < 55))
            if resting:
                pose = "squat"
                top = FLOOR_Y + 1 - pet["head_h"] - len(BODIES[pose])
                phase = int(now * 1.5) % 4
                for i in range(min(phase, 3)):
                    extras.append((x + 15 + i * 2, top - i, "zZz"[i], COL["zzz"]))
            elif species == "pollito" and now % 6 < 0.6:  # aleteo de vez en cuando
                pose = "up" if int(now * 8) % 2 else "stand"
            elif now % 8 < 1.2:  # inclina la cabecita
                head_dx = 1

        lines, ox = compose_sprite(species, pose, l, r, m, c, tail, head_dx, bool(back))
        top = FLOOR_Y + 1 - len(lines) - dy
        if dy > 0:  # sombra en el suelo mientras salta
            w = max(3, 11 - dy * 2)
            behind.append((x + 7 - w // 2, FLOOR_Y, "." * w, COL["shadow"]))
        return lines, x + ox, top, behind, extras

    def dance_extras(self, now, step, x, dy):
        extras = []
        top = FLOOR_Y - 9 - dy
        for i in range(6):  # notas que suben flotando
            phase = (now * 0.5 + i / 6) % 1
            nx = x + 7 + int(round(math.sin(phase * 7 + i * 1.9) * (10 + i)))
            ny = int(round(top + 2 - phase * (top + 2)))
            extras.append((nx, ny, "♪" if i % 2 else "♫", fg(PARTY[(i + step // 2) % len(PARTY)])))
        rng = random.Random(step)
        for _ in range(4):  # destellos alrededor
            extras.append((x + rng.randint(-9, 23), rng.randint(top, FLOOR_Y - 1),
                           rng.choice("*+·"), fg(rng.choice(PARTY))))
        return extras

    # ---------- dibujo del escenario ----------

    def scene_extras(self, grid, now):
        """Animaciones del lugar (nubes, sol, flores, estrellas, reloj, fiesta)."""
        dancing = self.music.playing and not self.action
        step = int(now * 4)
        if self.save["place"] == "jardin":
            sun = SUN[step % 2 if dancing else int(now / 1.5) % 2]
            face = ("^o^" if step % 2 else ">v<") if dancing else "^ ^"
            stamp(grid, [s.format(f=face) for s in sun], 2, 0, COL["sun"])
            for art, y, speed, offset in CLOUDS:
                w = max(map(len, art))
                cx = int((offset + now * speed) % (SCENE_W + w)) - w
                stamp(grid, art, cx, y, COL["cloud"])
            for i, (fx, head, color) in enumerate(FLOWERS):
                if dancing:
                    sway = 1 if (step + i) % 2 else -1
                    leaves = "\\|/" if (step + i) % 2 else "-|-"
                else:
                    sway = int(round(math.sin(now * 1.2 + i) * 0.6))
                    leaves = "\\|/"
                stamp(grid, [head], fx + 1 + sway, FLOOR_Y - 2, fg(color))
                stamp(grid, [leaves, " |"], fx, FLOOR_Y - 1, COL["stem"])
            # mariposas: una paseando, o dos bailando alrededor de la mascota
            wings = "\\o/" if int(now * 6) % 2 else "/o\\"
            if dancing:
                for k in (0, math.pi):
                    ang = now * 2 + k
                    stamp(grid, [wings], SCENE_W // 2 - 1 + int(16 * math.cos(ang)),
                          5 + int(2 * math.sin(ang)), COL["butterfly"])
            else:
                stamp(grid, [wings], 50 + int(40 * math.sin(now * 0.21)),
                      6 + int(round(2 * math.sin(now * 1.3))), COL["butterfly"])
        else:
            for i, (sx, sy) in enumerate(STARS):
                ch = "*+.·"[(int(now * 2) + i * 3) % 4] if not dancing else "*+"[(step + i) % 2]
                grid[WINDOW_Y + sy][WINDOW_X + sx] = (ch, COL["star"])
            hx, hy, hand = CLOCK_HANDS[int(now) % 8]
            stamp(grid, [hand], CLOCK_X + 5 + hx, CLOCK_Y + 2 + hy, fg(203))
            # Pantalla CRT animada (mini-snake en vivo) y LED de encendido en la consola retro
            crt_frame = CRT_SNAKE_FRAMES[int(now * 3.2) % len(CRT_SNAKE_FRAMES)]
            for dy, line in enumerate(crt_frame):
                for dx, ch in enumerate(line):
                    col = COL["crt_fruit"] if ch == "•" else (COL["crt"] if ch != " " else COL["crt_bg"])
                    grid[CONSOLE_Y + 2 + dy][CONSOLE_X + 2 + dx] = (ch, col)
            led_col = fg(196) + BOLD if int(now * 2) % 4 != 0 else fg(160)
            grid[CONSOLE_Y + 5][CONSOLE_X + 10] = ("•", led_col)
            if dancing:
                ball = DISCO[step % 2]
                c1, c2 = fg(PARTY[step % 8]), fg(PARTY[(step + 4) % 8])
                stamp(grid, ball, SCENE_W // 2 - 2, 0, fg(250), {"#": c1, ":": c2})
                rng = random.Random(step)
                for _ in range(16):  # luces de la bola disco en paredes
                    r, c = rng.randrange(FLOOR_Y), rng.randrange(SCENE_W)
                    if grid[r][c][1] in ("", COL["wall"]):
                        grid[r][c] = (rng.choice("*+·"), fg(rng.choice(PARTY)))
                for i in range(0, SCENE_W, 5):  # pista de baile
                    stamp(grid, ["▓▓▓▓▓"], i, FLOOR_Y + 2, fg(PARTY[(i // 5 + step) % 8]))

    def scene_lines(self, now, inner_w=SCENE_W, scene_h=SCENE_H):
        grid = [row[:] for row in SCENES[self.save["place"]]]
        self.scene_extras(grid, now)
        stocked = self.save.get("stocked_food") or []
        if self.save.get("mode") == "needs" and stocked:
            bowl_x = 59 if self.save["place"] == "habitacion" else 35
            stamp(grid, ["\\_____/"], bowl_x, FLOOR_Y, COL["wood"])
            for idx, fname in enumerate(stocked[:MAX_STOCKED_FRUITS]):
                fcolor = fg(FOOD_BY_NAME[fname][2]) if fname in FOOD_BY_NAME else COL["apple"]
                stamp(grid, ["o"], bowl_x + 1 + idx, FLOOR_Y, fcolor)
        lines, x, top, behind, extras = self.pet_pose(now)
        for ex, ey, text, color in behind:
            stamp(grid, [text], ex, ey, color)
        stamp(grid, lines, x, top, fg(self.pet["color"]) + BOLD, {"*": COL["blush"]})
        for ex, ey, text, color in extras:
            stamp(grid, [text], ex, ey, color)
        if scene_h < SCENE_H:
            grid = grid[SCENE_H - scene_h:]
        if inner_w < SCENE_W:
            cam_x = max(0, min(SCENE_W - inner_w, (x + 7) - inner_w // 2))
            grid = [row[cam_x:cam_x + inner_w] for row in grid]
        return grid_to_lines(grid)

    # ---------- dibujo de la interfaz ----------

    def border(self, text, inner_w=INNER):
        return SIDE + fit_pad(text, inner_w) + SIDE

    def stats_lines(self, bar_w=20, stats_w=STATS_W):
        out = []
        for label, key in (("Comida", "food"), ("Felicidad", "happiness"), ("Energía", "energy")):
            v = self.save[key]
            filled = int(round(v / 100 * bar_w))
            color = fg(77) if v > 60 else fg(220) if v > 30 else fg(203)
            bar = color + "█" * filled + COL["dim"] + "░" * (bar_w - filled) + RESET
            text = f" {COL['text']}{label:<10}{RESET}{bar} {COL['text']}{int(v):3d}%{RESET}"
            out.append(fit_pad(text, stats_w))
        return out

    def music_box(self, now, box_w=BOX_W):
        m = self.music
        w = max(10, box_w - 4)
        header = m.box_header()
        if len(header) > box_w - 6:
            header = header[:max(1, box_w - 7)] + " "
        top = (COL["dim"] + "┌─" + RESET + fg(213) + header + RESET + COL["dim"]
               + "─" * max(0, box_w - 3 - len(header)) + "┐" + RESET)
        if m.songs:
            icon = {"playing": "▶ ", "paused": "❚❚", "stopped": "■ "}[m.state]
            counter = f"[{m.index + 1}/{len(m.songs)}]"
            space = max(4, w - 2 - 1 - 1 - len(counter))
            name = m.name()
            if len(name) > space:  # marquesina para nombres largos
                loop = name + "   ·   "
                start = int(now * 4) % len(loop)
                name = (loop * 2)[start:start + space]
            color = fg(156) if m.playing else COL["text"]
            body = f"{fg(213)}{icon}{RESET} {color}{name.ljust(space)}{RESET} {COL['dim']}{counter}{RESET}"
        else:
            empty_msg = "Sin canciones · usa FreePlay o la carpeta 'music'"
            body = COL["dim"] + empty_msg[:w].ljust(w) + RESET
        middle = COL["dim"] + "│ " + RESET + fit_pad(body, w) + COL["dim"] + " │" + RESET

        bottom = COL["dim"] + "└" + "─" * (box_w - 2) + "┘" + RESET
        prog = m.progress(now)
        if prog:
            pos, length = prog
            if length > 0 and box_w >= 24:
                n = max(3, box_w - 2 - 2 - 14)
                done = min(n, int(n * pos / length))
                bar = fg(213) + "━" * done + "●" + COL["dim"] + "─" * max(0, n - done - 1)
                bottom = (COL["dim"] + "└─ " + COL["text"] + mmss(pos) + " " + bar + " "
                          + COL["text"] + mmss(length) + COL["dim"] + " ─┘" + RESET)
            elif box_w >= 14:
                bottom = (COL["dim"] + "└─ " + COL["text"] + mmss(pos) + COL["dim"] + " "
                          + "─" * max(0, box_w - 11) + "┘" + RESET)
        return [top, middle, bottom]

    def buttons_row(self, labels, selected, inner_w=INNER):
        def fmt_slice(lo, hi):
            parts = []
            for idx in range(lo, hi):
                lbl = labels[idx]
                if idx == selected:
                    parts.append(bg(219) + fg(16) + BOLD + f" ▸ {lbl}  " + RESET)
                else:
                    parts.append(COL["text"] + f"   {lbl}  " + RESET)
            return "  ".join(parts)

        full = fmt_slice(0, len(labels))
        if vis_len(full) <= inner_w - 2:
            return " " * max(1, (inner_w - vis_len(full)) // 2) + full

        # Si la ventana es estrecha, mostrar un carrusel responsivo alrededor del boton activo
        lo = hi = selected
        while True:
            grew = False
            if lo > 0 and vis_len(fmt_slice(lo - 1, hi + 1)) <= inner_w - 6:
                lo -= 1
                grew = True
            if hi + 1 < len(labels) and vis_len(fmt_slice(lo, hi + 2)) <= inner_w - 6:
                hi += 1
                grew = True
            if not grew:
                break
        sub = fmt_slice(lo, hi + 1)
        left_a = COL["dim"] + ("◀ " if lo > 0 else "  ") + RESET
        right_a = COL["dim"] + (" ▶" if hi + 1 < len(labels) else "  ") + RESET
        mid_pad = " " * max(0, (inner_w - 4 - vis_len(sub)) // 2)
        return " " + left_a + mid_pad + sub + mid_pad + right_a

    def controls(self, inner_w=INNER):
        if self.mode == "main":
            desc = BUTTON_HELP[MAIN_BUTTONS[self.sel]]
            return [self.buttons_row(MAIN_BUTTONS, self.sel, inner_w), "  " + COL["dim"] + desc + RESET], \
                "←/→ moverse · Enter seleccionar"
        if self.mode == "music":
            items = self.music_menu_items()
            sel = self.music_sel % len(items)
            labels = [lbl for _, lbl, _ in items]
            help_txt = items[sel][2]
            return [self.buttons_row(labels, sel, inner_w), "  " + COL["dim"] + help_txt + RESET], \
                "←/→ moverse · Enter seleccionar · Esc volver"
        if self.mode == "bowl":
            labels = self.bowl_menu_labels()
            row = self.buttons_row(labels, self.bowl_sel, inner_w)
            stocked = self.save.get("stocked_food") or []
            if self.bowl_sel < len(FRUITS):
                name, _, color, gain = FRUITS[self.bowl_sel]
                info = (f"  {fg(color)}●{RESET} {COL['text']}{name}{RESET} {COL['dim']}· llena +{gain}"
                        f" · Plato: {len(stocked)}/{MAX_STOCKED_FRUITS}{RESET}")
            elif labels[self.bowl_sel] == "Quitar":
                info = f"  {COL['dim']}Quitar última fruta del plato ({len(stocked)}/{MAX_STOCKED_FRUITS}){RESET}"
            else:
                info = f"  {COL['dim']}Volver a comida (Plato: {len(stocked)}/{MAX_STOCKED_FRUITS}){RESET}"
            return [info, row], "←/→ elegir fruta · Enter dejar en plato · Esc volver"
        # comida: carrusel responsivo
        labels = self.food_menu_labels()
        n = len(labels)
        row = self.buttons_row(labels, self.food_sel, inner_w)
        if self.food_sel < len(FOODS):
            name, kind, color, gain = FOODS[self.food_sel]
            info = (f"  {fg(color)}●{RESET} {COL['text']}{name}{RESET} {COL['dim']}· {kind} · llena +{gain}"
                    f"   ({self.food_sel + 1}/{n}){RESET}")
        elif labels[self.food_sel] == "Dejar fruta":
            stocked = len(self.save.get("stocked_food") or [])
            info = f"  {COL['dim']}Dejar hasta {MAX_STOCKED_FRUITS} frutas en su plato ({stocked}/{MAX_STOCKED_FRUITS}){RESET}"
        else:
            info = f"  {COL['dim']}Volver al menú{RESET}"
        return [info, row], "←/→ elegir comida · Enter dar de comer · Esc volver"

    def size_warning(self, cols, rows):
        draw(center_block([
            COL["title"] + "TERMINOCHI" + RESET,
            "",
            f"Ventana pequeña ({cols}x{rows}). Usa al menos {MIN_RESP_COLS}x{MIN_RESP_ROWS}.",
            "Amplía la ventana o reduce el zoom con Ctrl y -.",
            "",
            COL["dim"] + f"{self.save['name']} te espera..." + RESET,
        ], cols, rows))

    def render(self, now):
        size = shutil.get_terminal_size((MIN_COLS, MIN_ROWS))
        cols, rows = size.columns, size.lines
        if size != self.term_size:
            self.term_size = size
            clear_screen()
        if cols < MIN_RESP_COLS or rows < MIN_RESP_ROWS:
            self.size_warning(cols, rows)
            return

        inner_w = min(SCENE_W, cols - 2)
        msg_h = 2 if rows >= 21 else 1
        scene_h = min(SCENE_H, max(7, rows - (10 + msg_h)))
        hr = COL["border"] + "╠" + "═" * inner_w + "╣" + RESET

        s = self.save
        mins = int(s["play_seconds"] // 60)
        age = f"{mins // 60} h {mins % 60:02d} min" if mins >= 60 else f"{mins} min"
        mood = f" {self.mood_label(now)} "
        full_title = f" TERMINOCHI ═ {s['name']} el {self.pet['label'].lower()} ═ {PLACES[s['place']]} ═ Edad: {age} "
        max_title_len = max(12, inner_w - 4 - len(mood))
        if len(full_title) > max_title_len:
            short_title = f" TERMINOCHI ═ {s['name']} ═ {PLACES[s['place']]} "
            title = short_title[:max_title_len]
        else:
            title = full_title
        fill = max(0, inner_w - 4 - len(title) - len(mood))
        top = (COL["border"] + "╔══" + COL["title"] + title + RESET + COL["border"] + "═" * fill
               + fg(156) + mood + COL["border"] + "══╗" + RESET)

        lines = [top]
        lines += [SIDE + l + SIDE for l in self.scene_lines(now, inner_w, scene_h)]
        lines.append(hr)

        if inner_w >= 96:
            bar_w, stats_w = 20, 40
        elif inner_w >= 82:
            bar_w, stats_w = 14, 34
        elif inner_w >= 68:
            bar_w, stats_w = 10, 28
        else:
            bar_w, stats_w = max(10, inner_w - 20), inner_w

        if stats_w < inner_w:
            box_w = inner_w - stats_w - 2
            for stat, box in zip(self.stats_lines(bar_w, stats_w), self.music_box(now, box_w)):
                lines.append(SIDE + stat + box + "  " + SIDE)
        else:
            for stat in self.stats_lines(bar_w, inner_w):
                lines.append(SIDE + stat + SIDE)

        lines.append(hr)
        lines += self.format_msg_lines(inner_w, msg_h)
        lines.append(hr)
        ctrl_rows, hint = self.controls(inner_w)
        lines += [self.border(r, inner_w) for r in ctrl_rows]
        hint = f" {hint} "[:max(4, inner_w - 4)]
        lines.append(COL["border"] + "╚══" + COL["dim"] + hint + COL["border"]
                     + "═" * max(0, inner_w - 2 - len(hint)) + "╝" + RESET)
        draw(center_block(lines, cols, rows))

    # ---------- bucle ----------

    def run(self):
        last = last_save = time.monotonic()
        while self.running:
            key = self.keys.get_key(0.08)
            now = time.monotonic()
            if key:
                self.handle_key(key)
            self.tick(min(1.0, now - last), now)
            last = now
            self.music.update(now)
            if now - last_save > AUTOSAVE_SECONDS:
                self.save_game()
                last_save = now
            if self.running:
                self.render(now)
        self.save_game()
        self.music.close()


def main():
    args = sys.argv[1:]
    if "--daemon" in args:
        sys.exit(run_daemon())
    if "--stop-daemon" in args:
        stop_daemon()
        uninstall_autostart()
        print("Terminochi en segundo plano detenido y desactivado del inicio.")
        return
    if "--test-notif" in args:
        save = load_save()
        name = save["name"] if save else "Terminochi"
        ok = send_notification(f"{name} (Terminochi)", "te extrañoo 💕 ¿jugamos un ratito?")
        print("Notificación enviada." if ok else "No se pudo enviar notificación en este entorno.")
        return

    if IS_WINDOWS:
        _setup_windows_console()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    os.makedirs(MUSIC_DIR, exist_ok=True)
    acquire_lock(UI_LOCK_FILE)
    sys.stdout.write("\x1b]0;TERMINOCHI\x07\x1b[?25l\x1b[2J")
    game = None
    save = None
    try:
        with KeyReader() as keys:
            save = load_save()
            if save and save.get("left_home"):
                show_left_home(keys, save)
                try:
                    os.remove(SAVE_FILE)
                except OSError:
                    pass
                uninstall_autostart()
                save = None
                clear_screen()
            while save is None:
                species = choose_species(keys)
                while True:
                    name = choose_name(keys, species)
                    if not name:
                        break
                    mode = choose_mode(keys, species, name)
                    if mode:
                        save = new_save(species, name, mode=mode)
                        write_save(save)
                        if mode == "needs":
                            install_autostart()
                        break
                    clear_screen()
                clear_screen()
            if save.get("mode") == "needs":
                install_autostart()
            clear_screen()
            game = Game(keys, save)
            game.run()
            if game.save.get("left_home"):
                show_left_home(keys, game.save)
                try:
                    os.remove(SAVE_FILE)
                except OSError:
                    pass
                uninstall_autostart()
                game.save = None
    except KeyboardInterrupt:
        if game:
            game.save_game()
            game.music.close()
    finally:
        remove_lock(UI_LOCK_FILE)
        sys.stdout.write(RESET + "\x1b[?25h\x1b[2J\x1b[H")
        sys.stdout.flush()
    active_save = game.save if game else save
    if active_save and active_save.get("mode") == "needs" and not active_save.get("left_home"):
        ensure_daemon_running()
    if game and game.save:
        extra = " (Sigue cuidándose en segundo plano)" if game.save.get("mode") == "needs" else ""
        print(f"¡Adiós! {game.save['name']} te espera para la próxima. (Partida guardada{extra})")


if __name__ == "__main__":
    main()
