"""轻量级纯 Qt 矢量 LaTeX 公式解析与绘制。

零外部依赖：不引入 matplotlib，直接用 Windows 自带的 Cambria Math（回退到界面字体）
在 QPainter 上绘制矢量字形、上下标、分式、根号、上标装饰与自适应括号。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPainterPath, QPen

from ..ui_theme import FONT_FAMILY

MATH_FONT = "Cambria Math"

# ---------------------------------------------------------------- 符号表

_GREEK: dict[str, str] = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ",
    "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "ϕ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}

_SYMBOLS: dict[str, str] = {
    "times": "×", "cdot": "·", "cdots": "⋯", "ldots": "…", "dots": "…",
    "vdots": "⋮", "ddots": "⋱", "pm": "±", "mp": "∓", "div": "÷", "ast": "∗",
    "star": "⋆", "circ": "∘", "bullet": "•", "oplus": "⊕", "otimes": "⊗",
    "odot": "⊙", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠",
    "neq": "≠", "approx": "≈", "sim": "∼", "simeq": "≃", "cong": "≅",
    "equiv": "≡", "propto": "∝", "ll": "≪", "gg": "≫", "infty": "∞",
    "partial": "∂", "nabla": "∇", "forall": "∀", "exists": "∃", "nexists": "∄",
    "neg": "¬", "land": "∧", "lor": "∨", "in": "∈", "notin": "∉", "ni": "∋",
    "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇",
    "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅", "varnothing": "∅",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "iff": "⇔",
    "implies": "⇒", "mapsto": "↦", "uparrow": "↑", "downarrow": "↓",
    "sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "oint": "∮",
    "bigcup": "⋃", "bigcap": "⋂", "top": "⊤", "bot": "⊥", "perp": "⊥",
    "parallel": "∥", "angle": "∠", "ell": "ℓ", "hbar": "ℏ", "dagger": "†",
    "prime": "′", "deg": "°", "langle": "⟨", "rangle": "⟩",
    "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "{": "{", "}": "}", "|": "‖", "%": "%", "_": "_", "&": "&", "#": "#",
    "mid": "|", "Vert": "‖", "vert": "|",
}

_OPERATORS = frozenset({
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "log", "ln", "lg", "exp", "lim", "limsup", "liminf",
    "max", "min", "sup", "inf", "arg", "argmax", "argmin", "det", "dim", "gcd",
    "ker", "Pr", "hom", "deg", "tr", "diag", "softmax", "ReLU",
})

_BLACKBOARD: dict[str, str] = {
    "R": "ℝ", "Z": "ℤ", "N": "ℕ", "Q": "ℚ", "C": "ℂ", "E": "𝔼",
    "P": "ℙ", "F": "𝔽", "H": "ℍ", "I": "𝕀", "1": "𝟙",
}

_BIN_OPS = frozenset("=+-<>≤≥≠≈∼≃≡∝×÷±∓∈∉⊂⊆⊃⊇∪∩→←↔⇒⇐⇔↦")
_BIG_OPS = frozenset("∑∏∫∬∮⋃⋂")
_SPACE_CMDS: dict[str, float] = {
    ",": 0.16, ":": 0.22, ";": 0.28, " ": 0.28, "!": -0.12,
    "quad": 0.85, "qquad": 1.6, "enspace": 0.45,
}
_ACCENT_CMDS = frozenset({"hat", "widehat", "bar", "overline", "tilde", "widetilde", "vec", "dot", "ddot", "underline"})
_STYLE_CMDS = frozenset({"mathrm", "text", "textrm", "operatorname", "mathbf", "boldsymbol", "bm", "mathbb", "mathcal", "mathsf", "mathtt", "mathit", "textbf"})

# ---------------------------------------------------------------- 文本切分

_DISPLAY_RE = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]", re.DOTALL)
_INLINE_PAREN_RE = re.compile(r"\\\((.+?)\\\)", re.DOTALL)


def _find_next_inline_dollar(text: str, pos: int) -> tuple[int, int, str] | None:
    """按 KaTeX/Pandoc 规则找下一处 $...$：避免把 $100 价格误判成公式。"""
    n = len(text)
    i = pos
    while i < n:
        idx = text.find("$", i)
        if idx < 0 or idx + 1 >= n:
            return None
        if idx > 0 and text[idx - 1] == "\\":
            i = idx + 1
            continue
        if text[idx + 1] == "$" or text[idx + 1].isspace():
            i = idx + 1
            continue
        # 寻找配对的闭合 $：遇到新的起始 $、$$ 或货币数字时停止，不跨公式吞并
        j = idx + 1
        while j < n:
            end = text.find("$", j)
            if end < 0:
                return None
            if text[end - 1] == "\\":
                j = end + 1
                continue
            if text[end - 1].isspace():
                break
            if end + 1 < n and (text[end + 1] == "$" or text[end + 1].isdigit()):
                break
            body = text[idx + 1 : end]
            if "\n" not in body and body.strip():
                return (idx, end + 1, body)
            break
        i = idx + 1
    return None


def split_math_segments(text: str) -> list[tuple[str, str]]:
    """把段落拆成 [('text', ...), ('inline', latex), ('display', latex)]。"""
    if not text or ("$" not in text and "\\" not in text):
        return [("text", text)] if text else []

    out: list[tuple[str, str]] = []
    pos = 0
    n = len(text)
    while pos < n:
        candidates: list[tuple[int, int, str, str]] = []
        m_disp = _DISPLAY_RE.search(text, pos)
        if m_disp:
            body = (m_disp.group(1) or m_disp.group(2) or "").strip()
            if body:
                candidates.append((m_disp.start(), m_disp.end(), "display", body))
        m_par = _INLINE_PAREN_RE.search(text, pos)
        if m_par:
            body = (m_par.group(1) or "").strip()
            if body:
                candidates.append((m_par.start(), m_par.end(), "inline", body))
        m_dol = _find_next_inline_dollar(text, pos)
        if m_dol:
            candidates.append((m_dol[0], m_dol[1], "inline", m_dol[2].strip()))

        if not candidates:
            out.append(("text", text[pos:]))
            break
        start, end, kind, body = min(candidates, key=lambda c: c[0])
        if start > pos:
            out.append(("text", text[pos:start]))
        out.append((kind, body))
        pos = end
    return out


# ---------------------------------------------------------------- AST 与解析


@dataclass
class _Glyph:
    text: str
    italic: bool = False
    bold: bool = False
    upright_text: bool = False
    big: bool = False


@dataclass
class _Space:
    em: float


@dataclass
class _Seq:
    items: list


@dataclass
class _SubSup:
    base: object
    sub: object | None = None
    sup: object | None = None


@dataclass
class _Frac:
    num: object
    den: object


@dataclass
class _Sqrt:
    body: object
    index: object | None = None


@dataclass
class _Accent:
    kind: str
    body: object


@dataclass
class _Delim:
    left: str
    right: str
    body: object


class _Parser:
    def __init__(self, src: str) -> None:
        self._s = src
        self._i = 0
        self._n = len(src)

    def _skip_ws(self) -> None:
        while self._i < self._n and self._s[self._i].isspace():
            self._i += 1

    def _read_cmd(self) -> str:
        self._i += 1  # skip '\'
        if self._i >= self._n:
            return ""
        ch = self._s[self._i]
        if not ch.isalpha():
            self._i += 1
            return ch
        start = self._i
        while self._i < self._n and self._s[self._i].isalpha():
            self._i += 1
        return self._s[start : self._i]

    def _read_group_raw(self) -> str:
        self._skip_ws()
        if self._i >= self._n:
            return ""
        if self._s[self._i] != "{":
            if self._s[self._i] == "\\":
                return "\\" + self._read_cmd()
            ch = self._s[self._i]
            self._i += 1
            return ch
        self._i += 1
        depth = 1
        start = self._i
        while self._i < self._n and depth > 0:
            ch = self._s[self._i]
            if ch == "\\" and self._i + 1 < self._n:
                self._i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    out = self._s[start : self._i]
                    self._i += 1
                    return out
            self._i += 1
        return self._s[start : self._i]

    def _read_delim(self) -> str:
        self._skip_ws()
        if self._i >= self._n:
            return ""
        if self._s[self._i] == ".":
            self._i += 1
            return ""
        if self._s[self._i] == "\\":
            cmd = self._read_cmd()
            return _SYMBOLS.get(cmd, cmd)
        ch = self._s[self._i]
        self._i += 1
        return ch

    def parse_seq(self, stop_at_right: bool = False) -> _Seq:
        items: list = []
        while self._i < self._n:
            self._skip_ws()
            if self._i >= self._n:
                break
            ch = self._s[self._i]
            if ch == "}":
                break
            if stop_at_right and self._s.startswith("\\right", self._i):
                nxt = self._i + 6
                if nxt >= self._n or not self._s[nxt].isalpha():
                    break
            atom = self._parse_atom()
            if atom is not None:
                items.append(atom)
        return _Seq(items)

    def _parse_arg(self) -> object:
        self._skip_ws()
        if self._i >= self._n:
            return _Seq([])
        if self._s[self._i] == "{":
            self._i += 1
            seq = self.parse_seq()
            if self._i < self._n and self._s[self._i] == "}":
                self._i += 1
            return seq
        return self._parse_primary() or _Seq([])

    def _parse_atom(self) -> object | None:
        base = self._parse_primary()
        if base is None:
            return None
        sub = None
        sup = None
        while True:
            self._skip_ws()
            if self._i >= self._n:
                break
            ch = self._s[self._i]
            if ch == "_" and sub is None:
                self._i += 1
                sub = self._parse_arg()
            elif ch == "^" and sup is None:
                self._i += 1
                sup = self._parse_arg()
            elif ch == "'":
                primes = ""
                while self._i < self._n and self._s[self._i] == "'":
                    primes += "′"
                    self._i += 1
                prime_node = _Glyph(primes)
                sup = prime_node if sup is None else _Seq([sup, prime_node])
            else:
                break
        if sub is not None or sup is not None:
            return _SubSup(base, sub, sup)
        return base

    def _parse_primary(self) -> object | None:
        self._skip_ws()
        if self._i >= self._n:
            return None
        ch = self._s[self._i]
        if ch == "{":
            self._i += 1
            seq = self.parse_seq()
            if self._i < self._n and self._s[self._i] == "}":
                self._i += 1
            return seq
        if ch == "\\":
            return self._parse_command()
        if ch in ("_", "^"):
            return _Glyph("")
        self._i += 1
        if ch == "-":
            return _Glyph("−")
        if ch.isalpha():
            return _Glyph(ch, italic=True)
        return _Glyph(ch)

    def _parse_command(self) -> object | None:
        cmd = self._read_cmd()
        if not cmd:
            return None
        if cmd in ("frac", "dfrac", "tfrac", "cfrac"):
            num = self._parse_arg()
            den = self._parse_arg()
            return _Frac(num, den)
        if cmd == "sqrt":
            self._skip_ws()
            index = None
            if self._i < self._n and self._s[self._i] == "[":
                self._i += 1
                start = self._i
                while self._i < self._n and self._s[self._i] != "]":
                    self._i += 1
                index = _Parser(self._s[start : self._i]).parse_seq()
                if self._i < self._n:
                    self._i += 1
            return _Sqrt(self._parse_arg(), index)
        if cmd == "left":
            left = self._read_delim()
            body = self.parse_seq(stop_at_right=True)
            right = ""
            if self._s.startswith("\\right", self._i):
                self._i += 6
                right = self._read_delim()
            return _Delim(left, right, body)
        if cmd in ("big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr"):
            return _Glyph(self._read_delim())
        if cmd in _ACCENT_CMDS:
            return _Accent(cmd, self._parse_arg())
        if cmd in _STYLE_CMDS:
            raw = self._read_group_raw()
            if cmd == "mathbb":
                mapped = "".join(_BLACKBOARD.get(c, c) for c in raw)
                return _Glyph(mapped)
            if cmd in ("mathbf", "boldsymbol", "bm", "textbf"):
                return _Glyph(raw, bold=True)
            if cmd == "mathit":
                return _Glyph(raw, italic=True)
            return _Glyph(raw, upright_text=True)
        if cmd in _SPACE_CMDS:
            return _Space(_SPACE_CMDS[cmd])
        if cmd in _GREEK:
            sym = _GREEK[cmd]
            return _Glyph(sym, italic=cmd[0].islower())
        if cmd in _SYMBOLS:
            sym = _SYMBOLS[cmd]
            return _Glyph(sym, big=sym in _BIG_OPS)
        if cmd in _OPERATORS:
            return _Glyph(cmd, upright_text=True)
        if cmd in ("limits", "nolimits", "displaystyle", "textstyle", "scriptstyle"):
            return None
        return _Glyph(cmd, upright_text=True)


# ---------------------------------------------------------------- 矢量排版与绘制


@dataclass
class MathBox:
    """已量好尺寸的矢量公式块，坐标单位由调用方传入的 font_px 决定。"""

    width: float
    ascent: float
    descent: float
    _drawer: object  # Callable[[QPainter, float, float], None]

    @property
    def height(self) -> float:
        return self.ascent + self.descent

    def draw(self, painter: QPainter, x: float, baseline_y: float) -> None:
        self._drawer(painter, x, baseline_y)  # type: ignore[operator]


def _make_math_font(
    font_px: float,
    italic: bool = False,
    bold: bool = False,
    upright_text: bool = False,
) -> QFont:
    font = QFont(FONT_FAMILY if upright_text else MATH_FONT)
    font.setPixelSize(max(6, int(round(font_px))))
    font.setItalic(italic)
    font.setBold(bold)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _measure(node: object, size: float) -> MathBox:
    if isinstance(node, _Space):
        w = max(0.0, node.em * size)
        return MathBox(w, size * 0.7, size * 0.2, lambda _p, _x, _y: None)

    if isinstance(node, _Glyph):
        if not node.text:
            return MathBox(0.0, size * 0.7, size * 0.2, lambda _p, _x, _y: None)
        px = size * (1.25 if node.big else 1.0)
        use_text_font = node.upright_text or _has_cjk(node.text)
        font = _make_math_font(px, italic=node.italic, bold=node.bold, upright_text=use_text_font)
        fm = QFontMetricsF(font)
        # 紧框宽度 + 斜体右侧轻微余量，避免斜体字头贴到下一个括号
        adv = fm.horizontalAdvance(node.text)
        pad_r = size * 0.06 if node.italic else 0.0
        asc = fm.ascent()
        desc = fm.descent()
        txt = node.text

        def draw_glyph(p: QPainter, x: float, base_y: float) -> None:
            p.setFont(font)
            p.drawText(QPointF(x, base_y), txt)

        return MathBox(adv + pad_r, asc, desc, draw_glyph)

    if isinstance(node, _Seq):
        if not node.items:
            return MathBox(0.0, size * 0.7, size * 0.2, lambda _p, _x, _y: None)
        boxes: list[tuple[float, MathBox]] = []
        cursor = 0.0
        max_asc = size * 0.7
        max_desc = size * 0.2
        prev_op = True
        for idx, item in enumerate(node.items):
            is_bin = (
                isinstance(item, _Glyph)
                and len(item.text) == 1
                and item.text in (_BIN_OPS | {"−"})
            )
            # 二元运算符前后加 0.18em 细间距（一元负号不加前距）
            if is_bin and not prev_op and idx > 0:
                cursor += size * 0.18
            box = _measure(item, size)
            boxes.append((cursor, box))
            cursor += box.width
            if is_bin and not prev_op:
                cursor += size * 0.18
            elif isinstance(item, _Glyph) and item.text in (",", ";"):
                cursor += size * 0.14
            max_asc = max(max_asc, box.ascent)
            max_desc = max(max_desc, box.descent)
            prev_op = is_bin or (isinstance(item, _Glyph) and item.text in ("(", "[", "{"))

        def draw_seq(p: QPainter, x: float, base_y: float) -> None:
            for offset, child in boxes:
                child.draw(p, x + offset, base_y)

        return MathBox(cursor, max_asc, max_desc, draw_seq)

    if isinstance(node, _SubSup):
        base = _measure(node.base, size)
        script_sz = max(6.0, size * 0.68)
        sub_box = _measure(node.sub, script_sz) if node.sub is not None else None
        sup_box = _measure(node.sup, script_sz) if node.sup is not None else None
        sub_shift = size * 0.28
        sup_shift = max(size * 0.44, base.ascent * 0.56)
        script_w = max(sub_box.width if sub_box else 0.0, sup_box.width if sup_box else 0.0)
        gap = size * 0.04
        asc = max(base.ascent, (sup_shift + sup_box.ascent) if sup_box else 0.0)
        desc = max(base.descent, (sub_shift + sub_box.descent) if sub_box else 0.0)

        def draw_ss(p: QPainter, x: float, base_y: float) -> None:
            base.draw(p, x, base_y)
            sx = x + base.width + gap
            if sup_box is not None:
                sup_box.draw(p, sx, base_y - sup_shift)
            if sub_box is not None:
                sub_box.draw(p, sx, base_y + sub_shift)

        return MathBox(base.width + gap + script_w, asc, desc, draw_ss)

    if isinstance(node, _Frac):
        inner = max(6.0, size * 0.78)
        num = _measure(node.num, inner)
        den = _measure(node.den, inner)
        pad_x = size * 0.12
        gap_y = size * 0.12
        axis = size * 0.28  # 分数线相对基线的高度
        rule_w = max(1.0, size * 0.055)
        width = max(num.width, den.width) + 2 * pad_x
        asc = axis + gap_y + num.height
        desc = max(0.0, den.height + gap_y - axis)

        def draw_frac(p: QPainter, x: float, base_y: float) -> None:
            line_y = base_y - axis
            num.draw(p, x + (width - num.width) / 2.0, line_y - gap_y - num.descent)
            den.draw(p, x + (width - den.width) / 2.0, line_y + gap_y + den.ascent)
            old_pen = p.pen()
            p.setPen(QPen(old_pen.color(), rule_w))
            p.drawLine(QPointF(x + pad_x * 0.5, line_y), QPointF(x + width - pad_x * 0.5, line_y))
            p.setPen(old_pen)

        return MathBox(width, asc, desc, draw_frac)

    if isinstance(node, _Sqrt):
        body = _measure(node.body, size)
        idx_box = _measure(node.index, max(6.0, size * 0.58)) if node.index is not None else None
        stroke = max(1.0, size * 0.06)
        hook_w = size * 0.45
        idx_pad = max(0.0, (idx_box.width - hook_w * 0.55) if idx_box else 0.0)
        top_pad = size * 0.16
        asc = body.ascent + top_pad
        desc = body.descent
        width = idx_pad + hook_w + body.width + size * 0.08

        def draw_sqrt(p: QPainter, x: float, base_y: float) -> None:
            sx = x + idx_pad
            top_y = base_y - body.ascent - top_pad * 0.65
            bot_y = base_y + body.descent * 0.6
            mid_y = top_y + (bot_y - top_y) * 0.55
            path = QPainterPath()
            path.moveTo(sx, mid_y)
            path.lineTo(sx + hook_w * 0.22, mid_y - size * 0.05)
            path.lineTo(sx + hook_w * 0.55, bot_y)
            path.lineTo(sx + hook_w, top_y)
            path.lineTo(sx + hook_w + body.width + size * 0.05, top_y)
            old_pen = p.pen()
            old_brush = p.brush()
            p.setPen(QPen(old_pen.color(), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            p.setPen(old_pen)
            p.setBrush(old_brush)
            if idx_box is not None:
                idx_box.draw(p, x, mid_y - size * 0.16)
            body.draw(p, sx + hook_w, base_y)

        return MathBox(width, asc, desc, draw_sqrt)

    if isinstance(node, _Accent):
        body = _measure(node.body, size)
        stroke = max(1.0, size * 0.055)
        extra_top = size * 0.24 if node.kind != "underline" else 0.0
        extra_bot = size * 0.18 if node.kind == "underline" else 0.0
        kind = node.kind

        def draw_accent(p: QPainter, x: float, base_y: float) -> None:
            body.draw(p, x, base_y)
            old_pen = p.pen()
            p.setPen(QPen(old_pen.color(), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            y_top = base_y - body.ascent - size * 0.06
            mid_x = x + body.width / 2.0
            span = max(size * 0.22, body.width * 0.42)
            if kind in ("bar", "overline"):
                p.drawLine(QPointF(x, y_top), QPointF(x + body.width, y_top))
            elif kind == "underline":
                y_bot = base_y + body.descent + size * 0.06
                p.drawLine(QPointF(x, y_bot), QPointF(x + body.width, y_bot))
            elif kind in ("hat", "widehat"):
                p.drawLine(QPointF(mid_x - span, y_top), QPointF(mid_x, y_top - size * 0.14))
                p.drawLine(QPointF(mid_x, y_top - size * 0.14), QPointF(mid_x + span, y_top))
            elif kind in ("tilde", "widetilde"):
                path = QPainterPath()
                path.moveTo(mid_x - span, y_top)
                path.cubicTo(
                    mid_x - span * 0.3, y_top - size * 0.18,
                    mid_x + span * 0.3, y_top + size * 0.12,
                    mid_x + span, y_top - size * 0.04,
                )
                p.drawPath(path)
            elif kind == "vec":
                p.drawLine(QPointF(x, y_top - size * 0.04), QPointF(x + body.width, y_top - size * 0.04))
                p.drawLine(QPointF(x + body.width - size * 0.14, y_top - size * 0.12), QPointF(x + body.width, y_top - size * 0.04))
                p.drawLine(QPointF(x + body.width - size * 0.14, y_top + size * 0.04), QPointF(x + body.width, y_top - size * 0.04))
            elif kind in ("dot", "ddot"):
                r = max(0.8, stroke * 0.9)
                p.setBrush(old_pen.color())
                if kind == "dot":
                    p.drawEllipse(QPointF(mid_x, y_top - r), r, r)
                else:
                    p.drawEllipse(QPointF(mid_x - r * 2.0, y_top - r), r, r)
                    p.drawEllipse(QPointF(mid_x + r * 2.0, y_top - r), r, r)
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(old_pen)

        return MathBox(body.width, body.ascent + extra_top, body.descent + extra_bot, draw_accent)

    if isinstance(node, _Delim):
        body = _measure(node.body, size)
        delim_sz = max(size, body.height * 0.92)
        left_box = _measure(_Glyph(node.left), delim_sz) if node.left else None
        right_box = _measure(_Glyph(node.right), delim_sz) if node.right else None
        lw = left_box.width if left_box else 0.0
        rw = right_box.width if right_box else 0.0
        asc = max(body.ascent, left_box.ascent if left_box else 0.0, right_box.ascent if right_box else 0.0)
        desc = max(body.descent, left_box.descent if left_box else 0.0, right_box.descent if right_box else 0.0)

        def draw_delim(p: QPainter, x: float, base_y: float) -> None:
            if left_box is not None:
                left_box.draw(p, x, base_y)
            body.draw(p, x + lw, base_y)
            if right_box is not None:
                right_box.draw(p, x + lw + body.width, base_y)

        return MathBox(lw + body.width + rw, asc, desc, draw_delim)

    return MathBox(0.0, size * 0.7, size * 0.2, lambda _p, _x, _y: None)


def render_math(latex: str, font_px: float) -> MathBox:
    """把 LaTeX 字符串编译成可直接绘制的 MathBox；任何异常都不会崩溃。"""
    try:
        ast = _Parser(latex or "").parse_seq()
        return _measure(ast, font_px)
    except Exception:
        return _measure(_Glyph(latex or "", upright_text=True), font_px)
