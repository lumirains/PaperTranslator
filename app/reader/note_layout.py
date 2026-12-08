"""便签混排引擎：中英混排均匀两端对齐 + 行内/块级 LaTeX 公式。

为什么不用 Qt 默认 AlignJustify：
- Qt 默认两端对齐会把行尾余量优先全部塞进 ASCII 空格，中文句子里只夹一两个英文词时
  （如「其他柱状图表示实例图 (instance map)、」），英文中间会出现一大段难看的空白。
- 本模块按中文字、英文词、标点、空格、公式切分，把余量均匀摊到整行的汉字间隙与
  中英/公式边界，并限制空格最大拉伸倍数，彻底消除英文词间大空白。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF
from PySide6.QtGui import QFont, QFontMetricsF, QPainter

from .math_render import MathBox, render_math, split_math_segments

_OPEN_PUNCT = frozenset("（(《「【『“‘[{")
_CLOSE_PUNCT = frozenset("）)》」】』”’]}，。、；：！？.,;:!?%‰")


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
    )


def _is_word_char(ch: str) -> bool:
    return ch.isascii() and not ch.isspace() and ch not in _OPEN_PUNCT and ch not in _CLOSE_PUNCT


@dataclass
class _Atom:
    kind: str  # "cjk" | "word" | "open" | "close" | "space" | "math"
    width: float
    text: str = ""
    math: MathBox | None = None
    math_scale: float = 1.0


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


@dataclass
class NoteLayoutResult:
    lines: list[LayoutLine]
    line_count: int
    spacing: float
    glyph_height: float
    total_height: float  # 不含上下 PAD_Y 与重试按钮的纯内容高度（pt）
    has_math: bool = False


def _tokenize_text(text: str, metrics: QFontMetricsF) -> list[_Atom]:
    atoms: list[_Atom] = []
    i = 0
    n = len(text)
    space_w = metrics.horizontalAdvance(" ")
    while i < n:
        ch = text[i]
        if ch.isspace():
            while i < n and text[i].isspace():
                i += 1
            atoms.append(_Atom("space", space_w, " "))
            continue
        if ch in _OPEN_PUNCT:
            atoms.append(_Atom("open", metrics.horizontalAdvance(ch), ch))
            i += 1
            continue
        if ch in _CLOSE_PUNCT:
            atoms.append(_Atom("close", metrics.horizontalAdvance(ch), ch))
            i += 1
            continue
        if _is_word_char(ch):
            start = i
            while i < n and _is_word_char(text[i]):
                i += 1
            word = text[start:i]
            atoms.append(_Atom("word", metrics.horizontalAdvance(word), word))
            continue
        # 汉字或其它独立符号：单字切分以便行尾均匀对齐
        atoms.append(_Atom("cjk", metrics.horizontalAdvance(ch), ch))
        i += 1
    return atoms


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
            chunks.append([_Atom("word", cur_w, cur)])
            cur = ch
            cur_w = cw
        else:
            cur += ch
            cur_w += cw
    if cur:
        chunks.append([_Atom("word", cur_w, cur)])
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

    result_lines: list[LayoutLine] = []
    cursor_y = pad_y  # 页面 pt 坐标下的当前行顶
    has_math = False

    def emit_line(
        atoms: list[_Atom],
        do_justify: bool,
        display_math: bool = False,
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

        if display_math and atoms:
            w = sum(a.width for a in atoms)
            start = scaled_x + max(0.0, (scaled_w - w) / 2.0)
            placed = _place_line(atoms, start, scaled_w, justify=False, space_w=space_w)
        else:
            placed = _place_line(atoms, scaled_x, scaled_w, justify=do_justify, space_w=space_w)

        baseline_pt = cursor_y + extra_top + ascent_px / scale
        rule_pt = cursor_y + extra_top + base_rule_offset + extra_bot
        result_lines.append(
            LayoutLine(
                items=placed,
                baseline_y=baseline_pt * scale,
                rule_y=rule_pt,
                is_display_math=display_math,
            )
        )
        cursor_y += line_h

    for paragraph in paragraphs:
        if not paragraph:
            emit_line([], do_justify=False)
            continue

        segments = split_math_segments(paragraph)
        inline_atoms: list[_Atom] = []

        def flush_inline() -> None:
            if not inline_atoms:
                return
            wrapped = _wrap_atoms(inline_atoms, scaled_w, metrics)
            for idx, line_atoms in enumerate(wrapped):
                is_last = idx == len(wrapped) - 1
                emit_line(line_atoms, do_justify=justify and not is_last)
            inline_atoms.clear()

        for kind, content in segments:
            if kind == "text":
                inline_atoms.extend(_tokenize_text(content, metrics))
                continue

            has_math = True
            box = render_math(content, font_size * scale)
            m_scale = min(1.0, scaled_w / box.width) if box.width > scaled_w and box.width > 0 else 1.0
            atom = _Atom("math", box.width * m_scale, text=content, math=box, math_scale=m_scale)
            if kind == "display":
                flush_inline()
                emit_line([atom], do_justify=False, display_math=True)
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
    )


def paint_note_layout(
    painter: QPainter,
    layout: NoteLayoutResult,
    font: QFont,
    scale: float,
) -> None:
    """在 scale 倍坐标系下把所有文字和矢量公式绘出。"""
    painter.save()
    painter.scale(1.0 / scale, 1.0 / scale)
    for line in layout.lines:
        base_y = line.baseline_y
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
                painter.setFont(font)
                painter.drawText(QPointF(placed.x, base_y), atom.text)
    painter.restore()
