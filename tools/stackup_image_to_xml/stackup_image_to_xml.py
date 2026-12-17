"""Stackup table picture -> AEDT layer-stackup XML.

A small, separate utility: paste or drop a screenshot of a board-fab stackup
table, fix up the recognised rows, then export the XML that HFSS 3D Layout
imports.  It writes the same format as the main HFSS_Stackup_Builder tool and
reuses its writer, but never imports the AEDT modelling side.

Developer: Yetaikunle
Copyright © 2026 Yetaikunle. All rights reserved.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import stackup_bridge
from recognizer import (
    COPPER, KINDS, PREPREG, CORE, RawRow, VisionConfig, acknowledgement,
    layers_from_rows, recognize_image, rows_from_table_text,
    total_thickness_um,
)

try:  # shared with the main tool when running from the repo
    from tool_metadata import COPYRIGHT, DEVELOPER
except ImportError:  # frozen bundle: keep the credits without the extra file
    DEVELOPER = "Yetaikunle"
    COPYRIGHT = "Copyright © 2026 Yetaikunle. All rights reserved."

COLUMNS = ("层名", "类型", "厚度 (µm)", "材料", "Dk", "Df")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_PATH = app_dir() / "vision_config.json"


def load_vision_config() -> VisionConfig:
    if not CONFIG_PATH.is_file():
        return VisionConfig()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return VisionConfig()
    return VisionConfig(
        base_url=str(data.get("base_url") or VisionConfig.base_url),
        api_key=str(data.get("api_key") or ""),
        model=str(data.get("model") or ""),
        timeout=int(data.get("timeout") or 120),
    )


def save_vision_config(config: VisionConfig) -> None:
    CONFIG_PATH.write_text(
        json.dumps({
            "base_url": config.base_url,
            "api_key": config.api_key,
            "model": config.model,
            "timeout": config.timeout,
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


class SettingsDialog(QDialog):
    """Endpoint, key and model of the vision backend."""

    def __init__(self, config: VisionConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("视觉模型设置")
        form = QFormLayout(self)
        self.base_url = QLineEdit(config.base_url)
        self.api_key = QLineEdit(config.api_key)
        self.api_key.setEchoMode(QLineEdit.Password)
        self.model = QLineEdit(config.model)
        self.model.setPlaceholderText("例如 doubao-seed-1-6-vision-250815")
        self.timeout = QLineEdit(str(config.timeout))
        form.addRow("接口地址", self.base_url)
        form.addRow("API Key", self.api_key)
        form.addRow("模型名", self.model)
        form.addRow("超时（秒）", self.timeout)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def result_config(self) -> VisionConfig:
        try:
            timeout = int(self.timeout.text().strip() or 120)
        except ValueError:
            timeout = 120
        return VisionConfig(
            base_url=self.base_url.text().strip() or VisionConfig.base_url,
            api_key=self.api_key.text().strip(),
            model=self.model.text().strip(),
            timeout=timeout,
        )


class TableTextDialog(QDialog):
    """Paste cells copied straight out of Excel or the PDF."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("粘贴表格内容")
        self.resize(760, 460)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "从 Excel / PDF 里选中整张表复制，粘贴到下面（保留 Excel 的制表符分隔即可）。"
        ))
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("LAYER\tLAYER DETAIL\tTHK\tTypical THK\tDk\tDf\tCopper TYPE\n…")
        layout.addWidget(self.editor, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def text(self) -> str:
        return self.editor.toPlainText()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("叠层表图片 → AEDT XML")
        self.resize(1180, 720)
        self.setAcceptDrops(True)
        self.vision = load_vision_config()
        self.image_path: Path | None = None
        self._loading = False
        self._build_ui()
        QShortcut(QKeySequence.Paste, self, activated=self.paste_image)

    # ------------------------------------------------------------------ UI --
    def _build_ui(self) -> None:
        toolbar = self.addToolBar("文件")
        for text, slot in (
            ("打开图片", self.open_image),
            ("粘贴图片 (Ctrl+V)", self.paste_image),
            ("识别", self.recognize),
            ("粘贴表格文本", self.from_table_text),
            ("导入 XML", self.import_xml),
            ("导出 XML", self.export_xml),
            ("导出 JSON", self.export_json),
            ("设置", self.open_settings),
        ):
            action = QAction(text, self)
            action.triggered.connect(slot)
            toolbar.addAction(action)

        splitter = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("叠层表截图（可直接拖入或 Ctrl+V 粘贴）"))
        self.image_label = QLabel("拖一张叠层表截图到这里")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(420, 520)
        self.image_label.setStyleSheet("QLabel { border: 1px dashed #888; color: #888; }")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.image_label)
        left_layout.addWidget(scroll, 1)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(QLabel("识别结果（可直接改，改完再导出）"))
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.itemChanged.connect(self.refresh_summary)
        right_layout.addWidget(self.table, 1)

        row_buttons = QHBoxLayout()
        for text, slot in (
            ("上移", lambda: self.move_row(-1)),
            ("下移", lambda: self.move_row(1)),
            ("插入铜层", lambda: self.insert_row(COPPER)),
            ("插入介质", lambda: self.insert_row(PREPREG)),
            ("删除行", self.delete_row),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row_buttons.addWidget(button)
        right_layout.addLayout(row_buttons)

        self.summary = QLabel("还没有内容")
        right_layout.addWidget(self.summary)
        splitter.addWidget(right)
        splitter.setSizes([470, 700])
        self.setCentralWidget(splitter)

        self.statusBar().showMessage(
            f"Developer: {DEVELOPER}    {COPYRIGHT}"
        )

    # --------------------------------------------------------------- image --
    def dragEnterEvent(self, event) -> None:
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if any(Path(url.toLocalFile()).suffix.lower() in IMAGE_SUFFIXES for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() in IMAGE_SUFFIXES:
                self.load_image(path)
                event.acceptProposedAction()
                return

    def open_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择叠层表截图", "", "图片 (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if path:
            self.load_image(Path(path))

    def paste_image(self) -> None:
        clipboard = QApplication.clipboard()
        pixmap = clipboard.pixmap()
        if pixmap is None or pixmap.isNull():
            self.statusBar().showMessage("剪贴板里没有图片。", 5000)
            return
        target = app_dir() / "pasted_stackup.png"
        if pixmap.save(str(target), "PNG"):
            self.load_image(target)

    def load_image(self, path: Path) -> None:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            QMessageBox.critical(self, "打不开图片", f"{path} 不是可读的图片。")
            return
        self.image_path = path
        self.image_label.setStyleSheet("")
        self.image_label.setPixmap(
            pixmap.scaled(self.image_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        self.statusBar().showMessage(f"已载入 {path.name}", 5000)

    # -------------------------------------------------------------- inputs --
    def open_settings(self) -> None:
        dialog = SettingsDialog(self.vision, self)
        if dialog.exec() == QDialog.Accepted:
            self.vision = dialog.result_config()
            save_vision_config(self.vision)
            self.statusBar().showMessage("设置已保存。", 5000)

    def recognize(self) -> None:
        if self.image_path is None:
            QMessageBox.information(self, "还没有图片", "先拖入或粘贴一张叠层表截图。")
            return
        if not self.vision.ready:
            self.open_settings()
            if not self.vision.ready:
                return
            self.recognize()
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            rows = recognize_image(self.image_path, self.vision)
        except Exception as error:  # network, quota, bad JSON, ...
            QMessageBox.critical(self, "识别失败", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.set_rows(rows)
        self.statusBar().showMessage("识别完成，请核对每一行。", 8000)

    def from_table_text(self) -> None:
        dialog = TableTextDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            rows = rows_from_table_text(dialog.text())
        except Exception as error:
            QMessageBox.critical(self, "解析失败", str(error))
            return
        self.set_rows(rows)

    def import_xml(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入已有叠层 XML", "", "AEDT 叠层 XML (*.xml)"
        )
        if not path:
            return
        try:
            layers = stackup_bridge.layers_from_xml(
                Path(path).read_text(encoding="utf-8-sig")
            )
        except Exception as error:
            QMessageBox.critical(self, "导入失败", str(error))
            return
        rows = []
        for layer in layers:
            try:
                thickness = stackup_bridge.length_mm(str(layer.thickness)) * 1000.0
            except ValueError:
                thickness = 0.0
            rows.append(RawRow(
                name=layer.name,
                kind=layer.kind,
                thickness_um=thickness,
                material=layer.material_name,
                dk=layer.dk,
                df=layer.df,
                copper_type=layer.copper_type,
            ))
        self.set_rows(rows)
        self.statusBar().showMessage(f"已导入 {path}", 6000)

    # --------------------------------------------------------------- table --
    def set_rows(self, rows: list[RawRow]) -> None:
        self._loading = True
        self.table.setRowCount(0)
        for row in rows:
            self._append_row(row)
        self._loading = False
        self.refresh_summary()

    def _append_row(self, row: RawRow, at: int | None = None) -> None:
        position = self.table.rowCount() if at is None else at
        self.table.insertRow(position)
        self.table.setItem(position, 0, QTableWidgetItem(row.name))
        combo = QComboBox()
        combo.addItems(KINDS)
        combo.setCurrentText(row.kind if row.kind in KINDS else PREPREG)
        combo.currentIndexChanged.connect(self.refresh_summary)
        self.table.setCellWidget(position, 1, combo)
        self.table.setItem(position, 2, QTableWidgetItem(f"{row.thickness_um:g}"))
        self.table.setItem(position, 3, QTableWidgetItem(row.material))
        self.table.setItem(position, 4, QTableWidgetItem("" if row.dk is None else f"{row.dk:g}"))
        self.table.setItem(position, 5, QTableWidgetItem("" if row.df is None else f"{row.df:g}"))

    def _cell_text(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text().strip() if item else ""

    def rows_from_table(self) -> list[RawRow]:
        rows: list[RawRow] = []
        for index in range(self.table.rowCount()):
            kind_widget = self.table.cellWidget(index, 1)
            kind = kind_widget.currentText() if isinstance(kind_widget, QComboBox) else PREPREG
            try:
                thickness = float(self._cell_text(index, 2))
            except ValueError:
                raise ValueError(f"第 {index + 1} 行的厚度不是数字：{self._cell_text(index, 2)!r}")
            dk_text = self._cell_text(index, 4)
            df_text = self._cell_text(index, 5)
            rows.append(RawRow(
                name=self._cell_text(index, 0),
                kind=kind,
                thickness_um=thickness,
                material=self._cell_text(index, 3),
                dk=float(dk_text) if dk_text else None,
                df=float(df_text) if df_text else None,
            ))
        if not rows:
            raise ValueError("表格是空的。")
        return rows

    def refresh_summary(self, *_: object) -> None:
        if self._loading:
            return
        try:
            rows = self.rows_from_table()
        except ValueError as error:
            self.summary.setText(str(error))
            return
        copper = sum(1 for row in rows if row.kind == COPPER)
        note = "" if copper else "   ⚠ 没有铜层，XML 至少需要一层铜"
        if copper:
            note = ""
        self.summary.setText(acknowledgement(rows) + note)

    def move_row(self, offset: int) -> None:
        current = self.table.currentRow()
        target = current + offset
        if current < 0 or not 0 <= target < self.table.rowCount():
            return
        rows = [self._row_values(index) for index in range(self.table.rowCount())]
        rows[current], rows[target] = rows[target], rows[current]
        self.set_rows(rows)
        self.table.setCurrentCell(target, 0)

    def insert_row(self, kind: str) -> None:
        position = self.table.currentRow()
        row = RawRow(
            name="L_NEW" if kind == COPPER else "PP_NEW",
            kind=kind,
            thickness_um=30.0 if kind == COPPER else 80.0,
            material="" if kind == COPPER else "PP",
            dk=None if kind == COPPER else 2.64,
            df=None if kind == COPPER else 0.004,
        )
        self._loading = True
        self._append_row(row, None if position < 0 else position)
        self._loading = False
        self.refresh_summary()

    def delete_row(self) -> None:
        current = self.table.currentRow()
        if current >= 0:
            self.table.removeRow(current)
            self.refresh_summary()

    def _row_values(self, index: int) -> RawRow:
        kind_widget = self.table.cellWidget(index, 1)
        dk_text, df_text = self._cell_text(index, 4), self._cell_text(index, 5)
        try:
            thickness = float(self._cell_text(index, 2))
        except ValueError:
            thickness = 0.0
        return RawRow(
            name=self._cell_text(index, 0),
            kind=kind_widget.currentText() if isinstance(kind_widget, QComboBox) else PREPREG,
            thickness_um=thickness,
            material=self._cell_text(index, 3),
            dk=float(dk_text) if dk_text else None,
            df=float(df_text) if df_text else None,
        )

    # -------------------------------------------------------------- output --
    def export_xml(self) -> None:
        try:
            layers = layers_from_rows(self.rows_from_table())
            text = stackup_bridge.stackup_to_xml(layers)
        except Exception as error:
            QMessageBox.critical(self, "无法导出", str(error))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 AEDT 叠层 XML", "stackup.xml", "AEDT 叠层 XML (*.xml)"
        )
        if not path:
            return
        Path(path).write_text(text, encoding="utf-8")
        self.statusBar().showMessage(f"已导出 {path}", 8000)

    def export_json(self) -> None:
        try:
            rows = self.rows_from_table()
        except ValueError as error:
            QMessageBox.critical(self, "无法导出", str(error))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出中间 JSON", "stackup_rows.json", "JSON (*.json)"
        )
        if not path:
            return
        payload = {
            "source": "stackup_image_to_xml",
            "rows": [
                {
                    "name": row.name, "kind": row.kind, "thickness_um": row.thickness_um,
                    "material": row.material, "dk": row.dk, "df": row.df,
                }
                for row in rows
            ],
        }
        Path(path).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        self.statusBar().showMessage(f"已导出 {path}", 8000)


def install_crash_log() -> None:
    """Write any startup/runtime traceback to crash.log next to the program."""

    def hook(exc_type, exc_value, exc_tb) -> None:
        import traceback

        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            (app_dir() / "crash.log").write_text(text, encoding="utf-8")
        except OSError:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = hook


def selftest() -> int:
    """Let a frozen build prove it can reach the XML writer (``--selftest``)."""
    sample = (
        "LAYER\tLAYER DETAIL\tTHK\tTypical THK\tDk\tDf\tCopper TYPE\n"
        "L1\t1/3oz+plating\tmin20μm\t39\t\t\tHVLP\n"
        "\tPP 1078 RC71\t80+/-18μm\t80\t2.64\t0.004\t\n"
        "L2\t1/3oz+plating\tmin20μm\t30\t\t\tRTF\n"
    )
    rows = rows_from_table_text(sample)
    text = stackup_bridge.stackup_to_xml(layers_from_rows(rows))
    if "<Stackup schemaVersion" not in text or len(rows) != 3:
        return 1
    print(f"ok: writer at {stackup_bridge.source_dir()}")
    return 0


def main() -> int:
    install_crash_log()
    if "--selftest" in sys.argv:
        return selftest()
    application = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
