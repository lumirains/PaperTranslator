"""便签混排引擎：中英混排均匀两端对齐 + 行内/块级 LaTeX 公式。

为什么不用 Qt 默认 AlignJustify：
- Qt 默认两端对齐会把行尾余量优先全部塞进 ASCII 空格，中文句子里只夹一两个英文词时
  （如「其他柱状图表示实例图 (instance map)、」），英文中间会出现一大段难看的空白。
- 本模块按中文字、英文词、标点、空格、公式切分，把余量均匀摊到整行的汉字间隙与
  中英/公式边界，并限制空格最大拉伸倍数，彻底消除英文词间大空白。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen

from .math_render import MathBox, render_math, split_math_segments

_OPEN_PUNCT = frozenset("（(《「【『“‘[{")
_CLOSE_PUNCT = frozenset("）)》」】』”’]}，。、；：！？.,;:!?%‰")
_CODE_BG = QColor("#EFE7D6")
_QUOTE_BAR = QColor("#C08A3A")

# 行内 Markdown 标记（只在非公式文本段里匹配，不会误伤公式里的 * 或 _）
_MD_INLINE_RE = re.compile(
    r"`([^`\n]+)`"
    r"|\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*"
    r"|\*\*(?=\S)(.+?)(?<=\S)\*\*"
    r"|__(?=\S)(.+?)(?<=\S)__"
    r"|~~(?=\S)(.+?)(?<=\S)~~"
    r"|\*(?=\S)([^*\n]+?)(?<=\S)\*"
)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$")
_MD_BULLET_RE = re.compile(r"^[-*•]\s+(.*)$")
_MD_QUOTE_RE = re.compile(r"^>\s*(.*)$")


def parse_markdown_runs(
    text: str, default_bold: bool = False
) -> list[tuple[str, bool, bool, bool, bool]]:
    """把行内 Markdown 切成 [(文本, bold, italic, code, strike)]。"""
    if not text:
        return []
    runs: list[tuple[str, bool, bool, bool, bool]] = []
    pos = 0
    for match in _MD_INLINE_RE.finditer(text):
        if match.start() > pos:
            runs.append((text[pos : match.start()], default_bold, False, False, False))
        if match.group(1) is not None:
            runs.append((match.group(1), default_bold, False, True, False))
        elif match.group(2) is not None:
            runs.append((match.group(2), True, True, False, False))
        elif match.group(3) is not None:
            runs.append((match.group(3), True, False, False, False))
        elif match.group(4) is not None:
            runs.append((match.group(4), True, False, False, False))
        elif match.group(5) is not None:
            runs.append((match.group(5), default_bold, False, False, True))
        elif match.group(6) is not None:
            runs.append((match.group(6), default_bold, True, False, False))
        pos = match.end()
    if pos < len(text):
        runs.append((text[pos:], default_bold, False, False, False))
    return runs


@dataclass
class _Atom:
    kind: str  # "cjk" | "word" | "open" | "close" | "space" | "math"
    width: float
    text: str = ""
    math: MathBox | None = None
    math_scale: float = 1.0
    bold: bool = False
    italic: bool = False
    code: bool = False
    strike: bool = False


@dataclass
class PlacedItem:
    x: float  # 4x 空间坐标
    atom: _Atom


@dataclass
class LayoutLine:
    items: list[PlacedItem]
    baseline_y: float  # 4x 空间坐标
    rule_y: float  # 页面 pt 坐标（直接画横线用）
    is_display_math: bool = False
    is_quote: bool = False
    quote_x: float = 0.0
    ascent_px: float = 0.0
    descent_px: float = 0.0


@dataclass
class NoteLayoutResult:
    lines: list[LayoutLine]
    line_count: int
    spacing: float
    glyph_height: float
    total_height: float  # 不含上下 PAD_Y 与重试按钮的纯内容高度（pt）
    has_math: bool = False
    has_markdown: bool = False


def _styled_font(base: QFont, bold: bool, italic: bool, code: bool) -> QFont:
    if not bold and not italic and not code:
        return base
    font = QFont(base)
    if code:
        font.setFamily("Consolas")
        font.setPixelSize(max(6, int(round(base.pixelSize() * 0.94))))
    if bold:
        font.setBold(True)
    if italic:
        font.setItalic(True)
    return font


def _tokenize_text(
    text: str,
    metrics: QFontMetricsF,
    bold: bool = False,
    italic: bool = False,
    code: bool = False,
    strike: bool = False,
) -> list[_Atom]:
    if code:
        pad = max(2.0, metrics.height() * 0.18)
        return [
            _Atom(
                "word",
                metrics.horizontalAdvance(text) + 2 * pad,
                text,
                bold=bold,
                italic=italic,
                code=True,
                strike=strike,
            )
        ]
    atoms: list[_Atom] = []
    i = 0
    n = len(text)
    space_w = metrics.horizontalAdvance(" ")
    while i < n:
        ch = text[i]
        if ch.isspace():
            while i < n and text[i].isspace():
                i += 1
            atoms.append(_Atom("space", space_w, " ", bold=bold, italic=italic, strike=strike))
            continue
        if ch in _OPEN_PUNCT:
            atoms.append(
                _Atom("open", metrics.horizontalAdvance(ch), ch, bold=bold, italic=italic, strike=strike)
            )
            i += 1
            continue
        if ch in _CLOSE_PUNCT:
            atoms.append(
                _Atom("close", metrics.horizontalAdvance(ch), ch, bold=bold, italic=italic, strike=strike)
            )
            i += 1
            continue
        if _is_word_char(ch):
            start = i
            while i < n and _is_word_char(text[i]):
                i += 1
            word = text[start:i]
            atoms.append(
                _Atom("word", metrics.horizontalAdvance(word), word, bold=bold, italic=italic, strike=strike)
            )
            continue
        # 汉字或其它独立符号：单字切分以便行尾均匀对齐
        atoms.append(
            _Atom("cjk", metrics.horizontalAdvance(ch), ch, bold=bold, italic=italic, strike=strike)
        )
        i += 1
    return atoms


def _is_word_char(ch: str) -> bool:
    return ch.isascii() and not ch.isspace() and ch not in _OPEN_PUNCT and ch not in _CLOSE_PUNCT


def _group_clusters(atoms: list[_Atom]) -> list[list[_Atom]]:
    """按标点避头尾规则把原子打包成不可拆分的最小换行单元。"""
    clusters: list[list[_Atom]] = []
    i = 0
    n = len(atoms)
    while i < n:
        group: list[_Atom] = []
        # 开括号黏到后面的词/字/公式上，避免孤立在行尾
        while i < n and atoms[i].kind == "open":
            group.append(atoms[i])
            i += 1
        if i < n:
            group.append(atoms[i])
            i += 1
        # 闭括号与句读标点黏到前面的词/字/公式上，避免出现在行首
        while i < n and atoms[i].kind == "close":
            group.append(atoms[i])
            i += 1
        if group:
            clusters.append(group)
    return clusters


def _split_long_word(atom: _Atom, max_w: float, metrics: QFontMetricsF) -> list[list[_Atom]]:
    """超宽英文/URL 不得不折行时按字符拆开，避免冲出便签边界。"""
    chunks: list[list[_Atom]] = []
    cur = ""
    cur_w = 0.0
    for ch in atom.text:
        cw = metrics.horizontalAdvance(ch)
        if cur and cur_w + cw > max_w:
            chunks.append(
                [
                    _Atom(
                        "word",
                        cur_w,
                        cur,
                        bold=atom.bold,
                        italic=atom.italic,
                        code=atom.code,
                        strike=atom.strike,
                    )
                ]
            )
            cur = ch
            cur_w = cw
        else:
            cur += ch
            cur_w += cw
    if cur:
        chunks.append(
            [
                _Atom(
                    "word",
                    cur_w,
                    cur,
                    bold=atom.bold,
                    italic=atom.italic,
                    code=atom.code,
                    strike=atom.strike,
                )
            ]
        )
    return chunks


def _wrap_atoms(atoms: list[_Atom], max_w: float, metrics: QFontMetricsF) -> list[list[_Atom]]:
    clusters = _group_clusters(atoms)
    lines: list[list[_Atom]] = []
    cur: list[_Atom] = []
    cur_w = 0.0

    for cluster in clusters:
        # 行首不留多余空格
        if not cur and len(cluster) == 1 and cluster[0].kind == "space":
            continue
        cw = sum(a.width for a in cluster)
        if cur and cur_w + cw > max_w:
            while cur and cur[-1].kind == "space":
                cur.pop()
            if cur:
                lines.append(cur)
            cur = []
            cur_w = 0.0
            if len(cluster) == 1 and cluster[0].kind == "space":
                continue

        if cw > max_w and len(cluster) == 1 and cluster[0].kind == "word":
            for piece in _split_long_word(cluster[0], max_w, metrics):
                pw = piece[0].width
                if cur and cur_w + pw > max_w:
                    lines.append(cur)
                    cur = []
                    cur_w = 0.0
                cur.extend(piece)
                cur_w += pw
            continue

        cur.extend(cluster)
        cur_w += cw

    while cur and cur[-1].kind == "space":
        cur.pop()
    if cur:
        lines.append(cur)
    return lines


def _place_line(
    atoms: list[_Atom],
    start_x: float,
    max_w: float,
    justify: bool,
    space_w: float,
) -> list[PlacedItem]:
    """把一行原子排成坐标；两端对齐时把余量均匀摊到汉字间隙、中英边界与受限空格。"""
    if not atoms:
        return []
    natural = sum(a.width for a in atoms)
    extra = max_w - natural
    n = len(atoms)

    # 末行、不需对齐、或余量过大（超过行宽 42%）时保持自然左对齐
    if not justify or n <= 1 or extra <= 0.5 or extra > max_w * 0.42:
        out: list[PlacedItem] = []
        x = start_x
        for atom in atoms:
            out.append(PlacedItem(x, atom))
            x += atom.width
        return out

    # 计算每个位置 i（紧跟 atoms[i] 之后）是否可拉伸及其上限
    # space 原子本身作为可伸缩空隙（上限 +0.8 倍空格宽），避免英文词间大空白
    slot_cap: list[float] = [0.0] * n
    slot_weight: list[float] = [0.0] * n
    for i in range(n - 1):
        left = atoms[i]
        right = atoms[i + 1]
        if left.kind == "space":
            slot_weight[i] = 1.2
            slot_cap[i] = space_w * 0.8
            continue
        if right.kind == "space":
            continue  # 空格拉伸算在 space 原子自己身上，不重复加两次
        if left.kind == "open" or right.kind == "close":
            continue  # 括号紧贴内容，不拉散
        # 汉字之间、中英边界、公式边界全部均匀分摊余量
        slot_weight[i] = 1.0
        slot_cap[i] = extra

    add = [0.0] * n
    remaining = extra
    # 最多两轮水位分配：先按权重摊，触达空格上限后把剩余量继续摊给汉字/边界间隙
    for _ in range(3):
        active = [i for i in range(n - 1) if slot_weight[i] > 0 and add[i] < slot_cap[i] - 1e-6]
        if not active or remaining <= 1e-3:
            break
        total_w = sum(slot_weight[i] for i in active)
        spent = 0.0
        for i in active:
            share = remaining * (slot_weight[i] / total_w)
            room = slot_cap[i] - add[i]
            delta = min(share, room)
            add[i] += delta
            spent += delta
        remaining -= spent
        if spent <= 1e-4:
            break

    out = []
    x = start_x
    for i, atom in enumerate(atoms):
        out.append(PlacedItem(x, atom))
        x += atom.width + add[i]
    return out


def layout_note_text(
    text: str,
    font: QFont,
    content_width: float,
    pad_x: float,
    pad_y: float,
    font_size: float,
    line_ratio: float,
    rule_gap: float,
    scale: float,
    justify: bool = True,
) -> NoteLayoutResult:
    """把整段便签文本排成带基线与横线位置的行列表（内部坐标在 scale 倍空间）。"""
    metrics = QFontMetricsF(font)
    glyph_height = metrics.height() / scale
    ascent_px = metrics.ascent()
    descent_px = metrics.descent()
    space_w = metrics.horizontalAdvance(" ")
    spacing = max(font_size * line_ratio, glyph_height + rule_gap + 1.5)
    base_rule_offset = min(glyph_height + rule_gap, spacing - 1.0)

    scaled_w = content_width * scale
    scaled_x = pad_x * scale
    paragraphs = (text or "").replace("\r\n", "\n").split("\n")

    font_cache: dict[tuple[bool, bool, bool], tuple[QFont, QFontMetricsF]] = {
        (False, False, False): (font, metrics)
    }

    def get_font_metrics(bold: bool, italic: bool, code: bool) -> tuple[QFont, QFontMetricsF]:
        key = (bold, italic, code)
        pair = font_cache.get(key)
        if pair is None:
            f = _styled_font(font, bold, italic, code)
            pair = (f, QFontMetricsF(f))
            font_cache[key] = pair
        return pair

    result_lines: list[LayoutLine] = []
    cursor_y = pad_y  # 页面 pt 坐标下的当前行顶
    has_math = False
    has_markdown = False

    def emit_line(
        atoms: list[_Atom],
        do_justify: bool,
        display_math: bool = False,
        indent_px: float = 0.0,
        is_quote: bool = False,
    ) -> None:
        nonlocal cursor_y
        max_asc = ascent_px
        max_desc = descent_px
        for atom in atoms:
            if atom.math is not None:
                max_asc = max(max_asc, atom.math.ascent * atom.math_scale)
                max_desc = max(max_desc, atom.math.descent * atom.math_scale)
        extra_top = max(0.0, (max_asc - ascent_px) / scale)
        extra_bot = max(0.0, (max_desc - descent_px) / scale)
        line_h = spacing + extra_top + extra_bot

        line_x = scaled_x + indent_px
        line_w = max(20.0 * scale, scaled_w - indent_px)
        if display_math and atoms:
            w = sum(a.width for a in atoms)
            start = line_x + max(0.0, (line_w - w) / 2.0)
            placed = _place_line(atoms, start, line_w, justify=False, space_w=space_w)
        else:
            placed = _place_line(atoms, line_x, line_w, justify=do_justify, space_w=space_w)

        baseline_pt = cursor_y + extra_top + ascent_px / scale
        rule_pt = cursor_y + extra_top + base_rule_offset + extra_bot
        result_lines.append(
            LayoutLine(
                items=placed,
                baseline_y=baseline_pt * scale,
                rule_y=rule_pt,
                is_display_math=display_math,
                is_quote=is_quote,
                quote_x=scaled_x + 2.0 * scale,
                ascent_px=ascent_px,
                descent_px=descent_px,
            )
        )
        cursor_y += line_h

    for paragraph in paragraphs:
        if not paragraph:
            emit_line([], do_justify=False)
            continue

        default_bold = False
        indent_px = 0.0
        is_quote = False
        body_para = paragraph
        if justify:  # 仅对正常译文解析块级 Markdown，报错/加载提示原样显示
            m_head = _MD_HEADING_RE.match(paragraph)
            m_bul = _MD_BULLET_RE.match(paragraph) if m_head is None else None
            m_quo = _MD_QUOTE_RE.match(paragraph) if m_head is None and m_bul is None else None
            if m_head is not None:
                body_para = m_head.group(1)
                default_bold = True
                has_markdown = True
            elif m_bul is not None:
                body_para = "• " + m_bul.group(1)
                indent_px = 4.0 * scale
                has_markdown = True
            elif m_quo is not None:
                body_para = m_quo.group(1)
                indent_px = 8.0 * scale
                is_quote = True
                has_markdown = True

        segments = split_math_segments(body_para)
        inline_atoms: list[_Atom] = []
        avail_w = max(20.0 * scale, scaled_w - indent_px)

        def flush_inline() -> None:
            if not inline_atoms:
                return
            wrapped = _wrap_atoms(inline_atoms, avail_w, metrics)
            for idx, line_atoms in enumerate(wrapped):
                is_last = idx == len(wrapped) - 1
                emit_line(
                    line_atoms,
                    do_justify=justify and not is_last,
                    indent_px=indent_px,
                    is_quote=is_quote,
                )
            inline_atoms.clear()

        for kind, content in segments:
            if kind == "text":
                if justify:
                    runs = parse_markdown_runs(content, default_bold=default_bold)
                else:
                    runs = [(content, False, False, False, False)]
                for piece, bold, italic, code, strike in runs:
                    if bold or italic or code or strike:
                        has_markdown = True
                    _f, fm = get_font_metrics(bold, italic, code)
                    inline_atoms.extend(
                        _tokenize_text(
                            piece, fm, bold=bold, italic=italic, code=code, strike=strike
                        )
                    )
                continue

            has_math = True
            box = render_math(content, font_size * scale)
            m_scale = min(1.0, avail_w / box.width) if box.width > avail_w and box.width > 0 else 1.0
            atom = _Atom("math", box.width * m_scale, text=content, math=box, math_scale=m_scale)
            if kind == "display":
                flush_inline()
                emit_line([atom], do_justify=False, display_math=True, indent_px=indent_px)
            else:
                inline_atoms.append(atom)
        flush_inline()

    if not result_lines:
        emit_line([], do_justify=False)

    return NoteLayoutResult(
        lines=result_lines,
        line_count=len(result_lines),
        spacing=spacing,
        glyph_height=glyph_height,
        total_height=max(spacing, cursor_y - pad_y),
        has_math=has_math,
        has_markdown=has_markdown,
    )


def paint_note_layout(
    painter: QPainter,
    layout: NoteLayoutResult,
    font: QFont,
    scale: float,
) -> None:
    """在 scale 倍坐标系下把所有文字（含 Markdown 样式）和矢量公式绘出。"""
    painter.save()
    painter.scale(1.0 / scale, 1.0 / scale)
    styled_cache: dict[tuple[bool, bool, bool], QFont] = {(False, False, False): font}
    text_pen = painter.pen()

    for line in layout.lines:
        base_y = line.baseline_y
        if line.is_quote:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_QUOTE_BAR)
            painter.drawRoundedRect(
                QRectF(
                    line.quote_x,
                    base_y - line.ascent_px * 0.9,
                    2.0 * scale,
                    (line.ascent_px + line.descent_px) * 0.95,
                ),
                1.0 * scale,
                1.0 * scale,
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(text_pen)

        for placed in line.items:
            atom = placed.atom
            if atom.math is not None:
                if atom.math_scale < 0.999:
                    painter.save()
                    painter.translate(placed.x, base_y)
                    painter.scale(atom.math_scale, atom.math_scale)
                    atom.math.draw(painter, 0.0, 0.0)
                    painter.restore()
                else:
                    atom.math.draw(painter, placed.x, base_y)
            elif atom.text and atom.kind != "space":
                key = (atom.bold, atom.italic, atom.code)
                f = styled_cache.get(key)
                if f is None:
                    f = _styled_font(font, *key)
                    styled_cache[key] = f
                if atom.code:
                    fm = QFontMetricsF(f)
                    pad = max(2.0, fm.height() * 0.18)
                    pill = QRectF(
                        placed.x,
                        base_y - fm.ascent() * 0.96,
                        atom.width,
                        fm.height() * 0.96,
                    )
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(_CODE_BG)
                    painter.drawRoundedRect(pill, 2.5 * scale, 2.5 * scale)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(text_pen)
                    painter.setFont(f)
                    painter.drawText(QPointF(placed.x + pad, base_y), atom.text)
                else:
                    painter.setFont(f)
                    painter.drawText(QPointF(placed.x, base_y), atom.text)
                if atom.strike:
                    strike_y = base_y - line.ascent_px * 0.34
                    painter.setPen(QPen(text_pen.color(), max(1.0, 0.7 * scale)))
                    painter.drawLine(
                        QPointF(placed.x, strike_y), QPointF(placed.x + atom.width, strike_y)
                    )
                    painter.setPen(text_pen)
    painter.restore()
