"""阅读器、便签、荧光笔与本地服务的离屏冒烟。

覆盖：PDF 页尺寸读取、位图渲染、适合宽度、缩放上下限、翻页与页面虚拟化、
绘制不抛异常（QPainter 导入）、阅读位置记忆、sidecar 数据读写、论文库扫描、
框选局部渲染、OCR + Mock 翻译、失败便签与重试、便签几何/落盘、
荧光笔勾画/整笔擦除/重开恢复、本地服务空 Key 与 localhost 跳过代理。

用法：
    set QT_QPA_PLATFORM=offscreen && python scripts/reader_smoke.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 临时 APPDATA：冒烟测试不碰真实配置，也不会写进用户目录
_SMOKE_APPDATA = Path(tempfile.mkdtemp(prefix="pt_appdata_"))
os.environ["APPDATA"] = str(_SMOKE_APPDATA)
# 便携模式下数据目录默认在程序目录，测试同样隔离到临时位置
os.environ["PAPERTRANSLATOR_HOME"] = str(_SMOKE_APPDATA / "PaperTranslator")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from app.library import scan_papers
from app.notes import (
    Note,
    NoteStore,
    PaperMeta,
    count_notes,
    load_meta,
    save_meta,
    sidecar_dir,
)
from app.reader.page_item import read_page_sizes
from app.reader.view import ReaderView

PASSED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"  [ok] {name}" + (f" — {detail}" if detail else ""))
        return
    raise AssertionError(f"{name} 失败 {detail}")


def make_pdf(path: Path, pages: int = 20) -> None:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.pdfgen import canvas

    width, height = LETTER
    doc = canvas.Canvas(str(path), pagesize=LETTER)
    for index in range(pages):
        doc.setFont("Helvetica-Bold", 18)
        doc.drawString(72, height - 90, f"Test Paper Page {index + 1}")
        doc.setFont("Helvetica", 11)
        for line in range(22):
            doc.drawString(
                72,
                height - 130 - line * 16,
                f"Line {line + 1}: the quick brown fox jumps over the lazy dog.",
            )
        doc.showPage()
    doc.save()


def pump(app: QApplication, seconds: float, until=None) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return bool(until is not None and until())


def main() -> int:
    app = QApplication.instance() or QApplication([])
    temp = Path(tempfile.mkdtemp(prefix="pt_reader_"))
    pdf = temp / "paper.pdf"
    make_pdf(pdf)

    try:
        print("1) 页尺寸")
        sizes = read_page_sizes(pdf)
        check("页数正确", len(sizes) == 20, f"{len(sizes)} 页")
        check("页面尺寸合理", 600 < sizes[0][0] < 620 and 780 < sizes[0][1] < 800, str(sizes[0]))

        print("2) 打开文档")
        view = ReaderView()
        view.resize(1000, 800)
        view.show()
        view.open_document(pdf, sizes, gap=16, prefetch=2)
        view.fit_width()
        app.processEvents()

        expected = 1000.0 / (max(w for w, _h in sizes) + 2 * ReaderView.MARGIN)
        check(
            "适合宽度",
            abs(view.scale_factor() - expected) / expected < 0.02,
            f"scale={view.scale_factor():.3f}",
        )

        rendered = pump(app, 8.0, lambda: view._items[0].has_bitmap)
        check("首屏渲染完成", rendered, f"render_scale={view._items[0]._render_scale:.2f}")

        bitmap_image = view._items[0]._pixmap.toImage()
        step_x = max(1, bitmap_image.width() // 40)
        step_y = max(1, bitmap_image.height() // 40)
        samples = [
            bitmap_image.pixelColor(x, y).lightness()
            for x in range(0, bitmap_image.width(), step_x)
            for y in range(0, bitmap_image.height(), step_y)
        ]
        ink = sum(1 for value in samples if value < 200) / max(1, len(samples))
        check("位图里确实有正文像素", 0.01 < ink < 0.9, f"{ink:.1%} 非白")

        print("3) 虚拟化")
        bitmap_count = sum(1 for item in view._items if item.has_bitmap)
        check("只渲染可见页 ±2", 1 <= bitmap_count <= 4, f"{bitmap_count} 页有位图")

        view.go_to_page(10)
        moved = pump(app, 8.0, lambda: view._items[10].has_bitmap and view.current_page() == 10)
        check("翻页到第 11 页", moved, f"current_page={view.current_page() + 1}")
        released = pump(app, 2.0, lambda: not view._items[0].has_bitmap)
        check("远处页面已释放", released, "首屏位图已回收")

        print("4) 缩放")
        view.set_zoom(10.0)
        check("放大上限 400%", abs(view.scale_factor() - 4.0) < 1e-6, f"{view.scale_factor():.2f}")
        view.set_zoom(0.01)
        check("缩小下限 25%", abs(view.scale_factor() - 0.25) < 1e-6, f"{view.scale_factor():.2f}")
        view.fit_width()
        app.processEvents()

        print("5) 滚动位置")
        view.set_scroll_fraction(0.5)
        app.processEvents()
        check("滚动比例可往返", abs(view.scroll_fraction() - 0.5) < 0.03, f"{view.scroll_fraction():.3f}")

        base_value = view.verticalScrollBar().value()
        view._scroll_by(120)
        eased = pump(app, 1.5, lambda: view._scroll_target is None)
        moved = view.verticalScrollBar().value() - base_value
        check("滚轮缓动收敛", eased and 100 <= moved <= 140, f"Δ={moved}px")

        print("6) 绘制不抛异常")
        page_rect = view._items[10].sceneBoundingRect()
        image = QImage(240, 340, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        view.scene().render(painter, QRectF(image.rect()), page_rect)
        painter.end()
        colors = {image.pixel(x, y) for x in range(0, 240, 8) for y in range(0, 340, 8)}
        check("页面绘制出内容", len(colors) > 1, f"{len(colors)} 种颜色")

        print("7) 位置记忆")
        meta = PaperMeta(pdf=str(pdf), abstract="abstract text", last_page=7, last_scroll=0.42)
        save_meta(meta)
        loaded = load_meta(pdf)
        check("meta 落盘在论文同名文件夹", sidecar_dir(pdf) == pdf.parent / pdf.stem)
        check(
            "meta 字段往返",
            loaded.abstract == "abstract text" and loaded.last_page == 7 and abs(loaded.last_scroll - 0.42) < 1e-6,
            f"page={loaded.last_page} scroll={loaded.last_scroll}",
        )

        print("8) 便签数据")
        store = NoteStore(pdf)
        first = Note(
            id="n_20261127_120000_ab12",
            page=3,
            rect=(72.0, 420.0, 280.0, 512.0),
            width=208.0,
            source_text="source",
            translated_text="译文",
            image="images/n_20261127_120000_ab12.png",
        )
        store.add(first)
        store.add(
            Note(id="n_20261127_120001_cd34", page=4, rect=(72.0, 300.0, 272.0, 360.0), width=200.0)
        )
        check("便签数量", count_notes(pdf) == 2)
        reloaded = store.load()
        check(
            "rect/width 往返",
            reloaded[0].rect == (72.0, 420.0, 280.0, 512.0) and reloaded[0].width == 208.0,
            str(reloaded[0].rect),
        )
        store.remove("n_20261127_120000_ab12")
        check("删除便签", count_notes(pdf) == 1)

        print("9) 论文库扫描")
        entries = scan_papers([str(temp)], [str(pdf)])
        check("扫描到论文", len(entries) == 1, entries[0].name if entries else "空")
        check("带出便签数", entries[0].note_count == 1, f"{entries[0].note_count} 条")

        print("10) 窗口接线")
        from app.config import AppConfig
        from app.home import HomeWindow
        from app.reader.window import ReaderWindow

        cfg = AppConfig()
        cfg.library.dirs = [str(temp)]
        home = HomeWindow(cfg)
        home.show()
        app.processEvents()
        check("主界面列出论文", home._list.count() == 1, f"{home._list.count()} 项")

        print("10b) 主界面搜索与筛选")
        check("初始显示列表", not home._list.isHidden() and home._empty.isHidden())
        home._search.setText("zzz-no-match")
        app.processEvents()
        check("搜索无匹配显示空状态", home._list.count() == 0 and not home._empty.isHidden())
        check("无匹配时出现清除筛选", not home._empty_clear.isHidden() and home._empty_open.isHidden())
        home._clear_filters()
        app.processEvents()
        check("清除筛选恢复列表", home._list.count() == 1)
        home._search.setText("PAPER")
        check("搜索不区分大小写", home._list.count() == 1)
        home._search.clear()
        home._pill_noted.click()
        check("有便签筛选保留已标注论文", home._list.count() == 1)
        home._pill_all.click()
        grabbed = home.grab()
        check("主界面可离屏渲染", not grabbed.isNull() and grabbed.width() >= 640)
        home._cfg.library.dirs = []
        home._cfg.library.recent = []
        home.refresh()
        check("无论文显示引导空状态", not home._empty.isHidden() and not home._empty_open.isHidden())
        home._cfg.library.dirs = [str(temp)]
        home.refresh()

        window = ReaderWindow(pdf, cfg)
        window.show()
        restored = pump(app, 6.0, lambda: window._page_input.page > 1)
        check("恢复上次阅读位置", restored, f"第 {window._page_input.page} 页")
        check("页码上限正确", window._page_input.max_page == len(sizes))

        window._zoom.setCurrentText("200%")
        app.processEvents()
        check("工具栏缩放下发", abs(window._view.scale_factor() - 2.0) < 0.02, f"{window._view.scale_factor():.2f}")

        window._page_input.setText("5")
        window._page_input.returnPressed.emit()
        jumped = pump(app, 2.0, lambda: window._page_input.page == 5 and window._view.current_page() == 4)
        check(
            "页码输入可以跳页",
            jumped,
            f"label={window._page_input.page} view={window._view.current_page() + 1}",
        )

        window.close()
        app.processEvents()
        check("关闭时保存阅读位置", load_meta(pdf).last_scroll > 0.0, f"{load_meta(pdf).last_scroll:.3f}")
        home.close()

        print("11) 应用级接线")
        from app.main import AppController

        # 先落一份 mock 配置：否则 AppController 会认为首次使用，弹出模态设置面板卡住测试
        config_dir = _SMOKE_APPDATA / "PaperTranslator"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.json").write_text(
            json.dumps({"llm": {"provider": "mock"}, "ocr": {"gpu": "off"}}),
            encoding="utf-8",
        )

        controller = AppController(app)
        controller.start()
        controller._home.hide()
        controller.open_paper(str(pdf))
        pump(app, 2.0, lambda: len(controller._readers) == 1)
        check("打开论文生成阅读器窗口", len(controller._readers) == 1)
        if controller._readers:
            opened = next(iter(controller._readers.values()))
            check("窗口标题带文件名", "paper.pdf" in opened.windowTitle(), opened.windowTitle())
            check(
                "最近打开已记录",
                any(Path(item).name == "paper.pdf" for item in controller._cfg.library.recent),
            )
            opened.close()
            pump(app, 2.0, lambda: len(controller._readers) == 0)
            check("关闭后从窗口表移除", len(controller._readers) == 0)
        controller.quit()
        app.processEvents()

        print("12) 选区局部渲染")
        from app.reader.page_item import render_region

        region = render_region(pdf, 0, (60.0, 690.0, 540.0, 740.0), dpi=200.0)
        check(
            "选区图像尺寸符合 200 DPI",
            abs(region.shape[1] - 1345) < 8 and abs(region.shape[0] - 150) < 8,
            str(region.shape),
        )
        region_ink = float((region.mean(axis=2) < 200).mean())
        check("选区图像含文字像素", 0.005 < region_ink < 0.9, f"{region_ink:.1%}")

        print("12b) 摘要注入")
        from app.config import build_system_prompt
        from app.translator import with_abstract

        plain = build_system_prompt("")
        with_abstract_prompt = build_system_prompt("本文提出 CLIP。")
        check("无摘要时不出现摘要段", "【论文摘要】" not in plain)
        check(
            "有摘要时注入摘要段",
            "【论文摘要】" in with_abstract_prompt and "CLIP" in with_abstract_prompt,
        )
        injected = with_abstract(cfg, "CLIP 摘要")
        check("翻译配置携带摘要", "CLIP 摘要" in injected.llm.system_prompt)
        check("原配置不被修改", "CLIP 摘要" not in cfg.llm.system_prompt)

        print("13) 便签落点与高度")
        from app.reader.note_item import NoteItem as SmokeNoteItem
        from app.reader.note_item import default_note_origin as smoke_origin

        page = view.page_item(0)
        origin = smoke_origin(QRectF(100, 400, 200, 60), 200, 100, page.page_width, page.page_height)
        check(
            "默认落在选区正下方",
            abs(origin.x() - 100) < 0.5 and abs(origin.y() - 464) < 0.5,
            f"({origin.x():.0f}, {origin.y():.0f})",
        )
        above = smoke_origin(QRectF(100, 700, 200, 60), 200, 100, page.page_width, page.page_height)
        check("底部放不下改放上方", above.y() < 700, f"y={above.y():.0f}")

        smoke_note = Note(id="n_smoke", page=0, rect=(100, 300, 300, 340), width=200)
        note_item = SmokeNoteItem(smoke_note, page, cfg.ui)
        note_item.set_text("一行", "ok")
        short_height = note_item.note_height
        note_item.set_text("这是一段比较长的译文，用来验证便签高度随内容增长而不是留一大段空白。" * 3, "ok")
        long_height = note_item.note_height
        check("高度随内容增长", long_height > short_height * 3, f"{short_height:.0f} -> {long_height:.0f}")

        note_item.set_width(340)
        check("改宽度后高度重算", note_item.note_height < long_height, f"{long_height:.0f} -> {note_item.note_height:.0f}")

        note_item.set_page_pos(120, 200)
        synced = note_item.sync_note()
        check(
            "便签矩形换算为 PDF 坐标",
            abs(synced.rect[0] - 120) < 0.01 and abs(synced.rect[2] - 460) < 0.01,
            str(tuple(round(v, 1) for v in synced.rect)),
        )

        check(
            "字号按页面 pt 解释",
            abs(note_item._glyph_height - cfg.ui.note_font_size) < 1.6,
            f"glyph={note_item._glyph_height:.1f}pt",
        )
        rule_offset = min(
            note_item._glyph_height + cfg.ui.note_rule_gap, note_item._spacing - 1.0
        )
        check(
            "行线离文字底部为配置值",
            abs((rule_offset - note_item._glyph_height) - cfg.ui.note_rule_gap) < 0.01,
            f"gap={rule_offset - note_item._glyph_height:.1f}pt",
        )

        note_item.set_width(50)
        check("宽度下限 120pt", note_item.note_width >= 120.0, f"{note_item.note_width:.0f}pt")
        note_item.set_width(5000)
        check(
            "宽度不超过页宽边距",
            note_item.note_width <= page.page_width - 48 + 0.01,
            f"{note_item.note_width:.0f}pt",
        )

        # 模拟拖右边缘：宽度跟着鼠标走，高度重算
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QGraphicsSceneMouseEvent

        def scene_event(kind, local, scene_point):
            event = QGraphicsSceneMouseEvent(kind)
            event.setButton(Qt.MouseButton.LeftButton)
            event.setButtons(Qt.MouseButton.LeftButton)
            event.setPos(local)
            event.setScenePos(scene_point)
            event.setScreenPos(scene_point.toPoint())
            return event

        resize_note = Note(id="n_resize", page=0, rect=(100, 300, 300, 340), width=200)
        resize_item = SmokeNoteItem(resize_note, page, cfg.ui)
        resize_item.set_page_pos(100.0, 300.0)
        origin = resize_item.pos()
        start_local = QPointF(resize_item.note_width - 2.0, 10.0)
        resize_item.mousePressEvent(
            scene_event(
                QEvent.Type.GraphicsSceneMousePress,
                start_local,
                origin + start_local,
            )
        )
        moved_local = QPointF(start_local.x() + 60.0, start_local.y())
        resize_item.mouseMoveEvent(
            scene_event(
                QEvent.Type.GraphicsSceneMouseMove,
                moved_local,
                origin + moved_local,
            )
        )
        resize_item.mouseReleaseEvent(
            scene_event(
                QEvent.Type.GraphicsSceneMouseRelease,
                moved_local,
                origin + moved_local,
            )
        )
        check(
            "拖右边缘改宽度",
            abs(resize_item.note_width - 260.0) < 1.0,
            f"{resize_item.note_width:.0f}pt",
        )

        captured = []
        view.selection_finished.connect(captured.append)
        page_rect = page.sceneBoundingRect()
        view._start_selection(page, page_rect.topLeft() + QPointF(60.0, 60.0))
        view._update_selection(page_rect.topLeft() + QPointF(360.0, 120.0))
        view._finish_selection()
        view.clear_selection()
        if captured:
            sel = captured[-1]
            check(
                "框选坐标换算正确",
                sel.page_index == 0
                and abs(sel.rect_local.x() - 60.0) < 0.5
                and abs(sel.rect_local.width() - 300.0) < 0.5
                and abs(sel.rect_pdf[1] - (page.page_height - 120.0)) < 0.5,
                f"local={sel.rect_local}",
            )
        else:
            check("框选坐标换算正确", False, "没有收到 selection_finished")

        print("14) 框选到便签（OCR + Mock 翻译）")
        from app.config import AppConfig as SmokeConfig
        from app.ocr_engine import STATUS_ERROR as OCR_ERROR
        from app.ocr_engine import STATUS_LOADING as OCR_LOADING
        from app.ocr_engine import OcrEngine as SmokeOcr
        from app.reader.selection import Selection
        from app.reader.window import ReaderWindow as SmokeReader

        cfg2 = SmokeConfig()
        cfg2.llm.provider = "mock"
        cfg2.ocr.gpu = "off"
        ocr = SmokeOcr(use_gpu=False)
        ocr.start()
        ready = pump(app, 40.0, lambda: ocr.status != OCR_LOADING)
        check("OCR 引擎就绪", ready and ocr.status != OCR_ERROR, ocr.status)

        smoke_window = SmokeReader(pdf, cfg2, ocr=ocr)
        smoke_window.resize(1000, 800)
        smoke_window.show()
        pump(app, 1.0)

        first_page = smoke_window._view.page_item(0)
        local_rect = QRectF(60.0, 50.0, 480.0, 50.0)
        smoke_window._on_selection(
            Selection(
                page_index=0,
                rect_local=local_rect,
                rect_pdf=first_page.to_pdf_rect(local_rect),
            )
        )
        finished = pump(
            app,
            40.0,
            lambda: bool(smoke_window._notes)
            and smoke_window._notes[-1]._state == "ok"
            and not smoke_window._jobs,
        )
        translated = smoke_window._notes[-1]._note.translated_text if smoke_window._notes else ""
        check("框选后生成中文便签", finished and bool(translated.strip()), translated[:24].replace("\n", " "))

        stored = NoteStore(pdf).load()
        check("译文已写入 notes.json", any(n.translated_text.strip() for n in stored), f"{len(stored)} 条")

        before_notes = len(smoke_window._notes)
        blank_local = QRectF(200.0, 620.0, 200.0, 60.0)
        smoke_window._on_selection(
            Selection(
                page_index=0,
                rect_local=blank_local,
                rect_pdf=first_page.to_pdf_rect(blank_local),
            )
        )
        dropped = pump(
            app,
            20.0,
            lambda: not smoke_window._jobs and len(smoke_window._notes) == before_notes,
        )
        check(
            "未识别到文字时不生成便签",
            dropped and len(smoke_window._notes) == before_notes,
            f"便签数保持 {before_notes}",
        )

        print("15) 失败便签与重试")
        bad_cfg = SmokeConfig()
        bad_cfg.llm.provider = "custom"
        bad_cfg.llm.base_url = ""
        bad_cfg.llm.model = "m"
        bad_cfg.llm.api_key = "x"
        smoke_window.apply_config(bad_cfg)

        retry_rect = QRectF(60.0, 50.0, 480.0, 50.0)
        smoke_window._on_selection(
            Selection(
                page_index=0,
                rect_local=retry_rect,
                rect_pdf=first_page.to_pdf_rect(retry_rect),
            )
        )
        failed = pump(
            app,
            30.0,
            lambda: bool(smoke_window._notes)
            and smoke_window._notes[-1]._state == "error"
            and not smoke_window._jobs,
        )
        error_item = smoke_window._notes[-1] if smoke_window._notes else None
        check(
            "翻译失败生成红色便签",
            failed and error_item is not None and error_item._state == "error",
            "带错误信息",
        )
        if error_item is not None:
            check("错误便签带重试按钮", not error_item._retry_rect.isNull())
            stored_error = [
                n for n in NoteStore(pdf).load() if n.id == error_item.note.id
            ]
            check(
                "错误便签保留原文",
                bool(stored_error) and bool(stored_error[0].source_text.strip()),
                f"{len(stored_error[0].source_text)} 字符" if stored_error else "未落盘",
            )

            smoke_window.apply_config(cfg2)  # 切回 mock
            error_item.retry_requested.emit(error_item)
            retried = pump(
                app,
                30.0,
                lambda: error_item._state == "ok" and not smoke_window._jobs,
            )
            check(
                "重试后生成译文",
                retried and bool(error_item.note.translated_text.strip()),
                error_item.note.translated_text[:20].replace("\n", " "),
            )

        print("16) 编辑与摘要对话框")
        from app.reader.editor import TextEditDialog

        dialog = TextEditDialog("编辑便签", "提示", "初始文本")
        check("对话框尺寸更大", dialog.width() >= 560 and dialog.height() >= 420, f"{dialog.width()}×{dialog.height()}")
        check("编辑器字号更大", "13pt" in dialog._edit.styleSheet())
        check("对话框带入原文", dialog.text() == "初始文本")
        dialog.deleteLater()

        target_item = smoke_window._notes[-1]
        smoke_window._copy_note(target_item)
        clipboard_text = QApplication.clipboard().text()
        check(
            "复制译文到剪贴板",
            clipboard_text == target_item.note.translated_text,
            f"{len(clipboard_text)} 字符",
        )

        from app.ocr_engine import flatten_text

        check("去换行：普通断行", flatten_text("a\nb  c") == "a b c", repr(flatten_text("a\nb  c")))
        check("去换行：连字符拼接", flatten_text("informa-\ntion") == "information")

        original_source = target_item.note.source_text
        target_item.note.source_text = "The quick brown\nfox jumps over\nthe lazy dog."
        smoke_window._copy_source(target_item)
        copied_source = QApplication.clipboard().text()
        target_item.note.source_text = original_source
        check(
            "复制原文已去掉换行",
            "\n" not in copied_source and copied_source.startswith("The quick brown fox"),
            copied_source[:40],
        )

        count_before = len(NoteStore(pdf).load())
        smoke_window._delete_note(target_item)
        app.processEvents()
        count_after = len(NoteStore(pdf).load())
        check("删除便签同时删数据", count_after == count_before - 1, f"{count_before} -> {count_after}")

        smoke_window.close()
        app.processEvents()

        reopened = SmokeReader(pdf, cfg2, ocr=ocr)
        reopened.resize(900, 700)
        reopened.show()
        pump(app, 1.0)
        check("重开论文后便签还在", len(reopened._notes) == count_after, f"{len(reopened._notes)} 条")
        reopened.close()
        app.processEvents()
        ocr.shutdown()

        print("17) 荧光笔")
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent

        from app.highlights import HighlightStore, Stroke

        hl_cfg = SmokeConfig()
        hl_cfg.llm.provider = "mock"
        hl_cfg.ocr.gpu = "off"
        hl_window = SmokeReader(pdf, hl_cfg)
        hl_window.resize(900, 700)
        hl_window.show()
        pump(app, 1.0)

        hl_view = hl_window._view
        hl_view.set_mode("highlight")
        check(
            "模式切到荧光笔",
            hl_view.mode == "highlight" and hl_window._act_highlight.isChecked(),
        )

        page0 = hl_view.page_item(0)
        layer = page0.highlights
        start = page0.pos() + QPointF(80.0, 200.0)
        hl_view._begin_stroke(page0, start)
        for step in range(1, 6):
            hl_view._extend_stroke(start + QPointF(step * 24.0, step * 5.0))
        hl_view._finish_stroke()
        check(
            "左键画出一笔",
            layer.count == 1 and len(layer.strokes()[0].points) >= 5,
            f"{layer.count} 笔 / {len(layer.strokes()[0].points)} 个点",
        )

        shot = QImage(300, 400, QImage.Format.Format_ARGB32)
        shot.fill(0)
        painter = QPainter(shot)
        hl_window._view.scene().render(
            painter, QRectF(shot.rect()), page0.sceneBoundingRect()
        )
        painter.end()
        amber = sum(
            1
            for x in range(0, 300, 3)
            for y in range(0, 400, 3)
            if shot.pixelColor(x, y).red() - shot.pixelColor(x, y).blue() > 30
            and shot.pixelColor(x, y).green() - shot.pixelColor(x, y).blue() > 20
        )
        check("荧光笔颜色真的画在页面上", amber > 5, f"{amber} 个采样点偏暖")
        stored_hl = HighlightStore(pdf).load()
        check(
            "笔画写入 highlights.json",
            len(stored_hl) == 1 and stored_hl[0].page == 0,
            f"{len(stored_hl)} 笔",
        )

        press_pos = hl_view.mapFromScene(page0.pos() + QPointF(120.0, 330.0))
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(press_pos),
            QPointF(press_pos),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        hl_view.mousePressEvent(press)
        check(
            "荧光笔模式下左键进入画线",
            hl_view._stroke_page is page0 and not hl_view._selecting,
        )
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(press_pos),
            QPointF(press_pos),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        hl_view.mouseReleaseEvent(release)
        check(
            "松手结束笔画并落盘",
            layer.count == 2 and len(HighlightStore(pdf).load()) == 2,
            f"{layer.count} 笔",
        )

        hl_view._begin_erase(page0, page0.pos() + QPointF(90.0, 205.0))
        hl_view._end_erase()
        check(
            "右键整笔擦除",
            layer.count == 1 and len(HighlightStore(pdf).load()) == 1,
            f"{layer.count} 笔",
        )

        page1 = hl_view.page_item(1)
        flat_start = page1.pos() + QPointF(80.0, 300.0)
        hl_view._begin_stroke(page1, flat_start)
        for step in range(1, 8):
            hl_view._extend_stroke(
                flat_start + QPointF(step * 26.0, 3.0 if step % 2 else -3.0)
            )
        hl_view._finish_stroke()
        flat_stroke = page1.highlights.strokes()[-1]
        check(
            "近水平笔画自动拉直",
            len(flat_stroke.points) == 2
            and abs(flat_stroke.points[0][1] - flat_stroke.points[1][1]) < 0.01,
            f"{len(flat_stroke.points)} 个点",
        )

        hl_window.close()
        app.processEvents()
        reopened_hl = SmokeReader(pdf, hl_cfg)
        reopened_hl.show()
        pump(app, 1.0)
        layer2 = reopened_hl._view.page_item(0).highlights_or_none
        check(
            "重开论文后荧光笔还在",
            layer2 is not None and layer2.count == 1,
            f"{0 if layer2 is None else layer2.count} 笔",
        )
        reopened_hl.close()
        app.processEvents()

        print("18) 本地部署与代理")
        from app.config import is_loopback_url, provider_needs_key
        from app.reader.highlight_item import _straighten_if_horizontal
        from app.translator import build_provider

        diagonal = Stroke(
            id="s_diag",
            page=0,
            width=12,
            color="#F2C94C",
            points=[(0.0, 100.0), (40.0, 120.0), (80.0, 145.0), (120.0, 170.0)],
        )
        _straighten_if_horizontal(diagonal)
        check("明显斜线保持原样", len(diagonal.points) == 4, f"{len(diagonal.points)} 个点")

        check(
            "本机地址识别",
            is_loopback_url("http://127.0.0.1:1234/v1")
            and is_loopback_url("http://localhost:11434/v1"),
        )
        check(
            "本地服务不要求 Key",
            not provider_needs_key("ollama") and not provider_needs_key("lmstudio"),
        )

        local_cfg = SmokeConfig()
        local_cfg.llm.provider = "ollama"
        local_cfg.llm.api_key = ""
        local_cfg.llm.model = "qwen2.5:7b"
        local_cfg.llm.base_url = ""
        provider = build_provider(local_cfg)
        check("Ollama 空 Key 能构建", provider is not None)
        provider.close()

        local_cfg.proxy = "http://127.0.0.1:7897"
        local_cfg.llm.provider = "lmstudio"
        local_cfg.llm.base_url = "http://127.0.0.1:1234/v1"
        local_cfg.llm.model = "qwen2.5-7b-instruct"
        provider = build_provider(local_cfg)
        check(
            "本地服务自动跳过代理",
            getattr(provider, "_proxy", "?") == "",
            getattr(provider, "_proxy", "?"),
        )
        provider.close()

        remote_cfg = SmokeConfig()
        remote_cfg.llm.provider = "deepseek"
        remote_cfg.llm.api_key = "x"
        remote_cfg.llm.model = "deepseek-chat"
        remote_cfg.proxy = "http://127.0.0.1:7897"
        provider = build_provider(remote_cfg)
        check(
            "远程服务仍然使用代理",
            getattr(provider, "_proxy", "") == "http://127.0.0.1:7897",
            getattr(provider, "_proxy", ""),
        )
        provider.close()

        print("19) 存储、提示词、代理、导出")
        import app.notes as notes_module
        from app.config import build_system_prompt as smoke_prompt
        from app.notes import export_notes_markdown, fallback_dir, primary_dir
        from app.paths import atomic_write_text
        from app.translator import with_abstract as smoke_with_abstract

        ro_pdf = temp / "readonly.pdf"
        ro_pdf.write_bytes(pdf.read_bytes())
        real_writable = notes_module._is_writable
        notes_module._is_writable = lambda _directory: False  # 模拟论文目录只读
        try:
            ro_store = NoteStore(ro_pdf)
            ro_store.add(Note(id="n_ro", page=0, rect=(10, 10, 110, 50), width=100, translated_text="x"))
            ro_high = HighlightStore(ro_pdf)
            ro_high.save([Stroke(id="s_ro", page=0, width=10, color="#F2C94C", points=[(1.0, 2.0)])])
        finally:
            notes_module._is_writable = real_writable
        check(
            "只读目录便签回退写到数据目录",
            (fallback_dir(ro_pdf) / "notes.json").is_file() and not primary_dir(ro_pdf).exists(),
            str(fallback_dir(ro_pdf)),
        )
        check("只读目录荧光笔回退写盘", (fallback_dir(ro_pdf) / "highlights.json").is_file())
        check("回退目录能读回便签", len(NoteStore(ro_pdf).load()) == 1)

        atomic_target = temp / "atomic" / "data.json"
        atomic_write_text(atomic_target, '{"a": 1}')
        atomic_write_text(atomic_target, '{"a": 2}')
        leftovers = [p.name for p in atomic_target.parent.iterdir() if p.name != "data.json"]
        check(
            "原子写盘覆写且不留临时文件",
            atomic_target.read_text(encoding="utf-8") == '{"a": 2}' and not leftovers,
            str(leftovers),
        )

        proxy_before = os.environ.get("HTTPS_PROXY")
        proxy_cfg = SmokeConfig()
        proxy_cfg.llm.provider = "deepseek"
        proxy_cfg.llm.api_key = "x"
        proxy_cfg.llm.model = "deepseek-chat"
        proxy_cfg.proxy = "http://127.0.0.1:7897"
        proxy_provider = build_provider(proxy_cfg)
        check(
            "构建翻译客户端不污染 HTTPS_PROXY 环境变量",
            os.environ.get("HTTPS_PROXY") == proxy_before,
            str(os.environ.get("HTTPS_PROXY")),
        )
        proxy_provider.close()

        custom = "自定义提示词，摘要：{abstract}，结束"
        check("{abstract} 占位符被替换", smoke_prompt("ABS", template=custom) == "自定义提示词，摘要：ABS，结束")
        check(
            "自定义提示词无占位符时追加摘要",
            smoke_prompt("ABS", template="只翻译").endswith("【论文摘要】\nABS"),
        )
        custom_cfg = SmokeConfig()
        custom_cfg.llm.system_prompt = "我的提示词 {abstract}"
        check(
            "自定义 system_prompt 不再被摘要注入覆盖",
            smoke_with_abstract(custom_cfg, "CLIP").llm.system_prompt == "我的提示词 CLIP",
        )

        md = export_notes_markdown(
            pdf,
            PaperMeta(pdf=str(pdf), abstract="摘要文本"),
            [
                Note(id="b", page=2, rect=(0, 0, 10, 10), width=10, source_text="hel-\nlo world", translated_text="你好"),
                Note(id="a", page=0, rect=(0, 0, 10, 10), width=10, source_text="first", translated_text="第一"),
            ],
        )
        check(
            "导出 Markdown 结构",
            md.startswith("# paper")
            and "## 摘要" in md
            and md.index("## 第 1 页") < md.index("## 第 3 页")
            and "> 原文：hello world" in md,
        )

        print("20) 清晰度与异步选区渲染")
        from reportlab.lib.pagesizes import LETTER
        from reportlab.pdfgen import canvas as rl_canvas

        color_pdf = temp / "color.pdf"
        pdf_canvas = rl_canvas.Canvas(str(color_pdf), pagesize=LETTER)
        pdf_canvas.setFillColorRGB(1, 0, 0)
        pdf_canvas.rect(100, 500, 200, 100, stroke=0, fill=1)
        pdf_canvas.showPage()
        pdf_canvas.save()
        red_region = render_region(color_pdf, 0, (150.0, 520.0, 250.0, 580.0), dpi=100.0, pad=0.0)
        mean_rgb = red_region.reshape(-1, 3).mean(axis=0)
        check(
            "选区渲染为 RGB 通道顺序（红色不再变蓝）",
            mean_rgb[0] > 200 and mean_rgb[2] < 60,
            f"RGB={tuple(int(v) for v in mean_rgb)}",
        )

        color_sizes = read_page_sizes(color_pdf)
        color_view = ReaderView()
        color_view.resize(900, 700)
        color_view.show()
        color_view.open_document(color_pdf, color_sizes, gap=16, prefetch=0)
        color_view.set_zoom(1.0)
        got_bitmap = pump(app, 8.0, lambda: color_view._items[0].has_bitmap)
        check("整页渲染完成", got_bitmap)
        if got_bitmap:
            color_item = color_view._items[0]
            sample = color_item._pixmap.toImage().pixelColor(
                int(200 * color_item.render_scale), int((792 - 550) * color_item.render_scale)
            )
            check(
                "整页渲染颜色正确（红色区域）",
                sample.red() > 200 and sample.blue() < 60,
                f"rgb=({sample.red()},{sample.green()},{sample.blue()})",
            )
            matched = color_item._pixmap.width() / color_item.page_width
            aligned_img = QImage(900, 1100, QImage.Format.Format_ARGB32)
            aligned_img.fill(0)
            aligned_painter = QPainter(aligned_img)
            aligned_painter.translate(10.3, 20.7)
            aligned_painter.scale(matched, matched)
            check(
                "位图与物理像素一致时走整数像素 1:1 贴图",
                color_item._paint_pixel_aligned(aligned_painter, color_item.boundingRect()),
            )
            aligned_painter.end()
            off_painter = QPainter(aligned_img)
            off_painter.scale(matched * 1.5, matched * 1.5)
            check(
                "尺寸不匹配时回落到平滑缩放",
                not color_item._paint_pixel_aligned(off_painter, color_item.boundingRect()),
            )
            off_painter.end()
        target_scale = color_view._render_scale_target()
        check(
            "渲染倍率精确对齐屏幕像素（100% 缩放即 1.0）",
            abs(target_scale - color_view.devicePixelRatioF()) < 0.01,
            f"target={target_scale:.3f}",
        )

        region_hits: list = []
        color_view.region_rendered.connect(lambda rid, img: region_hits.append((rid, img)))
        rid = color_view.request_region(0, (150.0, 520.0, 250.0, 580.0), dpi=100.0)
        got_region = pump(app, 8.0, lambda: bool(region_hits))
        check(
            "异步选区渲染回传图像",
            got_region and region_hits[0][0] == rid and region_hits[0][1].shape[2] == 3,
            str(region_hits[0][1].shape) if region_hits else "无结果",
        )
        color_view.close()
        app.processEvents()

        print("21) 多段连选 / 摘要 OCR / 撤销")
        from app.highlights import HighlightStore as SmokeHighlightStore
        from app.reader.editor import TextEditDialog as SmokeDialog

        multi_cfg = SmokeConfig()
        multi_cfg.llm.provider = "mock"
        multi_cfg.ocr.gpu = "off"
        multi_ocr = SmokeOcr(use_gpu=False)
        multi_ocr.start()
        pump(app, 40.0, lambda: multi_ocr.status != OCR_LOADING)
        mwin = SmokeReader(pdf, multi_cfg, ocr=multi_ocr)
        mwin.resize(1000, 800)
        mwin.show()
        pump(app, 1.0)
        mview = mwin._view

        def drag_select(page_index, x, y, w, h):
            page = mview.page_item(page_index)
            top_left = page.pos() + QPointF(x, y)
            mview._start_selection(page, top_left)
            mview._update_selection(top_left + QPointF(w, h))
            mview._finish_selection()

        mview.set_multi_mode(True)
        drag_select(0, 60, 50, 480, 50)
        drag_select(0, 60, 120, 480, 40)
        check(
            "连选暂存两段并显示浮条",
            mview.staged_count == 2 and mwin._bar.isVisible(),
            f"{mview.staged_count} 段",
        )
        mview.pop_staged()
        check("撤销上框只剔掉最后一段", mview.staged_count == 1)
        drag_select(1, 60, 50, 480, 50)
        check("跨页连选可以继续加框", mview.staged_count == 2)

        notes_before = len(mwin._notes)
        mwin._commit_staged("translate")
        merged_done = pump(
            app,
            60.0,
            lambda: len(mwin._notes) == notes_before + 1
            and mwin._notes[-1]._state == "ok"
            and not mwin._jobs,
        )
        merged_item = mwin._notes[-1] if mwin._notes else None
        check("连选合并只生成 1 条便签", merged_done, f"{len(mwin._notes)} 条")
        parts = merged_item.note.source_text.split("\n\n") if merged_item else []
        check(
            "便签原文是两段 OCR 按编号拼接",
            len(parts) == 2 and all(part.strip() for part in parts),
            repr(merged_item.note.source_text[:50]) if merged_item else "",
        )
        check(
            "提交后退出连选并清掉选区框",
            not mview.is_multi_mode
            and mview.staged_count == 0
            and not mview._job_overlays
            and not mwin._bar.isVisible()
            and not mwin._act_multi.isChecked(),
        )

        drag_select(0, 60, 50, 480, 50)
        drag_select(0, 60, 120, 480, 40)
        job_ids = sorted(mview._job_overlays)
        check("两个并发任务各自持有选区框", len(job_ids) == 2, str(job_ids))
        if len(job_ids) == 2:
            mview.clear_job_selection(job_ids[0])
            check(
                "清除一个任务的选区框不影响另一个",
                job_ids[1] in mview._job_overlays and job_ids[0] not in mview._job_overlays,
            )
        pump(app, 60.0, lambda: not mwin._jobs)
        check("并发任务结束后选区框全部清理", not mview._job_overlays)

        captured_prefill: list[str] = []

        def fake_dialog(cls, parent, title, hint, text, extra_action=""):
            captured_prefill.append(text)
            return text, False, False

        original_dialog = SmokeDialog.__dict__["get_text_or_action"]
        SmokeDialog.get_text_or_action = classmethod(fake_dialog)
        try:
            mwin._begin_abstract_capture("已有草稿")
            check(
                "摘要框选进入连选并显示浮条",
                mview.is_multi_mode and mwin._abstract_capture and mwin._bar.isVisible(),
            )
            drag_select(0, 60, 50, 480, 50)
            drag_select(1, 60, 50, 480, 50)
            mwin._commit_staged("abstract")
            got_prefill = pump(app, 60.0, lambda: bool(captured_prefill))
            check(
                "摘要识别后弹出摘要框并带入合并文本",
                got_prefill
                and captured_prefill[0].startswith("已有草稿")
                and len(captured_prefill[0]) > len("已有草稿") + 8,
                repr(captured_prefill[0][:60]) if captured_prefill else "没有弹窗",
            )
            check(
                "摘要框选结束后浮条消失",
                not mwin._abstract_capture and not mwin._bar.isVisible(),
            )
        finally:
            SmokeDialog.get_text_or_action = original_dialog

        deleted_id = mwin._notes[-1].note.id
        total_notes = len(NoteStore(pdf).load())
        mwin._delete_note(mwin._notes[-1])
        check("删除便签后少一条", len(NoteStore(pdf).load()) == total_notes - 1)
        mwin._on_undo()
        check(
            "Ctrl+Z 恢复被删便签并重新落盘",
            any(n.id == deleted_id for n in NoteStore(pdf).load())
            and any(item.note.id == deleted_id for item in mwin._notes),
        )

        mview.set_mode("highlight")
        hpage = mview.page_item(0)
        hlayer = hpage.highlights
        base_count = hlayer.count
        base_total = len(SmokeHighlightStore(pdf).load())
        hstart = hpage.pos() + QPointF(80.0, 300.0)
        mview._begin_stroke(hpage, hstart)
        for step in range(1, 6):
            mview._extend_stroke(hstart + QPointF(step * 24.0, step * 5.0))
        mview._finish_stroke()
        check("新画一笔", hlayer.count == base_count + 1)
        mwin._on_undo()
        check(
            "Ctrl+Z 撤销刚画的一笔并落盘",
            hlayer.count == base_count and len(SmokeHighlightStore(pdf).load()) == base_total,
        )
        mview._begin_stroke(hpage, hstart)
        for step in range(1, 6):
            mview._extend_stroke(hstart + QPointF(step * 24.0, step * 5.0))
        mview._finish_stroke()
        mview._begin_erase(hpage, hstart + QPointF(48.0, 10.0))
        mview._end_erase()
        check("右键擦除后少一笔", hlayer.count == base_count)
        mwin._on_undo()
        check(
            "Ctrl+Z 恢复被擦掉的荧光笔",
            hlayer.count == base_count + 1
            and len(SmokeHighlightStore(pdf).load()) == base_total + 1,
        )

        mwin.close()
        app.processEvents()
        multi_ocr.shutdown()

        home2 = HomeWindow(cfg)
        home2.show()
        home2.refresh_async()
        listed = pump(app, 8.0, lambda: home2._list.count() >= 1)
        check("主界面异步刷新列出论文", listed, f"{home2._list.count()} 项")
        home2.set_quitting()
        home2.close()
        app.processEvents()

        print("22) 译文字号与主界面右键删除")
        from app.config import parse_config as smoke_parse_config
        from app.notes import delete_sidecar as smoke_delete_sidecar

        check("默认译文字号已调小到 8pt", abs(SmokeConfig().ui.note_font_size - 8.0) < 1e-6)
        migrated = smoke_parse_config(
            {"ui": {"note_font_size": 9.0, "note_line_height": 1.8, "note_rule_gap": 3.0}}
        )
        check("旧配置默认 9pt 自动迁移到 8pt", abs(migrated.ui.note_font_size - 8.0) < 1e-6)

        rm_dir = temp / "rm_lib"
        rm_dir.mkdir(exist_ok=True)
        rm_pdf = rm_dir / "removable.pdf"
        rm_pdf.write_bytes(pdf.read_bytes())
        NoteStore(rm_pdf).add(
            Note(id="n_rm", page=0, rect=(10, 10, 110, 50), width=100, translated_text="待删")
        )
        save_meta(PaperMeta(pdf=str(rm_pdf), abstract="abs"))
        rm_sidecar = primary_dir(rm_pdf)
        check("删除前便签目录存在", rm_sidecar.is_dir() and (rm_sidecar / "notes.json").is_file())

        rm_cfg_path = _SMOKE_APPDATA / "PaperTranslator" / "config.json"
        rm_cfg_path.write_text(
            json.dumps(
                {
                    "llm": {"provider": "mock"},
                    "ocr": {"gpu": "off"},
                    "library": {"dirs": [str(rm_dir)], "recent": [str(rm_pdf)]},
                }
            ),
            encoding="utf-8",
        )
        rm_ctrl = AppController(app)
        rm_ctrl.start()
        rm_ctrl._home.hide()
        rm_ctrl.open_paper(str(rm_pdf))
        pump(app, 2.0, lambda: len(rm_ctrl._readers) == 1)
        rm_ctrl.remove_paper(str(rm_pdf))
        pump(app, 1.0)
        check("移除论文自动关闭已打开的阅读器", len(rm_ctrl._readers) == 0)
        check(
            "便签目录已删除且原 PDF 保留",
            not rm_sidecar.exists() and rm_pdf.is_file(),
            f"sidecar={rm_sidecar.exists()} pdf={rm_pdf.is_file()}",
        )
        check("主界面列表已移除该论文", rm_ctrl._home._list.count() == 0)

        # 验证主目录有用户自定义文件时不会误删用户文件
        keep_pdf = rm_dir / "keep_extra.pdf"
        keep_pdf.write_bytes(pdf.read_bytes())
        NoteStore(keep_pdf).add(
            Note(id="n_k", page=0, rect=(10, 10, 110, 50), width=100, translated_text="x")
        )
        extra_file = primary_dir(keep_pdf) / "user_data.txt"
        extra_file.write_text("keep", encoding="utf-8")
        smoke_delete_sidecar(keep_pdf)
        check(
            "同名文件夹有用户其它文件时只删便签文件",
            not (primary_dir(keep_pdf) / "notes.json").exists() and extra_file.is_file(),
        )

        rm_ctrl.open_paper(str(rm_pdf))
        pump(app, 2.0, lambda: len(rm_ctrl._readers) == 1)
        check("再次打开已移除的论文会自动取消隐藏", str(rm_pdf) not in rm_ctrl._cfg.library.hidden)
        rm_ctrl.quit()
        app.processEvents()

        print("23) 便签排版（无网格量化+两端对齐）与跨页层级/置顶置底")
        from PySide6.QtGui import QFont as SmokeFont

        z_cfg = SmokeConfig()
        z_cfg.llm.provider = "mock"
        z_cfg.ocr.gpu = "off"
        z_win = SmokeReader(pdf, z_cfg)
        z_win.resize(1000, 800)
        z_win.show()
        pump(app, 0.5)

        p0 = z_win._view.page_item(0)
        p1 = z_win._view.page_item(1)
        n1 = Note(
            id="n_z1",
            page=0,
            rect=(60.0, 100.0, 300.0, 160.0),
            width=240.0,
            translated_text="副本上应用了 LoRA。一个独立的存在度解码器 (presence decoder)。\n第二段。",
            z_order=1,
        )
        n2 = Note(
            id="n_z2",
            page=0,
            rect=(80.0, 120.0, 320.0, 180.0),
            width=240.0,
            translated_text="另一条重叠的便签",
            z_order=2,
        )
        item1 = z_win._add_note_item(n1, saved=False)
        z_win._persist(n1)
        item2 = z_win._add_note_item(n2, saved=False)
        z_win._persist(n2)

        check(
            "译文启用无网格微调并按 4x 排版",
            item1._make_font().hintingPreference() == SmokeFont.HintingPreference.PreferNoHinting
            and item1._make_font().pixelSize() >= 24,
        )
        check(
            "译文分段并使用中英均匀两端对齐",
            item1._note_layout is not None and item1._note_layout.line_count >= 2,
        )

        # 验证中英混排两端对齐不会把空格拉成大空白 + 公式渲染
        from app.reader.math_render import split_math_segments

        check(
            "公式切分识别行内与块级公式且不误伤价格",
            split_math_segments("价格 $100 和 $200，公式 $\\sigma(p) = 1$ 与 $$\\frac{a}{b}$$")
            == [
                ("text", "价格 $100 和 $200，公式 "),
                ("inline", "\\sigma(p) = 1"),
                ("text", " 与 "),
                ("display", "\\frac{a}{b}"),
            ],
        )
        cjk_en_note = Note(
            id="n_just",
            page=0,
            rect=(60.0, 200.0, 270.0, 260.0),
            width=210.0,
            translated_text="其他柱状图表示实例图 (instance map)、以及使用 $\\sigma(p) = 1$ 和 $\\frac{x_i^2}{\\sqrt{d}}$ 的特征图。",
        )
        just_item = z_win._add_note_item(cjk_en_note, saved=False)
        check(
            "便签解析并渲染 LaTeX 行内公式",
            just_item is not None
            and just_item._note_layout is not None
            and just_item._note_layout.has_math,
        )
        if just_item is not None and just_item._note_layout is not None:
            first_line = just_item._note_layout.lines[0]
            # 找出 instance 和 map 之间的实际间距，确认不会被拉成大段空白
            gap_instance_map = 0.0
            for idx in range(len(first_line.items) - 2):
                a = first_line.items[idx]
                b = first_line.items[idx + 1]
                c = first_line.items[idx + 2]
                if a.atom.text == "instance" and b.atom.kind == "space" and c.atom.text == "map":
                    gap_instance_map = (c.x - (a.x + a.atom.width)) / 4.0
            check(
                "中英混排两端对齐不再在英文词间留大空白",
                gap_instance_map < 8.0,
                f"gap={gap_instance_map:.2f}pt",
            )
            # 离屏绘制含公式的便签不抛异常
            math_img = QImage(320, 200, QImage.Format.Format_ARGB32)
            math_img.fill(0)
            mp = QPainter(math_img)
            just_item.paint(mp, None, None)
            mp.end()
            check("含公式便签绘制成功", not math_img.isNull())
        check(
            "便签作为顶层项永远高于所有 PDF 页面",
            item1.parentItem() is None and item1.zValue() > p1.zValue(),
            f"note_z={item1.zValue()} page1_z={p1.zValue()}",
        )

        # 把第 1 页便签拖到第 2 页上，检查层级仍在第 2 页之上且自动重锚定到第 2 页
        item1.setPos(p1.pos() + QPointF(60.0, 80.0))
        z_win._on_note_moved(item1)
        check(
            "第 1 页便签拖到第 2 页后仍压在页面之上并更新页码",
            item1.zValue() > p1.zValue() and item1.note.page == 1,
            f"page={item1.note.page} z={item1.zValue()}",
        )

        # 右键置于顶层 / 置于底层并持久化
        check("初始 item2 在 item1 上方", item2.zValue() > item1.zValue())
        z_win._bring_note_to_front(item1)
        check("置于顶层后 item1 在 item2 上方", item1.zValue() > item2.zValue())
        z_win._send_note_to_back(item1)
        check("置于底层后 item1 回到 item2 下方（仍高于 PDF）", p1.zValue() < item1.zValue() < item2.zValue())
        reloaded_z = {n.id: n.z_order for n in NoteStore(pdf).load()}
        check(
            "层级顺序写入 notes.json",
            reloaded_z.get("n_z1", 0) < reloaded_z.get("n_z2", 0),
            str(reloaded_z),
        )
        z_win.close()
        app.processEvents()

        print("24) Markdown 渲染与流式输出")
        from app.reader.note_layout import parse_markdown_runs
        from app.translator import TranslationService as SmokeService

        runs = parse_markdown_runs("含 **粗体**、*斜体*、`code` 与 ~~删除线~~")
        check(
            "行内 Markdown 解析粗体/斜体/代码/删除线",
            any(t == "粗体" and b for t, b, _i, _c, _s in runs)
            and any(t == "斜体" and it for t, _b, it, _c, _s in runs)
            and any(t == "code" and c for t, _b, _i, c, _s in runs)
            and any(t == "删除线" and st for t, _b, _i, _c, st in runs),
            str(runs),
        )
        md_win = SmokeReader(pdf, z_cfg)
        md_win.resize(1000, 800)
        md_win.show()
        pump(app, 0.5)
        md_note = Note(
            id="n_md",
            page=0,
            rect=(60.0, 260.0, 300.0, 340.0),
            width=240.0,
            translated_text="## 核心结论\n- 支持 **加粗** 与 `LoRA` 渲染\n> 公式里 $a * b$ 不受斜体干扰",
        )
        md_item = md_win._add_note_item(md_note, saved=False)
        check(
            "便签同时渲染 Markdown 与公式",
            md_item is not None
            and md_item._note_layout is not None
            and md_item._note_layout.has_markdown
            and md_item._note_layout.has_math,
        )
        md_img = QImage(320, 200, QImage.Format.Format_ARGB32)
        md_img.fill(0)
        mdp = QPainter(md_img)
        if md_item is not None:
            md_item.paint(mdp, None, None)
        mdp.end()
        check("含 Markdown 便签离屏绘制成功", not md_img.isNull())
        md_win.close()
        app.processEvents()

        stream_chunks: list[str] = []
        stream_done: list[str] = []
        stream_svc = SmokeService()
        stream_svc.progress.connect(lambda _rid, txt: stream_chunks.append(txt))
        stream_svc.finished.connect(lambda _rid, txt: stream_done.append(txt))
        stream_svc.translate("Hello streaming world", z_cfg)
        finished_stream = pump(app, 5.0, lambda: bool(stream_done))
        check(
            "翻译服务流式输出增量回传",
            finished_stream and len(stream_chunks) >= 2 and len(stream_chunks[0]) < len(stream_done[0]),
            f"{len(stream_chunks)} 段增量",
        )
        stream_svc.shutdown()

        view.close()
        app.processEvents()
        print(f"\n全部通过：{len(PASSED)} 项")
        return 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)
        shutil.rmtree(_SMOKE_APPDATA, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
