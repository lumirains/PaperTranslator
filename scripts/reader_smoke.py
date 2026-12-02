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

        note_item.setPos(120, 200)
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
        resize_item.setPos(100.0, 300.0)
        origin = page.pos()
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

        view.close()
        app.processEvents()
        print(f"\n全部通过：{len(PASSED)} 项")
        return 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)
        shutil.rmtree(_SMOKE_APPDATA, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
