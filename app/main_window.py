import json
import math
import os
import sys
import tempfile
from pathlib import Path
from io import BytesIO
from PIL import Image
import traceback

import time

from PySide6.QtCore import (
    Qt,
    QSize,
    QRectF,
    QProcess,
    QThread,
    QTimer,
)

from PySide6.QtGui import (
    QAction,
    QPixmap,
    QPainter,
    QPen,
    QColor,
    QImage,
    QIcon,
    QKeySequence,
    QKeyEvent,
    QRegion,
    QPainterPath,
)

from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QPushButton,
    QToolButton,
    QButtonGroup,
    QSpinBox,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QSplitter,
    QWidget,
    QGroupBox,
    QListWidget,
    QListWidgetItem,
    QListView,
    QAbstractItemView,
    QScrollArea,
    QMessageBox,
    QProgressBar,
    QComboBox,
    QDialog,
    QInputDialog,
    QGraphicsScene,
    QGraphicsView,
    QStackedWidget,
)

from app.photo_canvas import PhotoCanvas
from app.multi_page_overview import MultiPageOverview

from app.version import (
    APP_NAME,
    APP_VERSION,
)

from app.about_dialog import AboutDialog
from app.config import Config
from app.settings_dialog import SettingsDialog
from app.export_job import ExportJob

from app.edition import (
    get_max_pages,
    is_multi_page_export_enabled,
)

from app.export_worker import (
    CropExportWorker,
    build_export_filename,
)
from app.detection_worker import DetectionWorker
from app.thumbnail_worker import ThumbnailWorker
from app.edit_image_worker import EditImageLoadController


MIN_SUPPORTED_PROJECT_FORMAT_VERSION = 1
PROJECT_FORMAT_VERSION = 2

RECOVERY_FORMAT_VERSION = 1
AUTOSAVE_INTERVAL_MS = 60_000


class ClickablePreviewLabel(QLabel):
    def __init__(
        self,
        pixmap,
        title,
        click_callback,
        parent=None,
    ):
        super().__init__(parent)

        self.source_pixmap = pixmap
        self.preview_title = title
        self.click_callback = click_callback

        self.setCursor(
            Qt.CursorShape.PointingHandCursor
        )

        self.setToolTip(
            self.tr(
                "クリックすると拡大表示します"
            )
        )

    def mousePressEvent(
        self,
        event,
    ):
        if (
            event.button()
            == Qt.MouseButton.LeftButton
        ):
            if self.click_callback is not None:
                self.click_callback(
                    self.source_pixmap,
                    self.preview_title,
                )

            event.accept()
            return

        super().mousePressEvent(
            event
        )


class CropPreviewGraphicsView(QGraphicsView):
    def __init__(
        self,
        pixmap,
        parent=None,
    ):
        super().__init__(parent)

        self.source_pixmap = pixmap

        self.preview_scene = QGraphicsScene(
            self
        )

        self.setScene(
            self.preview_scene
        )

        self.pixmap_item = (
            self.preview_scene.addPixmap(
                self.source_pixmap
            )
        )

        self.preview_scene.setSceneRect(
            self.pixmap_item.boundingRect()
        )

        self.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform,
            True,
        )

        self.setDragMode(
            QGraphicsView.DragMode.ScrollHandDrag
        )

        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )

        self.setResizeAnchor(
            QGraphicsView.ViewportAnchor.AnchorViewCenter
        )

        self.setBackgroundBrush(
            QColor(
                40,
                40,
                40,
            )
        )

        self.zoom_factor = 1.20

    def set_pixmap(
        self,
        pixmap,
    ):
        if pixmap is None or pixmap.isNull():
            return

        self.source_pixmap = pixmap

        self.pixmap_item.setPixmap(
            self.source_pixmap
        )

        self.preview_scene.setSceneRect(
            self.pixmap_item.boundingRect()
        )

        self.fit_image()

    def fit_image(self):
        if self.source_pixmap.isNull():
            return

        self.resetTransform()

        self.fitInView(
            self.pixmap_item,
            Qt.AspectRatioMode.KeepAspectRatio,
        )

    def zoom_in(self):
        self.scale(
            self.zoom_factor,
            self.zoom_factor,
        )

    def zoom_out(self):
        inverse_factor = (
            1.0
            / self.zoom_factor
        )

        self.scale(
            inverse_factor,
            inverse_factor,
        )

    def wheelEvent(
        self,
        event,
    ):
        if event.angleDelta().y() > 0:
            self.zoom_in()
        else:
            self.zoom_out()

        event.accept()

    def showEvent(
        self,
        event,
    ):
        super().showEvent(
            event
        )

        self.fit_image()


class CropPreviewDialog(QDialog):
    def __init__(
        self,
        preview_items,
        current_index=0,
        parent=None,
    ):
        super().__init__(parent)

        self.preview_items = list(
            preview_items
        )

        self.current_index = current_index

        if not self.preview_items:
            return

        self.current_index = max(
            0,
            min(
                self.current_index,
                len(self.preview_items) - 1,
            ),
        )

        current_item = (
            self.preview_items[
                self.current_index
            ]
        )

        self.resize(
            1000,
            750,
        )

        self.viewer = (
            CropPreviewGraphicsView(
                current_item["pixmap"],
                self,
            )
        )

        self.zoom_out_button = QPushButton(
            "−"
        )

        self.zoom_in_button = QPushButton(
            "+"
        )

        self.fit_button = QPushButton(
            self.tr("全体表示")
        )

        self.previous_button = QPushButton(
            self.tr("◀ 前へ")
        )

        self.position_label = QLabel()

        self.next_button = QPushButton(
            self.tr("次へ ▶")
        )

        self.maximize_button = QPushButton(
            self.tr("最大化")
        )

        self.zoom_out_button.setFixedWidth(
            44
        )

        self.zoom_in_button.setFixedWidth(
            44
        )

        self.previous_button.setMinimumWidth(
            80
        )

        self.next_button.setMinimumWidth(
            80
        )

        self.position_label.setMinimumWidth(
            60
        )

        self.position_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.zoom_out_button.setToolTip(
            self.tr(
                "画像を縮小します"
            )
        )

        self.zoom_in_button.setToolTip(
            self.tr(
                "画像を拡大します"
            )
        )

        self.fit_button.setToolTip(
            self.tr(
                "画像全体が収まる表示に戻します"
            )
        )

        self.previous_button.setToolTip(
            self.tr(
                "前の切り抜きプレビューへ移動します"
            )
        )

        self.next_button.setToolTip(
            self.tr(
                "次の切り抜きプレビューへ移動します"
            )
        )

        self.maximize_button.setToolTip(
            self.tr(
                "プレビュー画面を最大化します"
            )
        )

        self.zoom_out_button.clicked.connect(
            self.viewer.zoom_out
        )

        self.zoom_in_button.clicked.connect(
            self.viewer.zoom_in
        )

        self.fit_button.clicked.connect(
            self.viewer.fit_image
        )

        self.previous_button.clicked.connect(
            self.show_previous_preview
        )

        self.next_button.clicked.connect(
            self.show_next_preview
        )

        self.maximize_button.clicked.connect(
            self.toggle_maximized
        )

        button_layout = QHBoxLayout()

        button_layout.addWidget(
            self.zoom_out_button
        )

        button_layout.addWidget(
            self.zoom_in_button
        )

        button_layout.addWidget(
            self.fit_button
        )

        button_layout.addStretch()

        button_layout.addWidget(
            self.previous_button
        )

        button_layout.addWidget(
            self.position_label
        )

        button_layout.addWidget(
            self.next_button
        )

        button_layout.addStretch()

        button_layout.addWidget(
            self.maximize_button
        )

        main_layout = QVBoxLayout(
            self
        )

        main_layout.addLayout(
            button_layout
        )

        main_layout.addWidget(
            self.viewer,
            1,
        )

        self.update_preview_display()

    def toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()

            self.maximize_button.setText(
                self.tr("最大化")
            )

            self.maximize_button.setToolTip(
                self.tr(
                    "プレビュー画面を最大化します"
                )
            )

        else:
            self.showMaximized()

            self.maximize_button.setText(
                self.tr("元に戻す")
            )

            self.maximize_button.setToolTip(
                self.tr(
                    "プレビュー画面を元のサイズに戻します"
                )
            )

    def update_preview_display(self):
        if not self.preview_items:
            return

        current_item = (
            self.preview_items[
                self.current_index
            ]
        )

        pixmap = current_item[
            "pixmap"
        ]

        title = current_item[
            "title"
        ]

        self.setWindowTitle(
            self.tr(
                "切り抜きプレビュー - {title}"
            ).format(
                title=title
            )
        )

        self.viewer.set_pixmap(
            pixmap
        )

        self.position_label.setText(
            (
                f"{self.current_index + 1}"
                f" / {len(self.preview_items)}"
            )
        )

        self.previous_button.setEnabled(
            self.current_index > 0
        )

        self.next_button.setEnabled(
            self.current_index
            < len(self.preview_items) - 1
        )

    def show_previous_preview(self):
        if self.current_index <= 0:
            return

        self.current_index -= 1

        self.update_preview_display()

    def show_next_preview(self):
        if (
            self.current_index
            >= len(self.preview_items) - 1
        ):
            return

        self.current_index += 1

        self.update_preview_display()

    def keyPressEvent(
        self,
        event,
    ):
        if event.key() == Qt.Key.Key_Left:
            self.show_previous_preview()
            event.accept()
            return

        if event.key() == Qt.Key.Key_Right:
            self.show_next_preview()
            event.accept()
            return

        super().keyPressEvent(
            event
        )

class PageListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.control_size = 24
        self.control_margin = 6

        self.delete_callback = None
        self.check_callback = None
        self.rect_count_callback = None
        self.export_progress_callback = None

        self.hover_control = None

        self.setMouseTracking(
            True
        )

        self.viewport().setMouseTracking(
            True
        )

    def indexAt(self, point):
        """サムネイルの表示範囲とクリック判定を一致させる。"""

        # Qtの標準判定を優先する
        index = super().indexAt(point)

        if index.isValid():
            return index

        # サムネイル表示以外では従来の判定を使用する
        if (
            self.viewMode()
            != QListView.ViewMode.IconMode
            or not self.viewport().rect().contains(point)
        ):
            return index

        matched_item = None

        # 標準判定で取得できなかった場合に限り、
        # 実際のサムネイルの表示範囲を確認する
        for row in range(self.count()):
            item = self.item(row)

            if item is None or item.isHidden():
                continue

            item_rect = self.visualItemRect(item)

            if not item_rect.contains(point):
                continue

            # 複数の項目が重なっている場合は誤選択を防ぐ
            if matched_item is not None:
                return index

            matched_item = item

        if matched_item is not None:
            return self.indexFromItem(matched_item)

        return index

    def setSelection(self, rect, command):
        """サムネイルの表示範囲に基づいて選択状態を同期する。"""

        # コンパクト表示ではQtの標準処理を使用する
        if (
            self.viewMode()
            != QListView.ViewMode.IconMode
        ):
            super().setSelection(
                rect,
                command,
            )
            return

        selection_model = self.selectionModel()

        if selection_model is None:
            super().setSelection(
                rect,
                command,
            )
            return

        # ---------------------------------
        # 単一点のクリック
        # ---------------------------------
        if (
            rect.width() == 1
            and rect.height() == 1
        ):
            point = rect.center()

            native_index = super().indexAt(point)
            actual_index = self.indexAt(point)

            if (
                not native_index.isValid()
                and actual_index.isValid()
            ):
                selection_model.select(
                    actual_index,
                    command,
                )

                self.viewport().update()
                return

            # 正常なクリックは従来どおり処理する
            super().setSelection(
                rect,
                command,
            )
            return

        # ---------------------------------
        # Shiftキーなどによる範囲選択
        # ---------------------------------
        from PySide6.QtCore import QItemSelection

        selection_rect = rect.normalized()

        selection = QItemSelection()

        for row in range(self.count()):
            item = self.item(row)

            if item is None or item.isHidden():
                continue

            flags = item.flags()

            if not (
                flags & Qt.ItemFlag.ItemIsSelectable
            ):
                continue

            if not (
                flags & Qt.ItemFlag.ItemIsEnabled
            ):
                continue

            item_rect = self.visualItemRect(item)

            if not item_rect.intersects(
                selection_rect
            ):
                continue

            index = self.indexFromItem(item)

            if not index.isValid():
                continue

            selection.select(
                index,
                index,
            )

        # Qtが指定した選択方法を維持して、
        # 対象ページをまとめて選択する
        selection_model.select(
            selection,
            command,
        )

        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)

        painter = QPainter(
            self.viewport()
        )

        for row in range(
            self.count()
        ):
            item = self.item(
                row
            )

            if item is None:
                continue

            item_rect = self.visualItemRect(
                item
            )

            if not item_rect.intersects(
                self.viewport().rect()
            ):
                continue

            size = self.control_size
            margin = self.control_margin

            # ---------------------------------
            # ページ操作コントロール
            #
            # クリック領域は従来の24pxを維持し、
            # 描画だけ少し小さくして
            # 中央キャンバスの操作UIに合わせる。
            # ---------------------------------
            visual_inset = 1
            visual_size = (
                size - visual_inset * 2
            )

            # ---------------------------------
            # 書き出し対象チェック
            # ---------------------------------
            check_x = (
                item_rect.left()
                + margin
            )

            check_y = (
                item_rect.top()
                + margin
            )

            checked = bool(
                item.data(
                    Qt.ItemDataRole.UserRole
                )
            )

            check_hovered = (
                self.hover_control
                == ("check", row)
            )

            check_visual_x = (
                check_x + visual_inset
            )

            check_visual_y = (
                check_y + visual_inset
            )

            painter.save()

            if check_hovered and checked:
                check_background = QColor(
                    47,
                    128,
                    237,
                    245,
                )

                check_border = QColor(
                    47,
                    128,
                    237,
                    255,
                )

                check_text_color = QColor(
                    255,
                    255,
                    255,
                )

            elif check_hovered:
                check_background = QColor(
                    55,
                    55,
                    55,
                    245,
                )

                check_border = QColor(
                    125,
                    175,
                    255,
                    255,
                )

                check_text_color = QColor(
                    125,
                    175,
                    255,
                )

            elif checked:
                check_background = QColor(
                    45,
                    45,
                    45,
                    235,
                )

                check_border = QColor(
                    47,
                    128,
                    237,
                    230,
                )

                check_text_color = QColor(
                    125,
                    175,
                    255,
                )

            else:
                check_background = QColor(
                    45,
                    45,
                    45,
                    210,
                )

                check_border = QColor(
                    95,
                    95,
                    95,
                    220,
                )

                check_text_color = QColor(
                    125,
                    175,
                    255,
                )

            painter.setPen(
                QPen(
                    check_border,
                    1,
                )
            )

            painter.setBrush(
                check_background
            )

            painter.drawRoundedRect(
                QRectF(
                    check_visual_x,
                    check_visual_y,
                    visual_size,
                    visual_size,
                ),
                4,
                4,
            )

            if checked:
                painter.setPen(
                    check_text_color
                )

                painter.drawText(
                    check_visual_x,
                    check_visual_y,
                    visual_size,
                    visual_size,
                    Qt.AlignmentFlag.AlignCenter,
                    "✓",
                )

            painter.restore()

            # ---------------------------------
            # コンパクト表示用メタ情報
            #
            # ページ番号と枠数を
            # QListWidget の文字列から分離して描画する。
            # これによりファイル名が省略されても
            # 枠数は常に表示される。
            # ---------------------------------
            if (
                self.viewMode()
                == QListView.ViewMode.ListMode
                and self.rect_count_callback
                is not None
            ):
                compact_rect_count = (
                    self.rect_count_callback(row)
                )

                compact_page_text = (
                    f"{row + 1:03d}"
                )

                compact_page_x = (
                    check_x
                    + size
                    + 4
                )

                compact_page_width = 28

                compact_meta_y = (
                    item_rect.top()
                    + 2
                )

                compact_meta_height = (
                    item_rect.height()
                    - 4
                )

                painter.save()

                painter.setPen(
                    QColor(
                        210,
                        210,
                        210,
                    )
                )

                painter.drawText(
                    compact_page_x,
                    compact_meta_y,
                    compact_page_width,
                    compact_meta_height,
                    Qt.AlignmentFlag.AlignCenter,
                    compact_page_text,
                )

                compact_badge_text = str(
                    compact_rect_count
                )

                compact_font_metrics = (
                    painter.fontMetrics()
                )

                compact_badge_width = max(
                    22,
                    compact_font_metrics.horizontalAdvance(
                        compact_badge_text
                    )
                    + 10,
                )

                compact_badge_height = 20

                compact_badge_x = (
                    compact_page_x
                    + compact_page_width
                    + 4
                )

                compact_badge_y = (
                    item_rect.top()
                    + (
                        item_rect.height()
                        - compact_badge_height
                    )
                    // 2
                )

                painter.setPen(
                    Qt.PenStyle.NoPen
                )

                painter.setBrush(
                    QColor(
                        55,
                        55,
                        55,
                        230,
                    )
                )

                painter.drawRoundedRect(
                    QRectF(
                        compact_badge_x,
                        compact_badge_y,
                        compact_badge_width,
                        compact_badge_height,
                    ),
                    4,
                    4,
                )

                painter.setPen(
                    QColor(
                        255,
                        255,
                        255,
                    )
                )

                painter.drawText(
                    compact_badge_x,
                    compact_badge_y,
                    compact_badge_width,
                    compact_badge_height,
                    Qt.AlignmentFlag.AlignCenter,
                    compact_badge_text,
                )

                painter.restore()

            # ---------------------------------
            # ページ削除ボタン
            # ---------------------------------
            delete_right = min(
                item_rect.right(),
                self.viewport().rect().right(),
            )

            delete_x = (
                delete_right
                - size
                - margin
            )

            delete_y = (
                item_rect.top()
                + margin
            )

            delete_hovered = (
                self.hover_control
                == ("delete", row)
            )

            delete_visual_x = (
                delete_x + visual_inset
            )

            delete_visual_y = (
                delete_y + visual_inset
            )

            painter.save()

            painter.setPen(
                Qt.PenStyle.NoPen
            )

            if delete_hovered:
                delete_background = QColor(
                    190,
                    60,
                    60,
                    245,
                )

                delete_text_color = QColor(
                    255,
                    255,
                    255,
                )

            else:
                delete_background = QColor(
                    45,
                    45,
                    45,
                    235,
                )

                delete_text_color = QColor(
                    255,
                    125,
                    125,
                )

            painter.setBrush(
                delete_background
            )

            painter.drawRoundedRect(
                QRectF(
                    delete_visual_x,
                    delete_visual_y,
                    visual_size,
                    visual_size,
                ),
                4,
                4,
            )

            painter.setPen(
                delete_text_color
            )

            painter.drawText(
                delete_visual_x,
                delete_visual_y,
                visual_size,
                visual_size,
                Qt.AlignmentFlag.AlignCenter,
                "×",
            )

            painter.restore()

            # ---------------------------------
            # 切り抜き枠数バッジ
            # ---------------------------------
            if (
                self.viewMode()
                == QListView.ViewMode.IconMode
                and self.rect_count_callback
                is not None
            ):
                rect_count = (
                    self.rect_count_callback(row)
                )

                badge_text = (
                    self.tr(
                        "{count}枠"
                    ).format(
                        count=rect_count
                    )
                )

                font_metrics = (
                    painter.fontMetrics()
                )

                badge_width = max(
                    34,
                    font_metrics.horizontalAdvance(
                        badge_text
                    )
                    + 14,
                )

                badge_height = 20

                badge_x = (
                    item_rect.right()
                    - badge_width
                    - margin
                )

                badge_y = (
                    item_rect.top()
                    + 34
                    + 75
                    - badge_height
                )

                painter.save()

                painter.setPen(
                    Qt.PenStyle.NoPen
                )

                painter.setBrush(
                    QColor(
                        40,
                        40,
                        40,
                        220,
                    )
                )

                painter.drawRoundedRect(
                    badge_x,
                    badge_y,
                    badge_width,
                    badge_height,
                    5,
                    5,
                )

                painter.setPen(
                    QColor(
                        255,
                        255,
                        255,
                    )
                )

                painter.drawText(
                    badge_x,
                    badge_y,
                    badge_width,
                    badge_height,
                    Qt.AlignmentFlag.AlignCenter,
                    badge_text,
                )
                painter.restore()

            # ---------------------------------
            # 書き出し進捗
            # ---------------------------------
            export_progress = None

            if (
                self.export_progress_callback
                is not None
            ):
                export_progress = (
                    self.export_progress_callback(
                        row
                    )
                )

            if export_progress is not None:
                page_saved_count = int(
                    export_progress.get(
                        "saved_count",
                        0,
                    )
                )

                page_total_count = int(
                    export_progress.get(
                        "total_count",
                        0,
                    )
                )

                export_completed = (
                    page_total_count > 0
                    and page_saved_count
                    >= page_total_count
                )

                painter.save()

                progress_height = 20

                if (
                    self.viewMode()
                    == QListView.ViewMode.IconMode
                ):
                    if export_completed:
                        progress_text = (
                            f"✓ {page_saved_count}"
                            f" / {page_total_count}"
                        )
                    else:
                        progress_text = (
                            f"{page_saved_count}"
                            f" / {page_total_count}"
                        )

                    progress_font_metrics = (
                        painter.fontMetrics()
                    )

                    progress_width = max(
                        54,
                        progress_font_metrics.horizontalAdvance(
                            progress_text
                        )
                        + 12,
                    )

                    progress_x = (
                        item_rect.left()
                        + margin
                    )

                    progress_y = (
                        item_rect.top()
                        + 34
                        + 75
                        - progress_height
                    )

                    painter.setPen(
                        Qt.PenStyle.NoPen
                    )

                    if export_completed:
                        painter.setBrush(
                            QColor(
                                55,
                                145,
                                85,
                                235,
                            )
                        )

                    else:
                        painter.setBrush(
                            QColor(
                                47,
                                128,
                                237,
                                235,
                            )
                        )

                    painter.drawRoundedRect(
                        QRectF(
                            progress_x,
                            progress_y,
                            progress_width,
                            progress_height,
                        ),
                        5,
                        5,
                    )

                    painter.setPen(
                        QColor(
                            255,
                            255,
                            255,
                        )
                    )

                    painter.drawText(
                        progress_x,
                        progress_y,
                        progress_width,
                        progress_height,
                        Qt.AlignmentFlag.AlignCenter,
                        progress_text,
                    )

                else:
                    if export_completed:
                        compact_progress_text = (
                            f"✓ {page_saved_count}"
                            f"/{page_total_count}"
                        )
                    else:
                        compact_progress_text = (
                            f"{page_saved_count}"
                            f"/{page_total_count}"
                        )

                    compact_progress_font_metrics = (
                        painter.fontMetrics()
                    )

                    compact_progress_width = max(
                        36,
                        compact_progress_font_metrics.horizontalAdvance(
                            compact_progress_text
                        )
                        + 8,
                    )

                    progress_x = (
                        delete_x
                        - compact_progress_width
                        - 8
                    )

                    progress_y = (
                        item_rect.top()
                        + (
                            item_rect.height()
                            - progress_height
                        )
                        // 2
                    )

                    if export_completed:
                        painter.setPen(
                            QColor(
                                105,
                                200,
                                125,
                            )
                        )

                    else:
                        painter.setPen(
                            QColor(
                                110,
                                165,
                                235,
                            )
                        )

                    painter.drawText(
                        progress_x,
                        progress_y,
                        compact_progress_width,
                        progress_height,
                        Qt.AlignmentFlag.AlignCenter,
                        compact_progress_text,
                    )

                painter.restore()

    def mouseMoveEvent(self, event):
        pos = event.position()

        size = self.control_size
        margin = self.control_margin

        new_hover_control = None

        for row in range(
            self.count()
        ):
            item = self.item(
                row
            )

            if item is None:
                continue

            item_rect = self.visualItemRect(
                item
            )

            if not item_rect.intersects(
                self.viewport().rect()
            ):
                continue

            check_x = (
                item_rect.left()
                + margin
            )

            check_y = (
                item_rect.top()
                + margin
            )

            delete_right = min(
                item_rect.right(),
                self.viewport().rect().right(),
            )

            delete_x = (
                delete_right
                - size
                - margin
            )

            delete_y = (
                item_rect.top()
                + margin
            )

            if (
                check_x
                <= pos.x()
                <= check_x + size
                and check_y
                <= pos.y()
                <= check_y + size
            ):
                new_hover_control = (
                    "check",
                    row,
                )

                break

            if (
                delete_x
                <= pos.x()
                <= delete_x + size
                and delete_y
                <= pos.y()
                <= delete_y + size
            ):
                new_hover_control = (
                    "delete",
                    row,
                )

                break

        if (
            new_hover_control
            != self.hover_control
        ):
            self.hover_control = (
                new_hover_control
            )

            self.viewport().update()

        if self.hover_control is not None:
            self.viewport().setCursor(
                Qt.CursorShape.PointingHandCursor
            )
        else:
            self.viewport().unsetCursor()

        super().mouseMoveEvent(
            event
        )

    def leaveEvent(self, event):
        if self.hover_control is not None:
            self.hover_control = None
            self.viewport().update()

        self.viewport().unsetCursor()

        super().leaveEvent(
            event
        )

    def mousePressEvent(self, event):
        pos = event.position()

        size = self.control_size
        margin = self.control_margin

        # ---------------------------------
        # ページ削除ボタン
        #
        # itemAt() に依存せず、
        # 描画している各ページの×領域を
        # 直接調べる
        # ---------------------------------
        for row in range(
            self.count()
        ):
            item = self.item(
                row
            )

            if item is None:
                continue

            item_rect = self.visualItemRect(
                item
            )

            if not item_rect.intersects(
                self.viewport().rect()
            ):
                continue

            delete_right = min(
                item_rect.right(),
                self.viewport().rect().right(),
            )

            delete_x = (
                delete_right
                - size
                - margin
            )

            delete_y = (
                item_rect.top()
                + margin
            )

            if (
                delete_x
                <= pos.x()
                <= delete_x + size
                and delete_y
                <= pos.y()
                <= delete_y + size
            ):
                if self.delete_callback is not None:
                    self.delete_callback(
                        row
                    )

                event.accept()
                return

        # ---------------------------------
        # 通常の項目判定
        # ---------------------------------
        item = self.itemAt(
            pos.toPoint()
        )

        if item is not None:
            row = self.row(
                item
            )

            item_rect = self.visualItemRect(
                item
            )

            check_x = (
                item_rect.left()
                + margin
            )

            check_y = (
                item_rect.top()
                + margin
            )

            # ---------------------------------
            # 書き出し対象チェック
            # ---------------------------------
            if (
                check_x
                <= pos.x()
                <= check_x + size
                and check_y
                <= pos.y()
                <= check_y + size
            ):
                current_state = bool(
                    item.data(
                        Qt.ItemDataRole.UserRole
                    )
                )

                new_state = not current_state

                item.setData(
                    Qt.ItemDataRole.UserRole,
                    new_state,
                )

                if self.check_callback is not None:
                    self.check_callback(
                        row,
                        new_state,
                    )

                self.viewport().update()

                event.accept()
                return

        super().mousePressEvent(
            event
        )

    def wheelEvent(self, event):
        scrollbar = self.verticalScrollBar()

        angle_delta = event.angleDelta().y()
        pixel_delta = event.pixelDelta().y()

        if pixel_delta:
            scroll_amount = pixel_delta
        elif angle_delta:
            scroll_amount = int(
                angle_delta / 120 * 45
            )
        else:
            super().wheelEvent(event)
            return

        scrollbar.setValue(
            scrollbar.value() - scroll_amount
        )

        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(
            event
        )

        available_width = max(
            108,
            self.viewport().width() - 8,
        )

        if (
            self.viewMode()
            == QListView.ViewMode.IconMode
        ):
            item_height = 142
        else:
            item_height = 40

        self.setGridSize(
            QSize(
                available_width,
                item_height,
            )
        )

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.export_thread = None
        self.export_worker = None

        self.export_process = None
        self.export_process_job_path = None
        self.export_process_stdout_buffer = ""
        self.export_process_stdout_parse_buffer = ""
        self.export_process_stderr_buffer = ""

        self.export_running = False
        self.export_preparing = False
        self.export_paused = False
        self.export_page_progress = {}

        self.export_queue = []
        self.current_export_job = None

        self.detection_thread = None
        self.detection_worker = None

        self.detection_running = False
        self.detection_image_path = None

        # ---------------------------------
        # サムネイル非同期生成
        # ---------------------------------
        self.thumbnail_thread = None
        self.thumbnail_worker = None
        self.thumbnail_running = False
        self.thumbnail_pending_paths = []

        # ---------------------------------
        # 編集用画像の非同期読み込み管理
        # ---------------------------------
        self.edit_image_load_controller = (
            EditImageLoadController(self)
        )

        self._multi_page_load_generation = 0

        self._multi_page_load_queue = []

        self._multi_page_active_request = None

        self.edit_image_load_controller.image_ready.connect(
            self.on_multi_page_image_ready
        )

        self.edit_image_load_controller.failed.connect(
            self.on_multi_page_image_failed
        )

        self.edit_image_load_controller.finished.connect(
            self.on_multi_page_image_finished
        )

        # ---------------------------------
        # PDF別プロセス変換
        # ---------------------------------
        self.pdf_process = None
        self.pdf_process_stdout_buffer = ""

        self.pdf_conversion_running = False

        self.pending_pdf_paths = []
        self.pending_image_paths = []

        self.current_pdf_limit_was_reached = False

        self.setWindowTitle(
            f"{APP_NAME} {APP_VERSION}"
        )
        self.resize(1000, 700)
        self.setAcceptDrops(True)

        self.current_image_path = None
        self.current_pixmap = None
        self.detected_rects = []

        self.pixmap_cache = {}
        self.pixmap_cache_limit = 3

        self.current_project_path = None

        self.project_modified = False

        self.image_paths = []
        self.current_page_index = -1

        self.page_source_sizes = {}
        self.page_thumbnail_base_pixmaps = {}

        self.page_rects = {}
        self.page_angles = {}
        self.page_aspect_modes = {}
        self.page_group_ids = {}
        self.page_mosaic_rects = {}
        self.page_mosaic_angles = {}
        self.deleted_pages_stack = []

        # 共通Undo・Redo履歴管理
        from app.undo_history import UndoHistory

        self.undo_history = UndoHistory(
            max_entries=30
        )

        self.page_export_enabled = []

        # 複数ページへの一括貼り付けUndo / Redo
        self.bulk_paste_undo_state = None
        self.bulk_paste_redo_state = None
        self.bulk_paste_in_progress = False

        # コピーした枠のコピー元ページを保持する
        self.copied_rects_source_page_index = -1
        self.copied_rects_source_image_path = None

        self.pdf_temp_dir = (
            Path.home()
            / ".albumcrop_studio"
            / "pdf_pages"
        )

        self.pdf_temp_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.recovery_dir = (
            Path.home()
            / ".albumcrop_studio"
            / "recovery"
        )

        self.recovery_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        recovery_session_id = (
            f"{os.getpid()}_"
            f"{int(time.time())}"
        )

        self.recovery_file_path = (
            self.recovery_dir
            / (
                "recovery_"
                f"{recovery_session_id}.json"
            )
        )

        self.autosave_last_snapshot = None

        self.autosave_timer = QTimer(
            self
        )
        self.autosave_timer.setInterval(
            AUTOSAVE_INTERVAL_MS
        )
        self.autosave_timer.timeout.connect(
            self.perform_autosave
        )
        self.autosave_timer.start()

        QTimer.singleShot(
            0,
            self.check_for_recovery_files,
        )

        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)

        self.content_splitter = QSplitter(
            Qt.Orientation.Horizontal
        )

        self.content_splitter.setChildrenCollapsible(
            False
        )

        self.content_splitter.splitterMoved.connect(
            lambda position, index:
            self.update_crop_preview()
        )

        self.page_list = PageListWidget()
        self.page_list.setStyleSheet("""
            QListWidget::item {
                padding-top: 34px;
                padding-left: 4px;
                padding-right: 4px;
                padding-bottom: 4px;
                margin: 2px;
                border: 2px solid transparent;
                color: #d0d0d0;
            }

            QListWidget::item:selected {
                background-color: #263442;
                border: 2px solid #2f80ed;
                border-radius: 4px;
                color: #ffffff;
            }
        """)
        self.page_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.page_list.delete_callback = self.delete_current_page
        self.page_list.check_callback = (
            self.set_page_export_enabled
        )

        self.page_list.rect_count_callback = (
            self.get_page_rect_count
        )

        self.page_list.export_progress_callback = (
            lambda row:
            self.export_page_progress.get(
                row
            )
        )

        self.page_list.setMinimumWidth(120)

        self.page_list.setViewMode(
            QListView.ViewMode.IconMode
        )

        self.page_list.setFlow(
            QListView.Flow.TopToBottom
        )

        self.page_list.setWrapping(False)

        self.page_list.setResizeMode(
            QListView.ResizeMode.Adjust
        )

        self.page_list.setMovement(
            QListView.Movement.Static
        )

        self.page_list.setIconSize(
            QSize(100, 75)
        )

        self.page_list.setGridSize(
            QSize(135, 142)
        )

        self.page_list.setTextElideMode(
            Qt.TextElideMode.ElideMiddle
        )
        self.page_list.currentRowChanged.connect(
            self.change_page_from_list
        )

        # ---------------------------------
        # ページ一覧の表示モード切り替え
        # ---------------------------------
        self.page_list_display_mode = "thumbnail"

        self.thumbnail_view_button = QToolButton()
        self.compact_view_button = QToolButton()

        self.thumbnail_view_button.setCheckable(
            True
        )

        self.compact_view_button.setCheckable(
            True
        )

        self.thumbnail_view_button.setChecked(
            True
        )

        self.thumbnail_view_button.setFixedSize(
            38,
            30,
        )

        self.compact_view_button.setFixedSize(
            38,
            30,
        )

        self.thumbnail_view_button.setToolTip(
            self.tr("サムネイル表示")
        )

        self.compact_view_button.setToolTip(
            self.tr("コンパクト表示")
        )

        self.thumbnail_view_button.setStyleSheet("""
            QToolButton {
                border: 1px solid #4a4a4a;
                border-right: 0px;
                border-top-left-radius: 5px;
                border-bottom-left-radius: 5px;
                border-top-right-radius: 0px;
                border-bottom-right-radius: 0px;
                background-color: #1f1f1f;
            }

            QToolButton:hover {
                background-color: #333333;
            }

            QToolButton:checked {
                background-color: #4a4a4a;
                border-color: #6a6a6a;
            }
        """)

        self.compact_view_button.setStyleSheet("""
            QToolButton {
                border: 1px solid #4a4a4a;
                border-top-left-radius: 0px;
                border-bottom-left-radius: 0px;
                border-top-right-radius: 5px;
                border-bottom-right-radius: 5px;
                background-color: #1f1f1f;
            }

            QToolButton:hover {
                background-color: #333333;
            }

            QToolButton:checked {
                background-color: #4a4a4a;
                border-color: #6a6a6a;
            }
        """)

        # サムネイル表示アイコン
        thumbnail_pixmap = QPixmap(
            24,
            20,
        )

        thumbnail_pixmap.fill(
            Qt.GlobalColor.transparent
        )

        thumbnail_painter = QPainter(
            thumbnail_pixmap
        )

        thumbnail_painter.setPen(
            QPen(
                QColor(255, 255, 255),
                2,
            )
        )

        thumbnail_painter.drawRect(
            2,
            2,
            8,
            6,
        )

        thumbnail_painter.drawRect(
            14,
            2,
            8,
            6,
        )

        thumbnail_painter.drawRect(
            2,
            12,
            8,
            6,
        )

        thumbnail_painter.drawRect(
            14,
            12,
            8,
            6,
        )

        thumbnail_painter.end()

        self.thumbnail_view_button.setIcon(
            QIcon(
                thumbnail_pixmap
            )
        )

        # コンパクト表示アイコン
        compact_pixmap = QPixmap(
            24,
            20,
        )

        compact_pixmap.fill(
            Qt.GlobalColor.transparent
        )

        compact_painter = QPainter(
            compact_pixmap
        )

        compact_painter.setPen(
            QPen(
                QColor(255, 255, 255),
                2,
            )
        )

        compact_painter.drawLine(
            3,
            4,
            21,
            4,
        )

        compact_painter.drawLine(
            3,
            10,
            21,
            10,
        )

        compact_painter.drawLine(
            3,
            16,
            21,
            16,
        )

        compact_painter.end()

        self.compact_view_button.setIcon(
            QIcon(
                compact_pixmap
            )
        )

        self.page_list_display_button_group = (
            QButtonGroup(
                self
            )
        )

        self.page_list_display_button_group.setExclusive(
            True
        )

        self.page_list_display_button_group.addButton(
            self.thumbnail_view_button
        )

        self.page_list_display_button_group.addButton(
            self.compact_view_button
        )

        self.thumbnail_view_button.clicked.connect(
            lambda:
            self.set_page_list_display_mode(
                "thumbnail"
            )
        )

        self.compact_view_button.clicked.connect(
            lambda:
            self.set_page_list_display_mode(
                "compact"
            )
        )

        page_list_display_layout = QHBoxLayout()

        page_list_display_layout.setSpacing(
            0
        )

        page_list_display_layout.addWidget(
            self.thumbnail_view_button
        )

        page_list_display_layout.addWidget(
            self.compact_view_button
        )

        page_list_display_layout.addStretch()

        # ---------------------------------
        # 書き出し対象の一括操作
        # ---------------------------------
        export_target_label = QLabel(
            self.tr("書き出し対象")
        )

        self.export_all_on_button = QPushButton(
            self.tr("すべて")
        )

        self.export_all_off_button = QPushButton(
            self.tr("なし")
        )

        self.export_all_on_button.setFixedHeight(
            30
        )

        self.export_all_off_button.setFixedHeight(
            30
        )

        self.export_all_on_button.setToolTip(
            self.tr(
                "すべてのページを書き出し対象にします"
            )
        )

        self.export_all_off_button.setToolTip(
            self.tr(
                "すべてのページを書き出し対象から外します"
            )
        )

        self.export_all_on_button.clicked.connect(
            lambda:
            self.set_all_page_export_enabled(
                True
            )
        )

        self.export_all_off_button.clicked.connect(
            lambda:
            self.set_all_page_export_enabled(
                False
            )
        )

        export_check_layout = QHBoxLayout()

        export_check_layout.setSpacing(
            6
        )

        export_check_layout.addWidget(
            self.export_all_on_button
        )

        export_check_layout.addWidget(
            self.export_all_off_button
        )

        # Free版では一括書き出し操作を表示しない
        if not is_multi_page_export_enabled():
            self.export_all_on_button.setVisible(
                False
            )

            self.export_all_off_button.setVisible(
                False
            )

        self.delete_page_button = QPushButton(
            self.tr("🗑 ページを削除")
        )

        self.delete_page_button.setFixedHeight(
            32
        )

        self.delete_page_button.setMinimumWidth(
            120
        )

        self.delete_page_button.setEnabled(
            False
        )

        self.delete_page_button.clicked.connect(
            self.delete_current_page
        )

        page_list_layout = QVBoxLayout()
        page_list_layout.addLayout(
            page_list_display_layout
        )

        page_list_layout.addWidget(
            export_target_label
        )

        page_list_layout.addLayout(
            export_check_layout
        )

        page_list_layout.addWidget(
            self.page_list
        )

        page_list_layout.addWidget(
            self.delete_page_button,
            0,
            Qt.AlignmentFlag.AlignLeft,
        )

        page_list_container = QWidget()
        page_list_container.setLayout(page_list_layout)

        self.preview_area = PhotoCanvas()

        # 共通Undoに向けた編集操作の記録（準備段階）
        self._canvas_undo_events = []


        def record_canvas_undo_event():
            return self.record_page_rect_undo_state(
                self.current_page_index,
                self.preview_area,
            )

        self.preview_area.undo_state_saved_callback = (
            record_canvas_undo_event
        )

        # 切り抜き枠のUndo完了時に共通履歴を同期する
        def on_canvas_undo_completed():
            entry = self.undo_history.peek_undo()

            if entry is None:
                return

            if entry.get("type") != "rect_edit":
                return

            page_index = self.current_page_index

            if not (
                0 <= page_index < len(self.image_paths)
            ):
                return

            page_item = self.page_list.item(page_index)

            if page_item is None:
                return

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            current_page_id = page_item.data(
                page_id_role
            )

            if current_page_id != entry.get("page_id"):
                return

            # PhotoCanvasがUndo直前に保存した
            # 編集後の状態を共通履歴にも保持する
            if not self.preview_area.redo_stack:
                return

            import copy

            entry["after"] = copy.deepcopy(
                self.preview_area.redo_stack[-1]
            )

            # 編集後の状態を保存できた場合だけ
            # 共通履歴をRedo側へ移す
            self.undo_history.commit_undo()

            # Undo完了後にメニューとショートカットを更新する
            self.update_edit_menu_state()

            print(
                "[UNDO HISTORY SYNC] "
                "rect edit moved to redo"
            )

            print(
                "[UNDO SNAPSHOT] "
                f"before={len(entry['before']['rects'])} "
                f"after={len(entry['after']['rects'])}"
            )

        self.preview_area.undo_completed_callback = (
            on_canvas_undo_completed
        )

        # 切り抜き枠のRedo完了時に共通履歴を同期する
        def on_canvas_redo_completed():
            entry = self.undo_history.peek_redo()

            if entry is None:
                return

            if entry.get("type") != "rect_edit":
                return

            page_index = self.current_page_index

            if not (
                0 <= page_index < len(self.image_paths)
            ):
                return

            page_item = self.page_list.item(page_index)

            if page_item is None:
                return

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            current_page_id = page_item.data(
                page_id_role
            )

            if current_page_id != entry.get("page_id"):
                return

            self.undo_history.commit_redo()

            # Redo完了後にメニューとショートカットを更新する
            self.update_edit_menu_state()

            print(
                "[UNDO HISTORY SYNC] "
                "rect edit moved back to undo"
            )

        self.preview_area.redo_completed_callback = (
            on_canvas_redo_completed
        )

        self.preview_area.external_undo_callback = (
            self.undo_bulk_paste_if_available
        )

        self.preview_area.external_undo_available_callback = (
            self.has_bulk_paste_undo
        )

        self.preview_area.external_redo_callback = (
            self.redo_bulk_paste_if_available
        )

        self.preview_area.external_redo_available_callback = (
            self.has_bulk_paste_redo
        )

        self.preview_area.copied_rects_changed.connect(
            self.record_copied_rects_source_page
        )

        self.preview_area.zoom_changed.connect(
            self.on_zoom_changed
        )

        self.preview_area.selection_changed.connect(
            self.update_group_action_states
        )

        self.preview_area.rects_changed.connect(
            self.update_crop_preview
        )

        self.preview_area.rects_changed.connect(
            self.mark_project_modified
        )

        self.preview_area.rects_changed.connect(
            self.update_current_page_list_item_text
        )

        self.preview_area.rects_changed.connect(
            self.update_group_action_states
        )

        self.preview_area.rects_changed.connect(
            self.clear_bulk_paste_undo_on_rect_change
        )

        self.zoom_out_button = QPushButton("−")
        self.zoom_out_button.setFixedWidth(40)

        self.zoom_label = QLabel("100%")
        self.zoom_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.zoom_label.setFixedWidth(60)

        self.zoom_in_button = QPushButton("+")
        self.zoom_in_button.setFixedWidth(40)

        self.fit_button = QPushButton(
            self.tr("全体表示")
        )
        self.fit_button.setMinimumWidth(80)

        self.zoom_out_button.clicked.connect(
            self.preview_area.zoom_out
        )
        self.zoom_out_button.clicked.connect(
            self.update_zoom_label
        )

        self.zoom_in_button.clicked.connect(
            self.preview_area.zoom_in
        )
        self.zoom_in_button.clicked.connect(
            self.update_zoom_label
        )

        self.fit_button.clicked.connect(
            self.preview_area.reset_zoom
        )
        self.fit_button.clicked.connect(
            self.update_zoom_label
        )

        zoom_layout = QHBoxLayout()

        zoom_layout.addWidget(self.zoom_out_button)
        zoom_layout.addWidget(self.zoom_label)
        zoom_layout.addWidget(self.zoom_in_button)
        zoom_layout.addWidget(self.fit_button)

        zoom_layout.addStretch()

        # 切り抜き後プレビュー欄
        self.crop_preview_box = QGroupBox(
            self.tr("切り抜きプレビュー")
        )
        self.crop_preview_box.setMinimumWidth(140)

        crop_preview_layout = QVBoxLayout()

        self.crop_preview_scroll = QScrollArea()
        self.crop_preview_scroll.setWidgetResizable(True)

        self.crop_preview_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.crop_preview_container = QWidget()
        self.crop_preview_list_layout = QVBoxLayout(
            self.crop_preview_container
        )

        self.crop_preview_label = QLabel(
            self.tr(
                "切り抜き結果が\nここに表示されます"
            )
        )
        self.crop_preview_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.crop_preview_list_layout.addStretch()
        self.crop_preview_list_layout.addWidget(
            self.crop_preview_label
        )
        self.crop_preview_list_layout.addStretch()

        self.crop_preview_scroll.setWidget(
            self.crop_preview_container
        )

        crop_preview_layout.addWidget(
            self.crop_preview_scroll
        )

        self.crop_preview_box.setLayout(
            crop_preview_layout
        )

        # ---------------------------------
        # 中央プレビュー
        #
        # 画像領域とページ移動・ズーム操作を
        # 明確に分離する。
        # 高DPI環境でも操作部が画像へ
        # 重なって見えないよう、
        # 専用の操作バーとして配置する。
        # ---------------------------------
        preview_layout = QVBoxLayout()

        preview_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        preview_layout.setSpacing(
            6
        )

        # ---------------------------------
        # 中央画面の表示切り替え基盤
        # 0: 1枚表示（従来の編集画面）
        # 1: 複数枚表示（現在は閲覧専用）
        # ---------------------------------
        self.central_view_stack = QStackedWidget()

        self.multi_page_overview = (
            MultiPageOverview()
        )

        self.central_view_stack.addWidget(
            self.preview_area
        )

        # 複数枚表示は縦スクロール可能にする
        self.multi_page_scroll = QScrollArea()

        self.multi_page_scroll.setWidgetResizable(
            True
        )

        self.multi_page_scroll.setWidget(
            self.multi_page_overview
        )

        self.central_view_stack.addWidget(
            self.multi_page_scroll
        )

        # 初期状態は従来の1枚表示
        self.central_view_stack.setCurrentIndex(
            0
        )

        preview_layout.addWidget(
            self.central_view_stack,
            1,
        )

        preview_control_bar = QWidget()

        preview_control_bar.setMinimumHeight(
            48
        )

        preview_control_bar.setStyleSheet("""
            QWidget {
                background-color: #1f1f1f;
            }
        """)

        preview_control_layout = QHBoxLayout(
            preview_control_bar
        )

        preview_control_layout.setContentsMargins(
            8,
            4,
            8,
            4,
        )

        preview_control_layout.setSpacing(
            6
        )

        preview_control_layout.addLayout(
            zoom_layout
        )

        # ---------------------------------
        # 中央画面：1枚表示／複数枚表示
        # ---------------------------------
        self.single_view_button = QPushButton(
            self.tr("1枚表示")
        )

        self.multi_view_button = QPushButton(
            self.tr("複数枚表示")
        )

        self.single_view_button.setCheckable(True)
        self.multi_view_button.setCheckable(True)

        self.single_view_button.setChecked(True)

        self.central_view_button_group = QButtonGroup(
            self
        )

        self.central_view_button_group.setExclusive(
            True
        )

        self.central_view_button_group.addButton(
            self.single_view_button
        )

        self.central_view_button_group.addButton(
            self.multi_view_button
        )

        self.single_view_button.clicked.connect(
            lambda: self.set_central_view_mode("single")
        )

        self.multi_view_button.clicked.connect(
            lambda: self.set_central_view_mode("multi")
        )

        preview_control_layout.addWidget(
            self.single_view_button
        )

        preview_control_layout.addWidget(
            self.multi_view_button
        )

        preview_layout.addWidget(
            preview_control_bar,
            0,
        )

        preview_container = QWidget()
        preview_container.setLayout(
            preview_layout
        )

        self.content_splitter.addWidget(
            page_list_container
        )

        self.content_splitter.addWidget(
            preview_container
        )

        self.content_splitter.addWidget(
            self.crop_preview_box
        )

        # 中央の編集キャンバスを優先して伸縮させる
        self.content_splitter.setStretchFactor(
            0,
            0,
        )

        self.content_splitter.setStretchFactor(
            1,
            1,
        )

        self.content_splitter.setStretchFactor(
            2,
            0,
        )

        # 起動時のおおよその初期幅
        self.content_splitter.setSizes([
            165,
            650,
            220,
        ])

        main_layout.addWidget(
            self.content_splitter,
            1,
        )

        settings_box = QGroupBox(
            self.tr("出力設定")
        )
        settings_layout = QHBoxLayout()

        # ---------------------------------
        # 解像度
        # ---------------------------------
        dpi_layout = QHBoxLayout()
        dpi_layout.setSpacing(6)

        dpi_label = QLabel(
            self.tr("解像度")
        )

        self.dpi_spin = QSpinBox()
        self.dpi_spin.setRange(200, 1200)
        self.dpi_spin.setSuffix(" dpi")

        self.dpi_spin.setValue(
            Config.get_dpi()
        )

        self.dpi_preset_combo = QComboBox()

        self.dpi_preset_combo.addItems([
            self.tr("プリセット"),
            "200",
            "300",
            "350",
            "400",
            "600",
            "800",
            "1000",
            "1200",
        ])

        self.dpi_preset_combo.setFixedWidth(90)
        self.dpi_preset_combo.setCurrentIndex(0)

        self.dpi_preset_combo.currentTextChanged.connect(
            self.apply_dpi_preset
        )

        dpi_layout.addWidget(dpi_label)
        dpi_layout.addWidget(self.dpi_spin)
        dpi_layout.addWidget(self.dpi_preset_combo)

        # ---------------------------------
        # 余白
        # ---------------------------------
        margin_layout = QHBoxLayout()
        margin_layout.setSpacing(6)

        margin_label = QLabel(
            self.tr("余白")
        )

        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 20)
        self.margin_spin.setSuffix(" mm")

        self.margin_spin.setValue(
            Config.get_margin_mm()
        )

        margin_layout.addWidget(margin_label)
        margin_layout.addWidget(self.margin_spin)

        # ---------------------------------
        # JPEG品質
        # ---------------------------------
        jpeg_quality_layout = QHBoxLayout()
        jpeg_quality_layout.setSpacing(6)

        jpeg_quality_label = QLabel(
            self.tr("JPEG品質")
        )

        self.jpeg_quality_spin = QSpinBox()
        self.jpeg_quality_spin.setRange(1, 100)
        self.jpeg_quality_spin.setSuffix(" %")

        self.jpeg_quality_spin.setValue(
            Config.get_jpeg_quality()
        )

        jpeg_quality_layout.addWidget(
            jpeg_quality_label
        )

        jpeg_quality_layout.addWidget(
            self.jpeg_quality_spin
        )

        # ---------------------------------
        # 設定変更時の処理
        # ---------------------------------
        self.margin_spin.valueChanged.connect(
            self.mark_project_modified
        )

        self.dpi_spin.valueChanged.connect(
            self.mark_project_modified
        )

        self.jpeg_quality_spin.valueChanged.connect(
            self.mark_project_modified
        )

        self.dpi_spin.valueChanged.connect(
            self.save_settings
        )

        self.margin_spin.valueChanged.connect(
            self.save_settings
        )

        self.margin_spin.valueChanged.connect(
            self.update_crop_preview
        )

        self.jpeg_quality_spin.valueChanged.connect(
            self.save_settings
        )

        self.dpi_spin.valueChanged.connect(
            self.update_dpi_preset
        )

        # ---------------------------------
        # 出力設定全体の配置
        # ---------------------------------
        settings_layout.addLayout(dpi_layout)
        settings_layout.addSpacing(16)

        settings_layout.addLayout(margin_layout)
        settings_layout.addSpacing(16)

        settings_layout.addLayout(
            jpeg_quality_layout
        )

        settings_layout.addStretch()

        settings_box.setLayout(settings_layout)

        main_layout.addWidget(
            settings_box,
            0,
            Qt.AlignmentFlag.AlignLeft,
        )

        self.open_button = QPushButton(
            self.tr("画像を開く")
        )
        self.open_button.setMinimumHeight(40)
        self.open_button.clicked.connect(self.open_image)

        self.open_action = QAction(
            self.tr("画像を開く"),
            self,
        )

        self.open_action.setShortcut(
            QKeySequence.StandardKey.Open
        )

        self.open_action.triggered.connect(
            self.open_image
        )

        self.addAction(
            self.open_action
        )

        self.save_action = QAction(
            self.tr("作業を保存"),
            self,
        )

        self.save_action.setShortcut(
            QKeySequence.StandardKey.Save
        )

        self.save_action.triggered.connect(
            self.save_project_overwrite
        )

        self.addAction(
            self.save_action
        )

        self.save_as_action = QAction(
            self.tr("名前を付けて保存"),
            self,
        )

        self.save_as_action.setShortcut(
            QKeySequence.StandardKey.SaveAs
        )

        self.save_as_action.triggered.connect(
            self.save_project
        )

        self.addAction(self.save_as_action)


        # ← この下へ追加
        self.load_project_action = QAction(
            self.tr("作業を開く"),
            self,
        )

        self.load_project_action.triggered.connect(
            self.load_project
        )

        self.addAction(self.load_project_action)

        self.settings_action = QAction(
            self.tr("設定..."),
            self,
        )

        self.settings_action.triggered.connect(
            self.show_settings_dialog
        )

        self.addAction(
            self.settings_action
        )

        self.exit_action = QAction(
            self.tr("終了"),
            self,
        )

        self.exit_action.setShortcut(
            QKeySequence("Alt+F4")
        )

        self.exit_action.triggered.connect(
            self.close
        )

        self.addAction(self.exit_action)  

        file_menu = self.menuBar().addMenu(
            self.tr("ファイル")
        )

        edit_menu = self.menuBar().addMenu(
            self.tr("編集")
        )

        help_menu = self.menuBar().addMenu(
            self.tr("ヘルプ")
        )

        self.undo_action = QAction(
            self.tr("元に戻す"),
            self,
        )

        self.undo_action.setShortcut(
            QKeySequence("Ctrl+Z")
        )

        self.undo_action.triggered.connect(
            self.undo_with_page_fallback
        )

        edit_menu.addAction(
            self.undo_action
        )

        # 削除したページを復元する専用操作
        self.restore_page_action = QAction(
            self.tr("削除したページを復元"),
            self,
        )

        self.restore_page_action.setShortcut(
            QKeySequence("Ctrl+Shift+Z")
        )

        self.restore_page_action.triggered.connect(
            self.restore_deleted_page
        )

        edit_menu.addAction(
            self.restore_page_action
        )

        self.redo_action = QAction(
            self.tr("やり直す"),
            self,
        )

        self.redo_action.setShortcut(
            QKeySequence("Ctrl+Y")
        )

        self.redo_action.triggered.connect(
            self.redo_with_page_fallback
        )

        edit_menu.addAction(
            self.redo_action
        )

        edit_menu.addSeparator()

        self.cut_action = QAction(
            self.tr("切り取り"),
            self,
        )

        self.cut_action.setShortcut(
            QKeySequence("Ctrl+X")
        )

        self.cut_action.triggered.connect(
            self.cut_selected_rects
        )

        edit_menu.addAction(
            self.cut_action
        )

        self.copy_action = QAction(
            self.tr("コピー"),
            self,
        )

        self.copy_action.setShortcut(
            QKeySequence("Ctrl+C")
        )

        self.copy_action.triggered.connect(
            self.copy_selected_rects
        )

        edit_menu.addAction(
            self.copy_action
        )

        edit_menu.addSeparator()

        self.paste_selected_pages_action = QAction(
            self.tr(
                "選択した画像へ貼り付け"
            ),
            self,
        )

        self.paste_selected_pages_action.triggered.connect(
            self.paste_copied_rects_to_selected_pages
        )

        edit_menu.addAction(
            self.paste_selected_pages_action
        )

        self.paste_all_pages_action = QAction(
            self.tr(
                "すべての画像へ貼り付け"
            ),
            self,
        )

        self.paste_all_pages_action.triggered.connect(
            self.paste_copied_rects_to_all_pages
        )

        edit_menu.addAction(
            self.paste_all_pages_action
        )

        # 編集メニューを開く直前に、
        # 貼り付け可能な状態か再判定する
        edit_menu.aboutToShow.connect(
            self.update_edit_menu_state
        )

        quick_start_action = QAction(
            self.tr("クイックスタート"),
            self,
        )

        quick_start_action.triggered.connect(
            self.show_quick_start
        )

        help_menu.addAction(
            quick_start_action
        )

        beta_detection_action = QAction(
            self.tr("自動検出（β版）について"),
            self,
        )

        beta_detection_action.triggered.connect(
            self.show_beta_detection_info
        )

        help_menu.addAction(
            beta_detection_action
        )

        help_menu.addSeparator()

        about_action = QAction(
            self.tr("AlbumCrop Studioについて"),
            self,
        )

        about_action.triggered.connect(
            self.show_about_dialog
        )

        help_menu.addAction(
            about_action
        )

        file_menu.addAction(
            self.open_action
        )

        file_menu.addAction(
            self.load_project_action
        )

        file_menu.addSeparator()

        self.multi_page_overview_action = QAction(
            self.tr("最大5枚を一覧表示"),
            self,
        )

        self.multi_page_overview_action.triggered.connect(
            self.show_multi_page_overview
        )

        # 中央画面に複数枚表示を統合したため、
        # 旧・別ウィンドウ方式はメニューから外す
        # file_menu.addAction(
        #     self.multi_page_overview_action
        # )

        file_menu.addSeparator()

        file_menu.addAction(
            self.save_action
        )

        file_menu.addAction(
            self.save_as_action
        )

        file_menu.addSeparator()

        file_menu.addAction(
            self.settings_action
        )

        file_menu.addSeparator()

        file_menu.addAction(
            self.exit_action
        )      

        self.prev_button = QPushButton(
            self.tr("◀ 前へ")
        )
        self.prev_button.setMinimumHeight(40)
        self.prev_button.clicked.connect(self.show_previous_page)

        self.page_label = QLabel("0 / 0")
        self.page_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.next_button = QPushButton(
            self.tr("次へ ▶")
        )
        self.next_button.setMinimumHeight(40)
        self.next_button.clicked.connect(self.show_next_page)

        # ページ移動操作をキャンバス直下へ配置
        self.page_label.setMinimumWidth(70)

        zoom_layout.insertWidget(
            0,
            self.next_button,
        )

        zoom_layout.insertWidget(
            0,
            self.page_label,
        )

        zoom_layout.insertWidget(
            0,
            self.prev_button,
        )

        zoom_layout.insertSpacing(
            3,
            16,
        )

        self.detect_button = QPushButton(
            self.tr("写真を自動検出（β版）")
        )
        self.detect_button.setMinimumHeight(40)
        self.detect_button.clicked.connect(
            self.detect_photos
        )

        self.manual_count_label = QLabel(
            self.tr("枠数")
        )

        self.manual_count_spin = QSpinBox()
        self.manual_count_spin.setRange(1, 100)
        self.manual_count_spin.setValue(4)
        self.manual_count_spin.setMinimumHeight(40)

        self.generate_rects_button = QPushButton(
            self.tr("枠を自動配置")
        )
        self.generate_rects_button.setMinimumHeight(40)
        self.generate_rects_button.clicked.connect(
            self.generate_manual_rects
        )

        self.mosaic_create_button = QPushButton(
            self.tr("モザイク枠")
        )

        self.mosaic_create_button.setMinimumHeight(
            40
        )

        self.mosaic_create_button.setCheckable(
            True
        )

        self.mosaic_create_button.toggled.connect(
            self.toggle_mosaic_create_mode
        )

        self.preview_area.mosaic_create_finished.connect(
            lambda:
            self.mosaic_create_button.setChecked(
                False
            )
        )

        self.mosaic_create_button.setToolTip(
            self.tr(
                "個人情報などを隠すためのモザイク範囲を作成します"
            )
        )

        self.composite_create_button = QPushButton(
            self.tr("枠をグループ化")
        )

        self.composite_create_button.setMinimumHeight(
            40
        )

        self.composite_create_button.clicked.connect(
            self.group_selected_rects_from_button
        )

        self.composite_create_button.setToolTip(
            self.tr(
                "選択した複数の枠を1つのグループにします"
            )
        )

        self.composite_ungroup_button = QPushButton(
            self.tr("グループ解除")
        )

        self.composite_ungroup_button.setMinimumHeight(
            40
        )

        self.composite_ungroup_button.clicked.connect(
            self.ungroup_selected_rect_from_button
        )

        self.composite_ungroup_button.setToolTip(
            self.tr(
                "選択したグループ枠を解除します"
            )
        )

        self.composite_member_edit_button = QPushButton(
            self.tr("グループ枠を編集")
        )

        self.composite_member_edit_button.setMinimumHeight(
            40
        )

        self.composite_member_edit_button.setCheckable(
            True
        )

        self.composite_member_edit_button.toggled.connect(
            self.toggle_composite_member_edit_mode
        )

        self.composite_member_edit_button.setToolTip(
            self.tr(
                "グループ枠を構成する領域を個別に編集します"
            )
        )

        self.load_project_button = QPushButton(
            self.tr("作業を開く")
        )
        self.load_project_button.setMinimumHeight(40)
        self.load_project_button.clicked.connect(
            self.load_project
        )

        self.save_project_button = QPushButton(
            self.tr("作業を保存")
        )
        self.save_project_button.setMinimumHeight(40)
        self.save_project_button.clicked.connect(
            self.save_project_overwrite
        )

        self.save_project_as_button = QPushButton(
            self.tr("名前を付けて保存")
        )
        self.save_project_as_button.setMinimumHeight(40)
        self.save_project_as_button.clicked.connect(
            self.save_project
        )

        self.save_button = QPushButton(
            self.tr("切り抜き")
        )
        self.save_button.setMinimumHeight(40)

        self.save_button.setStyleSheet("""
            QPushButton {
                font-weight: 600;
                padding-left: 18px;
                padding-right: 18px;
                background-color: #2f80ed;
                color: white;
                border: 1px solid #2f80ed;
                border-radius: 4px;
            }

            QPushButton:hover {
                background-color: #246fce;
            }

            QPushButton:pressed {
                background-color: #1f5faf;
            }

            QPushButton:disabled {
                background-color: #a9bfdc;
                border-color: #a9bfdc;
                color: #f5f5f5;
            }
        """)

        self.save_button.clicked.connect(
            self.save_crops
        )

        self.export_pause_button = QPushButton(
            self.tr("一時停止")
        )

        self.export_pause_button.setMinimumHeight(
            40
        )

        self.export_pause_button.setEnabled(
            False
        )

        self.export_pause_button.clicked.connect(
            self.toggle_export_pause
        )

        self.export_pause_button.setToolTip(
            self.tr(
                "書き出しを一時停止または再開します"
            )
        )

        self.export_stop_button = QPushButton(
            self.tr("停止")
        )

        self.export_stop_button.setMinimumHeight(
            40
        )

        self.export_stop_button.setStyleSheet("""
            QPushButton {
                font-weight: 600;
                padding-left: 16px;
                padding-right: 16px;
                background-color: #b83a3a;
                color: white;
                border: 1px solid #b83a3a;
                border-radius: 4px;
            }

            QPushButton:hover {
                background-color: #cf4a4a;
                border-color: #cf4a4a;
            }

            QPushButton:pressed {
                background-color: #922f2f;
                border-color: #922f2f;
            }

            QPushButton:disabled {
                background-color: #555555;
                border-color: #666666;
                color: #aaaaaa;
            }
        """)

        self.export_stop_button.setEnabled(
            False
        )

        self.export_stop_button.clicked.connect(
            self.request_export_stop
        )

        self.export_stop_button.setToolTip(
            self.tr(
                "現在の書き出しを安全に停止します"
            )
        )

        self.open_button.setToolTip(
            self.tr(
                "画像またはPDFを開きます"
            )
        )

        self.prev_button.setToolTip(
            self.tr(
                "前のページを表示します"
            )
        )

        self.next_button.setToolTip(
            self.tr(
                "次のページを表示します"
            )
        )

        self.detect_button.setToolTip(
            self.tr(
                "自動検出機能は現在β版です。\n"
                "画像によっては検出漏れや誤検出が発生します。\n"
                "検出結果を確認し、必要に応じて"
                "切り抜き枠を手動で修正してください。"
            )
        )

        self.manual_count_spin.setToolTip(
            self.tr(
                "生成する写真枠の数を指定します"
            )
        )

        self.generate_rects_button.setToolTip(
            self.tr(
                "指定した数の切り抜き枠を"
                "画像上へ均等に配置します"
            )
        )

        self.load_project_button.setToolTip(
            self.tr(
                "保存済みのプロジェクトを開きます"
            )
        )

        self.save_project_button.setToolTip(
            self.tr(
                "現在のプロジェクトへ上書き保存します"
            )
        )

        self.save_project_as_button.setToolTip(
            self.tr(
                "名前を付けてプロジェクトを保存します"
            )
        )

        self.save_button.setToolTip(
            self.tr(
                "切り抜いた画像を書き出します"
            )
        )

        self.zoom_out_button.setToolTip(
            self.tr(
                "表示を縮小します"
            )
        )

        self.zoom_in_button.setToolTip(
            self.tr(
                "表示を拡大します"
            )
        )

        self.fit_button.setToolTip(
            self.tr(
                "画像全体が見える表示へ戻します"
            )
        )

        self.delete_page_button.setToolTip(
            self.tr(
                "選択したページを削除します"
            )
        )

        self.dpi_preset_combo.setToolTip(
            self.tr(
                "よく使う解像度を一覧から選びます"
            )
        )

        self.dpi_spin.setToolTip(
            self.tr(
                "書き出す画像の解像度を指定します"
            )
        )

        self.margin_spin.setToolTip(
            self.tr(
                "切り抜く写真の周囲に追加する余白を指定します"
            )
        )

        # ファイル操作
        file_group = QGroupBox(
            self.tr("ファイル")
        )
        file_layout = QHBoxLayout()

        file_layout.setContentsMargins(
            8, 8, 8, 8
        )
        file_layout.setSpacing(6)

        file_layout.addWidget(self.open_button)
        file_layout.addWidget(self.load_project_button)
        file_layout.addWidget(self.save_project_button)
        file_layout.addWidget(self.save_project_as_button)

        file_group.setLayout(file_layout)


        # 切り抜き編集
        self.edit_group = QGroupBox(
            self.tr("切り抜き編集")
        )

        self.edit_layout = QGridLayout()

        self.edit_layout.setContentsMargins(
            8, 8, 8, 8
        )

        self.edit_layout.setHorizontalSpacing(
            6
        )

        self.edit_layout.setVerticalSpacing(
            6
        )

        # ---------------------------------
        # 編集操作の視覚的な区切り
        #
        # wide表示では、
        # 機能グループごとに縦線を表示する。
        #
        # compact表示では上下2段に分かれるため、
        # 区切り線は非表示にする。
        # ---------------------------------
        self.edit_separator_1 = QWidget()
        self.edit_separator_2 = QWidget()
        self.edit_separator_3 = QWidget()

        for separator in (
            self.edit_separator_1,
            self.edit_separator_2,
            self.edit_separator_3,
        ):
            separator.setFixedWidth(
                1
            )

            separator.setStyleSheet(
                """
                QWidget {
                    background-color: #555555;
                }
                """
            )

        # ---------------------------------
        # 枠数
        # レスポンシブ再配置しやすいよう
        # QWidgetとしてまとめて保持する
        # ---------------------------------
        self.count_widget = QWidget()

        count_layout = QHBoxLayout(
            self.count_widget
        )

        count_layout.setContentsMargins(
            0, 0, 0, 0
        )

        count_layout.setSpacing(
            4
        )

        count_layout.addWidget(
            self.manual_count_label
        )

        self.manual_count_spin.setFixedWidth(
            90
        )

        count_layout.addWidget(
            self.manual_count_spin
        )

        # ---------------------------------
        # 縦横比
        # ---------------------------------
        self.aspect_ratio_label = QLabel(
            self.tr("縦横比")
        )

        self.aspect_ratio_combo = QComboBox()

        self.aspect_ratio_combo.addItem(
            self.tr("自由"),
            "free",
        )

        self.aspect_ratio_combo.addItem(
            self.tr("現在の比率"),
            "current",
        )

        self.aspect_ratio_combo.addItem(
            "16:9",
            "16:9",
        )

        self.aspect_ratio_combo.addItem(
            "9:16",
            "9:16",
        )

        self.aspect_ratio_combo.addItem(
            "4:3",
            "4:3",
        )

        self.aspect_ratio_combo.addItem(
            "3:2",
            "3:2",
        )

        self.aspect_ratio_combo.addItem(
            "1:1",
            "1:1",
        )

        self.aspect_ratio_combo.setMinimumWidth(
            110
        )

        self.aspect_ratio_combo.setToolTip(
            self.tr(
                "枠をリサイズするときの縦横比を選びます"
            )
        )

        self.aspect_ratio_widget = QWidget()

        aspect_ratio_layout = QHBoxLayout(
            self.aspect_ratio_widget
        )

        aspect_ratio_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        aspect_ratio_layout.setSpacing(
            4
        )

        aspect_ratio_layout.addWidget(
            self.aspect_ratio_label
        )

        aspect_ratio_layout.addWidget(
            self.aspect_ratio_combo
        )

        self.aspect_ratio_combo.currentIndexChanged.connect(
            self.apply_aspect_ratio_mode
        )

        self.preview_area.selected_rect_changed.connect(
            self.sync_aspect_ratio_to_selected_rect
        )

        self.preview_area.selected_rect_changed.connect(
            self.sync_crop_preview_to_selected_rect
        )

        # 現在の表示状態
        self.edit_layout_mode = None

        self.edit_group.setLayout(
            self.edit_layout
        )

        # 起動直後はいったん2段で安全側に配置
        self.apply_edit_layout_mode(
            "compact"
        )

        # 出力
        export_group = QGroupBox(
            self.tr("出力")
        )
        export_layout = QHBoxLayout()

        export_layout.setContentsMargins(
            8, 8, 8, 8
        )
        export_layout.setSpacing(6)

        export_layout.addWidget(
            self.save_button
        )

        export_layout.addWidget(
            self.export_pause_button
        )

        export_layout.addWidget(
            self.export_stop_button
        )

        export_group.setLayout(export_layout)


        # グループ全体
        self.controls_layout = QHBoxLayout()
        self.controls_layout.setSpacing(10)
        self.controls_layout.setContentsMargins(
            0, 0, 0, 0
        )

        self.controls_layout.addWidget(
            file_group,
            2,
        )

        self.controls_layout.addWidget(
            self.edit_group,
            7,
        )

        self.controls_layout.addWidget(
            export_group,
            1,
        )

        main_layout.addLayout(
            self.controls_layout
        )

        self.status_label = QLabel(
            self.tr("枠数: 0")
        )
        self.status_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft
            | Qt.AlignmentFlag.AlignVCenter
        )

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self.progress_bar.setMaximumWidth(260)

        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(
            4, 0, 4, 0
        )
        status_layout.setSpacing(12)

        status_layout.addWidget(
            self.status_label
        )

        status_layout.addWidget(
            self.progress_bar
        )

        self.export_queue_label = QLabel(
            self.tr("書き出し待機: 0件")
        )

        self.export_queue_label.setVisible(
            False
        )

        status_layout.addWidget(
            self.export_queue_label
        )

        status_layout.addStretch()

        main_layout.addLayout(
            status_layout
        )

        self.apply_page_list_display_mode()

        # ---------------------------------
        # 起動直後の空状態
        #
        # 画像またはPDFが読み込まれるまでは、
        # 画像を必要とする編集・書き出し操作を
        # 無効にしておく。
        # ---------------------------------
        self.edit_group.setEnabled(
            False
        )

        self.save_button.setEnabled(
            False
        )

        self.save_project_button.setEnabled(
            False
        )

        self.save_project_as_button.setEnabled(
            False
        )

        self.save_action.setEnabled(
            False
        )

        self.save_as_action.setEnabled(
            False
        )

        self.zoom_out_button.setEnabled(
            False
        )

        self.zoom_in_button.setEnabled(
            False
        )

        self.fit_button.setEnabled(
            False
        )

        self.export_all_on_button.setEnabled(
            False
        )

        self.export_all_off_button.setEnabled(
            False
        )

        # 起動直後のページ移動状態を反映
        self.update_page_label()

    def update_export_progress(
        self,
        value,
        saved_count,
        total_crops,
    ):
        self.progress_bar.setValue(
            value
        )

        self.status_label.setText(
            self.tr(
                "✂️ 切り抜き中: "
                "{saved} / {total}枚"
            ).format(
                saved=saved_count,
                total=total_crops,
            )
        )

        QApplication.processEvents()

    def export_stopped(
        self,
        saved_count,
    ):
        print(
            f"{saved_count}枚の保存後に"
            "書き出しを停止しました"
        )

        self.status_label.setText(
            self.tr(
                "⏹️ {count}枚で書き出しを停止しました"
            ).format(
                count=saved_count
            )
        )

        self.progress_bar.setVisible(
            False
        )

        self.save_button.setEnabled(
            True
        )

        self.save_button.setText(
            self.tr("切り抜き")
        )

        self.export_stop_button.setText(
            self.tr("停止")
        )

        self.export_stop_button.setEnabled(
            False
        )

        self.export_paused = False

        self.export_pause_button.setText(
            self.tr("一時停止")
        )

        self.export_pause_button.setEnabled(
            False
        )

        self.export_running = False

    def export_finished(self, saved_count):
        self.progress_bar.setValue(100)

        print(
            f"{saved_count}枚の写真を保存しました"
        )

        self.status_label.setText(
            self.tr(
                "✅ {count}枚切り抜き完了"
            ).format(
                count=saved_count
            )
        )

        # ---------------------------------
        # 現在ページの枠と回転角度を維持
        # ---------------------------------
        if (
            self.current_page_index >= 0
            and self.current_page_index
            < len(self.image_paths)
        ):
            saved_rects = self.page_rects.get(
                self.current_page_index,
                [],
            )

            saved_group_ids = (
                self.page_group_ids.get(
                    self.current_page_index,
                    [],
                )
            )


            saved_angles = self.page_angles.get(
                self.current_page_index,
                [],
            )

            # 保存済みデータと表示用データを独立させる
            import copy

            self.preview_area.set_rects(
                copy.deepcopy(saved_rects),
                group_ids=saved_group_ids,
            )

            self.preview_area.rect_angles = list(
                saved_angles
            )



            while len(
                self.preview_area.rect_angles
            ) < len(
                self.preview_area.rects
            ):
                self.preview_area.rect_angles.append(
                    0.0
                )

            if len(
                self.preview_area.rect_angles
            ) > len(
                self.preview_area.rects
            ):
                self.preview_area.rect_angles = (
                    self.preview_area.rect_angles[
                        :len(self.preview_area.rects)
                    ]
                )

            self.detected_rects = list(
                saved_rects
            )

            self.restore_current_page_aspect_modes()

            self.preview_area.update()
            self.update_crop_preview()

        self.progress_bar.setVisible(False)
        self.save_button.setEnabled(True)

        self.save_button.setText(
            self.tr("切り抜き")
        )

        self.export_stop_button.setText(
            self.tr("停止")
        )

        self.export_stop_button.setEnabled(
            False
        )

        self.export_running = False

    def export_failed(self, error_message):
        print(
            f"画像の書き出しに失敗しました: "
            f"{error_message}"
        )

        self.status_label.setText(
            self.tr(
                "❌ 切り抜き保存に失敗しました"
            )
        )

        self.progress_bar.setVisible(False)
        self.save_button.setEnabled(True)

        self.save_button.setText(
            self.tr("切り抜き")
        )

        self.export_stop_button.setText(
            self.tr("停止")
        )

        self.export_stop_button.setEnabled(
            False
        )

        self.export_running = False

        QMessageBox.critical(
            self,
            self.tr(
                "書き出しエラー"
            ),
            self.tr(
                "画像の書き出し中に"
                "エラーが発生しました。\n\n"
                "{error}"
            ).format(
                error=error_message
            ),
        )

    def export_thread_finished(self):
        self.export_worker = None
        self.export_thread = None

    def set_detection_controls_enabled(
        self,
        enabled,
    ):
        self.detect_button.setEnabled(
            enabled
        )

        self.detect_button.setText(
            self.tr("写真を自動検出（β版）")
            if enabled
            else self.tr("検出中…")
        )

        self.open_button.setEnabled(
            enabled
        )

        self.open_action.setEnabled(
            enabled
        )

        self.load_project_button.setEnabled(
            enabled
        )

        self.load_project_action.setEnabled(
            enabled
        )

        self.prev_button.setEnabled(
            enabled
        )

        self.next_button.setEnabled(
            enabled
        )

        self.page_list.setEnabled(
            enabled
        )

        self.manual_count_spin.setEnabled(
            enabled
        )

        self.generate_rects_button.setEnabled(
            enabled
        )

        if enabled:
            self.update_page_label()

    def detection_finished(
        self,
        rects,
    ):
        detected_rects = [
            tuple(rect)
            for rect in rects
        ]

        # 通常の0～100表示へ戻す
        self.progress_bar.setRange(
            0,
            100,
        )

        self.progress_bar.setValue(
            100
        )

        self.progress_bar.setVisible(
            False
        )

        self.set_detection_controls_enabled(
            True
        )

        self.detection_running = False

        if (
            self.detection_image_path
            != self.current_image_path
        ):
            self.status_label.setText(
                self.tr(
                    "検出対象の画像が変更されたため、"
                    "結果を反映しませんでした"
                )
            )
            return

        if not detected_rects:
            if self.preview_area.rects:
                self.status_label.setText(
                    self.tr(
                        "写真を検出できなかったため、"
                        "既存の切り抜き枠を保持しました"
                    )
                )
            else:
                self.update_current_rect_count_status()

            return


        self.detected_rects = (
            detected_rects
        )

        # 自動検出結果と画面編集用データの参照共有を防ぐ
        import copy

        self.preview_area.set_rects(
            copy.deepcopy(detected_rects)
        )

        self.preview_area.rect_angles = [
            0.0
            for _ in detected_rects
        ]


        self.preview_area.rect_aspect_modes = [
            "free"
            for _ in detected_rects
        ]

        self.save_current_page_rects()
        self.update_crop_preview()

        self.update_current_rect_count_status()

        self.preview_area.update()

    def detection_failed(
        self,
        error_message,
    ):
        print(
            "写真の自動検出に失敗しました: "
            f"{error_message}"
        )

        # 通常の0～100表示へ戻す
        self.progress_bar.setRange(
            0,
            100,
        )

        self.progress_bar.setValue(
            0
        )

        self.progress_bar.setVisible(
            False
        )

        self.set_detection_controls_enabled(
            True
        )

        self.detection_running = False

        self.status_label.setText(
            self.tr(
                "❌ 写真の自動検出に失敗しました"
            )
        )

        QMessageBox.critical(
            self,
            self.tr(
                "自動検出エラー"
            ),
            self.tr(
                "写真の自動検出中に"
                "エラーが発生しました。\n\n"
                "画像を読み込めなかったか、"
                "写真の検出処理を完了できなかった"
                "可能性があります。"
            ),
        )

    def detection_thread_finished(self):
        self.detection_worker = None
        self.detection_thread = None
        self.detection_image_path = None

    def mark_project_modified(self, *args):
        self.project_modified = True

    def sync_aspect_ratio_to_selected_rect(
        self,
        rect_index,
    ):
        if (
            rect_index < 0
            or rect_index
            >= len(self.preview_area.rects)
        ):
            return

        selected_mode = "free"

        if (
            rect_index
            < len(
                self.preview_area.rect_aspect_modes
            )
        ):
            selected_mode = str(
                self.preview_area.rect_aspect_modes[
                    rect_index
                ]
            )

        valid_modes = {
            "free",
            "current",
            "16:9",
            "9:16",
            "4:3",
            "3:2",
            "1:1",
        }

        if selected_mode not in valid_modes:
            selected_mode = "free"

        combo_index = (
            self.aspect_ratio_combo.findData(
                selected_mode
            )
        )

        if combo_index < 0:
            return

        self.aspect_ratio_combo.setCurrentIndex(
            combo_index
        )

    def apply_aspect_ratio_mode(
        self,
        index,
    ):
        mode = self.aspect_ratio_combo.itemData(
            index
        )

        if mode is None:
            mode = "free"

        self.preview_area.aspect_ratio_mode = str(
            mode
        )

    def apply_dpi_preset(self, text):
        if text == self.tr("プリセット"):
            return

        self.dpi_spin.setValue(int(text))

    def update_dpi_preset(self, value):
        text = str(value)

        index = self.dpi_preset_combo.findText(text)

        if index >= 0:
            self.dpi_preset_combo.setCurrentIndex(index)
        else:
            self.dpi_preset_combo.setCurrentIndex(0)

    def update_zoom_label(self):
        zoom_percent = int(
            round(self.preview_area.zoom_factor * 100)
        )

        self.zoom_label.setText(
            f"{zoom_percent}%"
        )

    def on_zoom_changed(self, zoom_factor):
        zoom_percent = int(
            round(zoom_factor * 100)
        )

        self.zoom_label.setText(
            f"{zoom_percent}%"
        )

    def clear_pdf_cache(self):
        if not self.pdf_temp_dir.exists():
            return

        for file in self.pdf_temp_dir.glob("*.png"):
            try:
                file.unlink()
            except Exception as e:
                print(
                    f"キャッシュ削除失敗: {e}"
                )

    def show_free_page_limit_message(self):
        max_pages = get_max_pages()

        if max_pages is None:
            return

        QMessageBox.information(
            self,
            self.tr(
                "Free版のページ数制限"
            ),
            self.tr(
                "AlbumCrop Studio Freeでは、"
                "一度に読み込めるのは"
                "最大{max_pages}ページまでです。\n\n"
                "上限を超えるページは"
                "読み込みませんでした。"
            ).format(
                max_pages=max_pages
            ),
        )

    def start_pdf_conversion(
        self,
        pdf_path,
        max_pages=None,
    ):
        if self.pdf_conversion_running:
            self.pending_pdf_paths.append(
                (
                    str(pdf_path),
                    max_pages,
                )
            )
            return

        self.pdf_conversion_running = True

        self.status_label.setText(
            self.tr(
                "📄 PDFを画像へ変換中..."
            )
        )

        self.pdf_process_stdout_buffer = ""

        self.pdf_process = QProcess(
            self
        )

        self.pdf_process.setProcessChannelMode(
            QProcess.ProcessChannelMode.SeparateChannels
        )

        self.pdf_process.readyReadStandardOutput.connect(
            self.read_pdf_process_output
        )

        self.pdf_process.readyReadStandardError.connect(
            self.read_pdf_process_error
        )

        self.pdf_process.finished.connect(
            self.pdf_process_finished
        )

        process_max_pages = (
            -1
            if max_pages is None
            else int(max_pages)
        )

        # ---------------------------------
        # PDF変換プロセスの起動方法
        #
        # 開発環境:
        #   python.exe
        #   pdf_conversion_process.py
        #
        # PyInstaller配布版:
        #   AlbumCropStudio.exe
        #   --pdf-worker
        #
        # 配布版では sys.executable が
        # AlbumCropStudio.exe 自身になるため、
        # 専用Workerモードで起動する。
        # ---------------------------------
        if getattr(
            sys,
            "frozen",
            False,
        ):
            arguments = [
                "--pdf-worker",
                "--pdf",
                str(pdf_path),
                "--output-dir",
                str(self.pdf_temp_dir),
                "--max-pages",
                str(process_max_pages),
            ]

        else:
            process_script = (
                Path(__file__).resolve().parent
                / "pdf_conversion_process.py"
            )

            arguments = [
                str(process_script),
                "--pdf",
                str(pdf_path),
                "--output-dir",
                str(self.pdf_temp_dir),
                "--max-pages",
                str(process_max_pages),
            ]

        self.pdf_process.start(
            sys.executable,
            arguments,
        )

    def read_pdf_process_output(
        self,
    ):
        if self.pdf_process is None:
            return

        data = (
            self.pdf_process
            .readAllStandardOutput()
            .data()
        )

        text = data.decode(
            "utf-8",
            errors="replace",
        )

        self.pdf_process_stdout_buffer += (
            text
        )

        while "\n" in self.pdf_process_stdout_buffer:
            (
                line,
                self.pdf_process_stdout_buffer,
            ) = (
                self.pdf_process_stdout_buffer.split(
                    "\n",
                    1,
                )
            )

            line = line.strip()

            if not line:
                continue

            try:
                message = json.loads(
                    line
                )

            except json.JSONDecodeError:
                print(
                    "PDF process unknown output:",
                    line,
                    flush=True,
                )
                continue

            message_type = message.get(
                "type"
            )

            if message_type == "page_ready":
                page_path = message.get(
                    "path"
                )

                if page_path:
                    self.pdf_page_ready(
                        page_path
                    )

            elif message_type == "progress":
                self.pdf_conversion_progress(
                    message.get(
                        "current",
                        0,
                    ),
                    message.get(
                        "total",
                        0,
                    ),
                )

            elif message_type == "finished":
                self.pdf_conversion_finished(
                    message.get(
                        "paths",
                        [],
                    ),
                    bool(
                        message.get(
                            "was_limited",
                            False,
                        )
                    ),
                )

            elif message_type == "failed":
                self.pdf_conversion_failed(
                    message.get(
                        "message",
                        self.tr(
                            "不明なエラー"
                        ),
                    )
                )

    def read_pdf_process_error(
        self,
    ):
        if self.pdf_process is None:
            return

        data = (
            self.pdf_process
            .readAllStandardError()
            .data()
        )

        error_text = data.decode(
            "utf-8",
            errors="replace",
        ).strip()

        if error_text:
            print(
                "PDF PROCESS STDERR:",
                error_text,
                flush=True,
            )

    def pdf_page_ready(
        self,
        page_path,
    ):
        # ---------------------------------
        # PDF全体の変換完了を待たず、
        # 完成したページを1ページずつ
        # AlbumCrop Studioへ追加する。
        #
        # add_images() 内から
        # サムネイル生成も開始される。
        # ---------------------------------
        self.add_images(
            [
                str(page_path),
            ]
        )

    def pdf_conversion_progress(
        self,
        current_page,
        total_pages,
    ):
        self.status_label.setText(
            self.tr(
                "📄 PDFを画像へ変換中..."
            )
            + " "
            + f"{current_page} / {total_pages}"
        )

    def pdf_conversion_finished(
        self,
        converted_paths,
        was_limited,
    ):
        print(
            "=" * 60,
            flush=True,
        )

        print(
            "PDF CONVERSION FINISHED",
            flush=True,
        )

        print(
            f"converted pages: "
            f"{len(converted_paths)}",
            flush=True,
        )

        # ---------------------------------
        # 各ページは page_ready を受信した時点で
        # すでに add_images() 済み。
        #
        # ここでは再追加しない。
        # ---------------------------------

        if was_limited:
            self.current_pdf_limit_was_reached = True

        print(
            "=" * 60,
            flush=True,
        )

    def pdf_conversion_failed(
        self,
        error_message,
    ):
        print(
            f"PDF変換エラー: {error_message}"
        )

        QMessageBox.critical(
            self,
            self.tr(
                "PDF読み込みエラー"
            ),
            self.tr(
                "PDFを画像へ変換できませんでした。\n\n"
                "ファイルが破損しているか、"
                "対応していないPDF形式の"
                "可能性があります。"
            ),
        )

    def pdf_process_finished(
        self,
        exit_code,
        exit_status,
    ):
        process = self.pdf_process

        self.pdf_conversion_running = False
        self.pdf_process = None
        self.pdf_process_stdout_buffer = ""

        if process is not None:
            process.deleteLater()

        print(
            "PDF PROCESS EXIT:",
            exit_code,
            exit_status,
            flush=True,
        )

        # 次のPDFがある場合は、
        # サムネイルをまだ開始しない
        if self.pending_pdf_paths:
            (
                next_pdf_path,
                next_max_pages,
            ) = self.pending_pdf_paths.pop(
                0
            )

            self.start_pdf_conversion(
                next_pdf_path,
                max_pages=next_max_pages,
            )

            return

        # ---------------------------------
        # PDF変換完了時点で
        # サムネイル待機キューが残っていれば、
        # 引き続きバックグラウンドで処理する
        # ---------------------------------
        if self.thumbnail_pending_paths:
            pending_paths = list(
                self.thumbnail_pending_paths
            )

            self.thumbnail_pending_paths.clear()

            self.start_thumbnail_generation(
                pending_paths
            )

        if self.current_pdf_limit_was_reached:
            self.current_pdf_limit_was_reached = False

            self.show_free_page_limit_message()

        self.status_label.setText(
            ""
        )

    def open_image(self):
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            self.tr(
                "画像またはPDFを開く"
            ),
            "",
            self.tr(
                "対応ファイル "
                "(*.jpg *.jpeg *.png *.tif *.tiff *.pdf);;"
                "画像ファイル "
                "(*.jpg *.jpeg *.png *.tif *.tiff);;"
                "PDFファイル (*.pdf)"
            ),
        )

        if not file_paths:
            return

        image_file_paths = []
        pdf_file_paths = []

        max_pages = get_max_pages()

        available_slots = None

        if max_pages is not None:
            available_slots = max(
                0,
                max_pages - len(
                    self.image_paths
                ),
            )

        for file_path in file_paths:
            suffix = Path(
                file_path
            ).suffix.lower()

            if suffix == ".pdf":
                pdf_file_paths.append(
                    file_path
                )
                continue

            if file_path in self.image_paths:
                continue

            if file_path in image_file_paths:
                continue

            image_file_paths.append(
                file_path
            )

        if image_file_paths:
            self.add_images(
                image_file_paths
            )

        if not pdf_file_paths:
            return

        remaining_slots = None

        if max_pages is not None:
            remaining_slots = max(
                0,
                max_pages - len(
                    self.image_paths
                ),
            )

            if remaining_slots <= 0:
                self.show_free_page_limit_message()
                return

        for pdf_path in pdf_file_paths:
            self.start_pdf_conversion(
                pdf_path,
                max_pages=remaining_slots,
            )

    def add_images(self, file_paths):
        if not file_paths:
            return

        if self.image_paths:
            self.save_current_page_rects()

        was_empty = len(self.image_paths) == 0

        # ---------------------------------
        # Free版のページ数制限
        # ---------------------------------
        max_pages = get_max_pages()

        available_slots = None

        if max_pages is not None:
            available_slots = max(
                0,
                max_pages - len(self.image_paths),
            )

            if available_slots <= 0:
                QMessageBox.information(
                    self,
                    self.tr(
                        "Free版のページ数制限"
                    ),
                    self.tr(
                        "AlbumCrop Studio Freeでは、"
                        "一度に読み込めるのは"
                        "最大{max_pages}ページまでです。\n\n"
                        "追加するには、現在のページを"
                        "削除してから読み込んでください。"
                    ).format(
                        max_pages=max_pages
                    ),
                )
                return

        new_file_paths = []
        skipped_by_limit = 0

        # ---------------------------------
        # まずファイル情報だけ登録する
        # ---------------------------------
        for file_path in file_paths:
            if file_path in self.image_paths:
                continue

            if (
                available_slots is not None
                and len(new_file_paths)
                >= available_slots
            ):
                skipped_by_limit += 1
                continue

            # 実際に画像を追加する場合のみ、
            # 古い複数枚表示キャンバスを無効化する
            if not new_file_paths:
                self.set_central_view_mode("single")

                self.multi_page_overview.set_pages([])

            self.image_paths.append(
                file_path
            )

            self.page_export_enabled.append(
                True
            )

            new_file_paths.append(
                file_path
            )

        if (
            max_pages is not None
            and skipped_by_limit > 0
        ):
            QMessageBox.information(
                self,
                self.tr(
                    "Free版のページ数制限"
                ),
                self.tr(
                    "AlbumCrop Studio Freeでは、"
                    "一度に読み込めるのは"
                    "最大{max_pages}ページまでです。\n\n"
                    "{added_count}ページを追加し、"
                    "{skipped_count}ページは"
                    "読み込みませんでした。"
                ).format(
                    max_pages=max_pages,
                    added_count=len(
                        new_file_paths
                    ),
                    skipped_count=skipped_by_limit,
                ),
            )

        if was_empty and self.image_paths:
            self.current_page_index = 0

        # ---------------------------------
        # サムネイルを待たず、
        # ページ一覧の項目を先に追加する
        # ---------------------------------
        for file_path in new_file_paths:
            item_name = Path(
                file_path
            ).name

            item = QListWidgetItem(
                item_name
            )

            item.setData(
                Qt.ItemDataRole.UserRole,
                True,
            )

            # 新規読み込み時にページ固有IDを発行
            import uuid

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            item.setData(
                page_id_role,
                uuid.uuid4().hex,
            )

            self.page_list.addItem(
                item
            )

        # ---------------------------------
        # 最初のページはすぐ表示する
        # ---------------------------------
        if was_empty and self.image_paths:
            self.page_list.setCurrentRow(
                0
            )

            self.load_image(
                self.image_paths[
                    self.current_page_index
                ]
            )

        self.delete_page_button.setEnabled(
            len(self.image_paths) > 0
        )

        if new_file_paths:
            self.project_modified = True

        self.update_page_label()
        self.apply_page_list_display_mode()

        # ---------------------------------
        # サムネイル生成は
        # バックグラウンドで開始する
        # ---------------------------------
        if new_file_paths:
            self.start_thumbnail_generation(
                new_file_paths
            )

    def start_thumbnail_generation(
        self,
        file_paths,
    ):
        paths = [
            str(file_path)
            for file_path in file_paths
        ]

        if not paths:
            return

        # ---------------------------------
        # 診断用：
        # PDF変換中はサムネイル生成を待機させる
        # ---------------------------------
        if self.pdf_conversion_running:
            for file_path in paths:
                if file_path not in self.thumbnail_pending_paths:
                    self.thumbnail_pending_paths.append(file_path)
            return

        # ---------------------------------
        # PDF変換は現在QProcessによって
        # 別プロセスで実行しているため、
        # PDF変換中でもサムネイル生成を許可する。
        #
        # すでにThumbnailWorkerが動作中なら、
        # 新しいページは待機キューへ入れる。
        # ---------------------------------
        if self.thumbnail_running:
            for file_path in paths:
                if (
                    file_path
                    not in self.thumbnail_pending_paths
                ):
                    self.thumbnail_pending_paths.append(
                        file_path
                    )

            return

        self.thumbnail_running = True

        self.thumbnail_thread = QThread()

        self.thumbnail_worker = (
            ThumbnailWorker(
                paths
            )
        )

        self.thumbnail_worker.moveToThread(
            self.thumbnail_thread
        )

        self.thumbnail_thread.started.connect(
            self.thumbnail_worker.run
        )

        self.thumbnail_worker.thumbnail_ready.connect(
            self.apply_generated_thumbnail
        )

        self.thumbnail_worker.failed.connect(
            self.thumbnail_generation_failed
        )

        self.thumbnail_worker.finished.connect(
            self.thumbnail_thread.quit
        )

        self.thumbnail_worker.finished.connect(
            self.thumbnail_worker.deleteLater
        )

        self.thumbnail_thread.finished.connect(
            self.thumbnail_thread_finished
        )

        self.thumbnail_thread.finished.connect(
            self.thumbnail_thread.deleteLater
        )

        self.thumbnail_thread.start()

    def update_page_thumbnail_overlay(
        self,
        row,
    ):
        if (
            row < 0
            or row >= len(self.image_paths)
            or row >= self.page_list.count()
        ):
            return

        image_path = self.image_paths[
            row
        ]

        base_thumbnail = (
            self.page_thumbnail_base_pixmaps.get(
                image_path
            )
        )

        source_size = (
            self.page_source_sizes.get(
                image_path
            )
        )

        if (
            base_thumbnail is None
            or base_thumbnail.isNull()
            or source_size is None
            or len(source_size) < 2
        ):
            return

        source_width = float(
            source_size[0]
        )

        source_height = float(
            source_size[1]
        )

        if (
            source_width <= 0
            or source_height <= 0
        ):
            return

        thumbnail = base_thumbnail.copy()

        if row == self.current_page_index:
            rects = list(
                self.preview_area.rects
            )

            angles = list(
                self.preview_area.rect_angles
            )

        else:
            rects = list(
                self.page_rects.get(
                    row,
                    [],
                )
            )

            angles = list(
                self.page_angles.get(
                    row,
                    [],
                )
            )

        scale_x = (
            thumbnail.width()
            / source_width
        )

        scale_y = (
            thumbnail.height()
            / source_height
        )

        painter = QPainter(
            thumbnail
        )

        painter.setRenderHint(
            QPainter.RenderHint.Antialiasing,
            True,
        )

        for (
            rect_index,
            rect,
        ) in enumerate(
            rects
        ):
            if len(rect) < 4:
                continue

            (
                x,
                y,
                w,
                h,
            ) = rect

            angle = 0.0

            if rect_index < len(
                angles
            ):
                try:
                    angle = float(
                        angles[
                            rect_index
                        ]
                    )

                except (
                    TypeError,
                    ValueError,
                ):
                    angle = 0.0

            screen_x = (
                float(x)
                * scale_x
            )

            screen_y = (
                float(y)
                * scale_y
            )

            screen_w = (
                float(w)
                * scale_x
            )

            screen_h = (
                float(h)
                * scale_y
            )

            center_x = (
                screen_x
                + screen_w / 2
            )

            center_y = (
                screen_y
                + screen_h / 2
            )

            painter.save()

            painter.translate(
                center_x,
                center_y,
            )

            painter.rotate(
                angle
            )

            pen = QPen(
                QColor(
                    255,
                    40,
                    40,
                )
            )

            pen.setWidthF(
                1.5
            )

            painter.setPen(
                pen
            )

            painter.setBrush(
                Qt.BrushStyle.NoBrush
            )

            painter.drawRect(
                QRectF(
                    -screen_w / 2,
                    -screen_h / 2,
                    screen_w,
                    screen_h,
                )
            )

            painter.restore()

        painter.end()

        item = self.page_list.item(
            row
        )

        if item is None:
            return

        item.setIcon(
            QIcon(
                thumbnail
            )
        )

        self.page_list.viewport().update()

    def apply_generated_thumbnail(
        self,
        file_path,
        thumbnail_image,
        source_width,
        source_height,
    ):
        if (
            thumbnail_image is None
            or thumbnail_image.isNull()
        ):
            return

        try:
            row = self.image_paths.index(
                file_path
            )
        except ValueError:
            # Worker処理中にページが削除された場合
            return

        if (
            source_width > 0
            and source_height > 0
        ):
            self.page_source_sizes[
                file_path
            ] = (
                int(source_width),
                int(source_height),
            )

        item = self.page_list.item(
            row
        )

        if item is None:
            return

        thumbnail = QPixmap.fromImage(
            thumbnail_image
        )

        if thumbnail.isNull():
            return

        self.page_thumbnail_base_pixmaps[
            file_path
        ] = thumbnail.copy()

        self.update_page_thumbnail_overlay(
            row
        )

    def thumbnail_generation_failed(
        self,
        file_path,
        error_message,
    ):
        print(
            "サムネイルを作成できませんでした: "
            f"{file_path} / "
            f"{error_message}"
        )

    def thumbnail_thread_finished(
        self,
    ):
        self.thumbnail_running = False
        self.thumbnail_worker = None
        self.thumbnail_thread = None

        # ---------------------------------
        # Worker実行中に追加された画像があれば、
        # 待機分を次のWorkerで処理する
        # ---------------------------------
        if not self.thumbnail_pending_paths:
            return

        pending_paths = list(
            self.thumbnail_pending_paths
        )

        self.thumbnail_pending_paths.clear()

        self.start_thumbnail_generation(
            pending_paths
        )

    def dropEvent(self, event):
        if not event.mimeData().hasUrls():
            event.ignore()
            return

        image_file_paths = []
        pdf_file_paths = []

        max_pages = get_max_pages()

        for url in event.mimeData().urls():
            file_path = url.toLocalFile()

            if not file_path:
                continue

            suffix = Path(
                file_path
            ).suffix.lower()

            if suffix == ".pdf":
                pdf_file_paths.append(
                    file_path
                )
                continue

            if file_path in self.image_paths:
                continue

            if file_path in image_file_paths:
                continue

            image_file_paths.append(
                file_path
            )

        if image_file_paths:
            self.add_images(
                image_file_paths
            )

        remaining_slots = None

        if max_pages is not None:
            remaining_slots = max(
                0,
                max_pages
                - len(self.image_paths),
            )

            if (
                pdf_file_paths
                and remaining_slots <= 0
            ):
                self.show_free_page_limit_message()

                event.acceptProposedAction()
                return

        for pdf_path in pdf_file_paths:
            self.start_pdf_conversion(
                pdf_path,
                max_pages=remaining_slots,
            )

        if (
            image_file_paths
            or pdf_file_paths
        ):
            event.acceptProposedAction()
        else:
            event.ignore()

    def set_page_export_enabled(
        self,
        row,
        enabled,
    ):
        if (
            row < 0
            or row >= len(
                self.page_export_enabled
            )
        ):
            return

        self.page_export_enabled[
            row
        ] = bool(
            enabled
        )

        self.project_modified = True

        self.update_export_button_state()

    def set_all_page_export_enabled(
        self,
        enabled,
    ):
        enabled = bool(
            enabled
        )

        for row in range(
            len(self.page_export_enabled)
        ):
            self.page_export_enabled[
                row
            ] = enabled

            item = self.page_list.item(
                row
            )

            if item is not None:
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    enabled,
                )

        self.page_list.viewport().update()

        if self.page_export_enabled:
            self.project_modified = True

        self.update_export_button_state()

    def count_crop_units(
        self,
        rects,
        group_ids,
    ):
        if not rects:
            return 0

        independent_count = 0
        grouped_ids = set()

        for index in range(
            len(rects)
        ):
            group_id = None

            if index < len(group_ids):
                group_id = group_ids[
                    index
                ]

            if group_id is None:
                independent_count += 1
            else:
                grouped_ids.add(
                    group_id
                )

        return (
            independent_count
            + len(grouped_ids)
        )

    def update_export_button_state(
        self,
    ):
        if not self.image_paths:
            self.save_button.setEnabled(
                False
            )
            return

        checked_page_indexes = [
            page_index
            for page_index in range(
                len(self.image_paths)
            )
            if (
                page_index
                < len(
                    self.page_export_enabled
                )
                and self.page_export_enabled[
                    page_index
                ]
            )
        ]

        has_exportable_crop = False

        for page_index in checked_page_indexes:
            if (
                page_index
                == self.current_page_index
            ):
                rects = (
                    self.preview_area.rects
                )

                group_ids = (
                    self.preview_area.rect_group_ids
                )
            else:
                rects = self.page_rects.get(
                    page_index,
                    [],
                )

                group_ids = (
                    self.page_group_ids.get(
                        page_index,
                        [],
                    )
                )

            if (
                self.count_crop_units(
                    rects,
                    group_ids,
                )
                > 0
            ):
                has_exportable_crop = True
                break

        self.save_button.setEnabled(
            has_exportable_crop
        )

    def update_group_action_states(
        self,
        *args,
    ):
        selected_indexes = set(
            self.preview_area.selected_rects
        )

        if (
            not selected_indexes
            and 0 <= self.preview_area.selected_rect
            < len(self.preview_area.rects)
        ):
            selected_indexes.add(
                self.preview_area.selected_rect
            )

        valid_indexes = {
            index
            for index in selected_indexes
            if (
                0 <= index
                < len(self.preview_area.rects)
            )
        }

        selected_group_ids = {
            self.preview_area.rect_group_ids[index]
            for index in valid_indexes
            if (
                index
                < len(
                    self.preview_area.rect_group_ids
                )
                and self.preview_area.rect_group_ids[
                    index
                ]
                is not None
            )
        }

        has_independent_rect = any(
            (
                index
                >= len(
                    self.preview_area.rect_group_ids
                )
                or self.preview_area.rect_group_ids[
                    index
                ]
                is None
            )
            for index in valid_indexes
        )

        # 2個以上選択され、
        # 既存の同一グループだけではない場合に
        # グループ化できる
        can_group = (
            len(valid_indexes) >= 2
            and (
                has_independent_rect
                or len(selected_group_ids) >= 2
            )
        )

        selected_rect = (
            self.preview_area.selected_rect
        )

        selected_is_grouped = (
            0 <= selected_rect
            < len(
                self.preview_area.rect_group_ids
            )
            and self.preview_area.rect_group_ids[
                selected_rect
            ]
            is not None
        )

        self.composite_create_button.setEnabled(
            can_group
        )

        self.composite_ungroup_button.setEnabled(
            selected_is_grouped
        )

        self.composite_member_edit_button.setEnabled(
            selected_is_grouped
            or self.composite_member_edit_button.isChecked()
        )

    def update_current_rect_count_status(
        self,
    ):
        if (
            self.current_page_index < 0
            or self.current_page_index
            >= len(self.image_paths)
        ):
            self.status_label.setText(
                self.tr(
                    "枠数: {count}"
                ).format(
                    count=0
                )
            )

            self.update_group_action_states()

            return

        crop_count = self.count_crop_units(
            self.preview_area.rects,
            self.preview_area.rect_group_ids,
        )

        self.status_label.setText(
            self.tr(
                "枠数: {count}"
            ).format(
                count=crop_count
            )
        )

        self.update_group_action_states()
        self.update_export_button_state()

    def get_page_rect_count(
        self,
        row,
    ):
        if (
            row < 0
            or row >= len(self.image_paths)
        ):
            return 0

        if row == self.current_page_index:
            return self.count_crop_units(
                self.preview_area.rects,
                self.preview_area.rect_group_ids,
            )

        rects = self.page_rects.get(
            row,
            [],
        )

        group_ids = self.page_group_ids.get(
            row,
            [],
        )

        return self.count_crop_units(
            rects,
            group_ids,
        )

    def update_current_page_list_item_text(
        self,
        *args,
    ):
        row = self.current_page_index

        if (
            row < 0
            or row >= len(self.image_paths)
            or row >= self.page_list.count()
        ):
            return

        item = self.page_list.item(row)

        if item is None:
            return

        file_name = Path(
            self.image_paths[row]
        ).name

        mode = self.page_list_display_mode

        if mode == "compact":
            item.setText(
                file_name
            )
        else:
            # サムネイル表示では枠数は
            # paintEventのバッジとして描画する
            item.setText(
                file_name
            )

        self.update_page_thumbnail_overlay(
            row
        )

        self.update_current_rect_count_status()

    def finalize_current_page_rect_undo_state(self):
        """現在ページの未確定な枠編集履歴を確定する。"""

        entry = self.undo_history.peek_undo()

        # 確定が必要な履歴がなければ何もしない
        if (
            entry is None
            or entry.get("type") != "rect_edit"
            or entry.get("after") is not None
        ):
            return True

        if not isinstance(entry.get("before"), dict):
            return False

        if not (
            0 <= self.current_page_index
            < len(self.image_paths)
        ):
            return False

        page_item = self.page_list.item(
            self.current_page_index
        )

        if page_item is None:
            return False

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        current_page_id = page_item.data(
            page_id_role
        )

        # 別ページの履歴を誤って確定しない
        if (
            not current_page_id
            or current_page_id != entry.get("page_id")
        ):
            return False

        import copy

        # 現在のキャンバスから編集後状態を取得する
        state = self.preview_area.capture_edit_state()

        if not isinstance(state, dict):
            return False

        entry["after"] = copy.deepcopy(
            state
        )

        print(
            "[UNDO MULTI VIEW SNAPSHOT] "
            f"before={len(entry['before']['rects'])} "
            f"after={len(entry['after']['rects'])}"
        )

        self.update_edit_menu_state()

        return True

    def update_edit_group_for_view_mode(self):
        """表示モードに応じて切り抜き編集エリアを制御する。"""

        single_view_active = (
            self.central_view_stack.currentWidget()
            is self.preview_area
        )

        has_image = (
            bool(self.image_paths)
            and self.current_pixmap is not None
        )

        self.edit_group.setEnabled(
            single_view_active and has_image
        )

    def prepare_multi_page_edit_canvas(
        self,
        page_index,
        reused_pixmap=None,
    ):
        """指定ページの編集用キャンバスを準備する。"""

        if (
            type(page_index) is not int
            or not 0 <= page_index < len(self.image_paths)
        ):
            return None

        # ページ固有IDを取得する
        page_item = self.page_list.item(
            page_index
        )

        if page_item is None:
            return None

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        page_id = page_item.data(
            page_id_role
        )

        if (
            not isinstance(page_id, str)
            or not page_id
        ):
            return None

        # 保存済み編集状態を取得する
        state = self.get_page_edit_state(
            page_index
        )

        if not isinstance(state, dict):
            return None

        # 読み込み済み画像があれば優先して再利用する
        pixmap = reused_pixmap

        # 再利用できる画像がない場合だけ読み込む
        if pixmap is None or pixmap.isNull():
            pixmap = self.get_or_load_edit_pixmap(
                self.image_paths[page_index]
            )

        if pixmap is None:
            return None

        canvas = (
            self.multi_page_overview
            .enable_page_edit_canvas(
                page_index,
                pixmap,
            )
        )

        if canvas is None:
            return None

        # 同じキャンバスへの信号の重複接続を防ぐ
        registration = getattr(
            canvas,
            "_multi_page_registration",
            None,
        )

        if registration == (page_index, page_id):
            return canvas

        # 安全確認が完了するまでは表示専用とする
        canvas.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )

        canvas.setFocusPolicy(
            Qt.FocusPolicy.NoFocus
        )

        # 別ページとして登録済みのキャンバスは再利用しない
        if registration is not None:
            return None

        # 信号接続前に保存済み編集状態を復元する
        previous_blocked = canvas.blockSignals(True)

        try:
            canvas.restore_edit_state(
                state
            )

        finally:
            canvas.blockSignals(
                previous_blocked
            )

        # 編集状態をページ別データへ同期する
        canvas.rects_changed.connect(
            lambda idx=page_index, c=canvas, pid=page_id:
            self.sync_registered_multi_page_edit_state(
                idx,
                pid,
                c,
            )
        )

        # 編集前の状態を一時保持する
        canvas.undo_state_saved_callback = (
            lambda idx=page_index, c=canvas, pid=page_id:
            self.record_registered_multi_page_undo_state(
                idx,
                pid,
                c,
            )
        )

        # キャンバスからのUndoを共通処理へ渡す
        canvas.external_undo_callback = (
            lambda idx=page_index, c=canvas, pid=page_id:
            self.dispatch_registered_multi_page_history_action(
                idx,
                pid,
                c,
                "undo",
            )
        )

        # キャンバスからのRedoを共通処理へ渡す
        canvas.external_redo_callback = (
            lambda idx=page_index, c=canvas, pid=page_id:
            self.dispatch_registered_multi_page_history_action(
                idx,
                pid,
                c,
                "redo",
            )
        )

        # 共通Undo履歴の有効状態を取得する
        canvas.external_undo_available_callback = (
            lambda idx=page_index, c=canvas, pid=page_id:
            self.is_registered_multi_page_history_available(
                idx,
                pid,
                c,
                "undo",
            )
        )

        # 共通Redo履歴の有効状態を取得する
        canvas.external_redo_available_callback = (
            lambda idx=page_index, c=canvas, pid=page_id:
            self.is_registered_multi_page_history_available(
                idx,
                pid,
                c,
                "redo",
            )
        )

        # 登録済みのページ番号と固有IDを保持する
        canvas._multi_page_registration = (
            page_index,
            page_id,
        )

        # 安全確認と信号接続が完了したため直接編集を有効化
        canvas.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            False,
        )

        canvas.setFocusPolicy(
            Qt.FocusPolicy.StrongFocus
        )

        return canvas

    def queue_multi_page_image_load(self, page_index):
        """指定ページを画像読み込みキューへ追加する。"""

        if (
            type(page_index) is not int
            or not 0 <= page_index < len(self.image_paths)
        ):
            return False

        page_item = self.page_list.item(
            page_index
        )

        if page_item is None:
            return False

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        page_id = page_item.data(
            page_id_role
        )

        if (
            not isinstance(page_id, str)
            or not page_id
        ):
            return False

        request = (
            self._multi_page_load_generation,
            page_index,
            page_id,
            str(self.image_paths[page_index]),
        )

        self._multi_page_load_queue.append(
            request
        )

        return True


    def is_current_multi_page_load_request(self, request):
        """読み込み対象が現在も有効か確認する。"""

        if request is None:
            return False

        generation, page_index, page_id, file_path = (
            request
        )

        if generation != self._multi_page_load_generation:
            return False

        if (
            self.central_view_stack.currentWidget()
            is not self.multi_page_scroll
        ):
            return False

        if not (
            0 <= page_index < len(self.image_paths)
        ):
            return False

        if str(self.image_paths[page_index]) != file_path:
            return False

        page_item = self.page_list.item(
            page_index
        )

        if page_item is None:
            return False

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        if page_item.data(page_id_role) != page_id:
            return False

        # すでに準備済みのページは再読み込みしない
        if (
            self.multi_page_overview.get_page_canvas(
                page_index
            )
            is not None
        ):
            return False

        return True


    def start_next_multi_page_image_load(self):
        """キューから次の画像1枚の読み込みを開始する。"""

        if self.edit_image_load_controller.is_busy():
            return

        while self._multi_page_load_queue:

            request = self._multi_page_load_queue.pop(0)

            if not self.is_current_multi_page_load_request(
                request
            ):
                continue

            self._multi_page_active_request = request

            file_path = request[3]

            if self.edit_image_load_controller.start(
                file_path
            ):
                return

            self._multi_page_active_request = None

            self._multi_page_load_queue.insert(
                0,
                request,
            )

            return


    def on_multi_page_image_ready(
        self,
        file_path,
        width,
        height,
        data,
    ):
        """読み込み済み画像を対象ページへ反映する。"""

        request = self._multi_page_active_request

        if not self.is_current_multi_page_load_request(
            request
        ):
            return

        if file_path != request[3]:
            return

        page_index = request[1]

        try:
            if (
                width <= 0
                or height <= 0
                or len(data) != width * height * 3
            ):
                raise ValueError(
                    "Invalid RGB image data"
                )

            qimage = QImage(
                data,
                width,
                height,
                width * 3,
                QImage.Format.Format_RGB888,
            )

            pixmap = QPixmap.fromImage(
                qimage
            )

            if pixmap.isNull():
                raise ValueError(
                    "Invalid image pixmap"
                )

            self.store_pixmap_cache(
                file_path,
                pixmap,
            )

            canvas = self.prepare_multi_page_edit_canvas(
                page_index,
                reused_pixmap=pixmap,
            )

            if canvas is None:
                raise RuntimeError(
                    "Canvas preparation failed"
                )

            print(
                "[MULTI PAGE IMAGE READY] "
                f"page={page_index + 1}"
            )

        except Exception:

            traceback.print_exc()

            self.multi_page_overview.set_page_load_failed(
                page_index
            )


    def on_multi_page_image_failed(
        self,
        file_path,
        message,
    ):
        """画像読み込みの失敗を対象ページに表示する。"""

        request = self._multi_page_active_request

        if not self.is_current_multi_page_load_request(
            request
        ):
            return

        if file_path != request[3]:
            return

        page_index = request[1]

        self.multi_page_overview.set_page_load_failed(
            page_index
        )

        print(
            "[MULTI PAGE IMAGE FAILED] "
            f"page={page_index + 1} "
            f"error={message}"
        )


    def on_multi_page_image_finished(self):
        """読み込み完了後に次のページへ進む。"""

        self._multi_page_active_request = None

        self.start_next_multi_page_image_load()


    def cancel_multi_page_image_loading(self):
        """待機中の要求と古い読み込み結果を無効化する。"""

        self._multi_page_load_generation += 1

        self._multi_page_load_queue.clear()

        self.edit_image_load_controller.cancel()


    def set_central_view_mode(self, mode):
        if mode == "multi":
            # バックグラウンド処理中の表示切り替えを防ぐ
            if (
                self.detection_running
                or self.export_preparing
                or self.export_running
                or self.export_process is not None
                or self.current_export_job is not None
                or bool(self.export_queue)
                or self.bulk_paste_in_progress
            ):
                if (
                    self.central_view_stack.currentWidget()
                    is self.multi_page_scroll
                ):
                    self.multi_view_button.setChecked(
                        True
                    )
                else:
                    self.single_view_button.setChecked(
                        True
                    )

                self.status_label.setText(
                    self.tr(
                        "処理中は複数枚表示へ切り替えられません。"
                    )
                )

                return

            if not self.image_paths:
                QMessageBox.information(
                    self,
                    self.tr("複数枚表示"),
                    self.tr(
                        "先に画像を読み込んでください。"
                    ),
                )

                self.single_view_button.setChecked(
                    True
                )
                return

            # 複数枚表示へ切り替える前に、
            # 現在のページの編集状態を保存する
            self.save_current_page_rects()

            # 未確定の枠編集履歴を確定する
            if not self.finalize_current_page_rect_undo_state():
                print(
                    "[UNDO MULTI VIEW SNAPSHOT FAILED]"
                )

                if (
                    self.central_view_stack.currentWidget()
                    is self.multi_page_scroll
                ):
                    self.multi_view_button.setChecked(
                        True
                    )
                else:
                    self.single_view_button.setChecked(
                        True
                    )

                return

            # 以前の読み込み要求を無効化する
            self.cancel_multi_page_image_loading()

            # 現在表示するページ一覧を取得する
            display_paths = self.image_paths[:5]

            current_paths = tuple(
                str(path)
                for path in display_paths
            )

            reusable_pixmaps = {}

            # 前回と同じ画像構成の場合だけ再利用を検討する
            previous_paths = getattr(
                self,
                "_multi_page_pixmap_source_paths",
                (),
            )

            if previous_paths == current_paths:

                page_id_role = (
                    Qt.ItemDataRole.UserRole.value + 1
                )

                for page_index in range(
                    len(display_paths)
                ):
                    canvas = (
                        self.multi_page_overview
                        .get_page_canvas(page_index)
                    )

                    page_item = self.page_list.item(
                        page_index
                    )

                    if canvas is None or page_item is None:
                        continue

                    page_id = page_item.data(
                        page_id_role
                    )

                    if (
                        not isinstance(page_id, str)
                        or not page_id
                    ):
                        continue

                    # ページ番号と固有IDが一致することを確認する
                    registration = getattr(
                        canvas,
                        "_multi_page_registration",
                        None,
                    )

                    if registration != (
                        page_index,
                        page_id,
                    ):
                        continue

                    pixmap = canvas.pixmap

                    if (
                        pixmap is None
                        or pixmap.isNull()
                    ):
                        continue

                    # 既存画像を再利用するために保持する
                    reusable_pixmaps[page_index] = (
                        QPixmap(pixmap)
                    )

            # 画像を読み込まずに表示領域だけを準備する
            self.multi_page_overview.set_pages(
                display_paths,
                load_preview_images=False,
                show_loading_placeholders=True,
            )

            # 読み込み済み画像を優先して表示する
            for page_index, image_path in enumerate(
                display_paths
            ):
                pixmap = reusable_pixmaps.get(
                    page_index
                )

                # 再利用できる画像がなければ
                # 共通キャッシュを確認する
                if pixmap is None:
                    pixmap = self.get_cached_pixmap(
                        image_path
                    )

                if (
                    pixmap is not None
                    and not pixmap.isNull()
                ):
                    # 読み込み済み画像は直ちに表示する
                    canvas = (
                        self.prepare_multi_page_edit_canvas(
                            page_index,
                            reused_pixmap=pixmap,
                        )
                    )

                    if canvas is None:
                        self.multi_page_overview.set_page_load_failed(
                            page_index
                        )

                else:
                    # 未読み込み画像は処理キューへ追加する
                    if not self.queue_multi_page_image_load(
                        page_index
                    ):
                        self.multi_page_overview.set_page_load_failed(
                            page_index
                        )

            print(
                "[MULTI PAGE LOAD QUEUED] "
                f"pages={len(self._multi_page_load_queue)}"
            )

            # 次回の画像再利用に備えて表示構成を保持する
            self._multi_page_pixmap_source_paths = (
                current_paths
            )

            print(
                "[MULTI PIXMAP REUSE] "
                f"reused={len(reusable_pixmaps)} "
                f"total={len(display_paths)}"
            )

            self.central_view_stack.setCurrentWidget(
                self.multi_page_scroll
            )



            self.multi_view_button.setChecked(
                True
            )

            self.update_edit_group_for_view_mode()
            self.update_edit_menu_state()

            # 画面切り替え後にバックグラウンド読み込みを開始する
            QTimer.singleShot(
                0,
                self.start_next_multi_page_image_load,
            )

        elif mode == "single":

            self.cancel_multi_page_image_loading()

            self.central_view_stack.setCurrentWidget(
                self.preview_area
            )

            self.single_view_button.setChecked(
                True
            )

            self.update_edit_group_for_view_mode()
            self.update_edit_menu_state()

    def show_multi_page_overview(self):
        # 画像がない場合は一覧を開かない
        if not self.image_paths:
            QMessageBox.information(
                self,
                self.tr("最大5枚を一覧表示"),
                self.tr(
                    "先に画像を読み込んでください。"
                ),
            )
            return

        dialog = QDialog(self)

        dialog.setWindowTitle(
            self.tr("画像一覧（最大5枚・表示のみ）")
        )

        dialog.resize(
            1100,
            700,
        )

        layout = QVBoxLayout(dialog)

        message = QLabel(
            self.tr(
                "先頭から最大5枚を表示しています。"
                "この画面では切り抜き枠を編集できません。"
            )
        )

        message.setWordWrap(True)

        layout.addWidget(message)

        overview = MultiPageOverview(dialog)

        overview.set_pages(
            self.image_paths[:5]
        )

        layout.addWidget(
            overview,
            1,
        )

        dialog.exec()

    def set_page_list_display_mode(
        self,
        mode,
    ):
        if mode not in (
            "thumbnail",
            "compact",
        ):
            return

        self.page_list_display_mode = mode

        self.thumbnail_view_button.setChecked(
            mode == "thumbnail"
        )

        self.compact_view_button.setChecked(
            mode == "compact"
        )

        if mode == "compact":
            splitter_sizes = (
                self.content_splitter.sizes()
            )

            if len(splitter_sizes) >= 3:
                current_left_width = (
                    splitter_sizes[0]
                )

                current_center_width = (
                    splitter_sizes[1]
                )

                target_left_width = 280

                if (
                    current_left_width
                    < target_left_width
                ):
                    available_growth = max(
                        0,
                        current_center_width - 320,
                    )

                    growth = min(
                        target_left_width
                        - current_left_width,
                        available_growth,
                    )

                    if growth > 0:
                        self.content_splitter.setSizes([
                            current_left_width
                            + growth,
                            current_center_width
                            - growth,
                            splitter_sizes[2],
                        ])

        self.apply_page_list_display_mode()

    def apply_page_list_display_mode(self):
        mode = self.page_list_display_mode

        available_width = max(
            108,
            self.page_list.viewport().width() - 8,
        )

        if mode == "compact":
            self.page_list.setViewMode(
                QListView.ViewMode.ListMode
            )

            self.page_list.setIconSize(
                QSize(0, 0)
            )

            self.page_list.setGridSize(
                QSize(
                    available_width,
                    40,
                )
            )

            self.page_list.setStyleSheet("""
                QListWidget::item {
                    padding-top: 4px;
                    padding-left: 92px;
                    padding-right: 36px;
                    padding-bottom: 4px;
                    margin: 2px;
                    border: 2px solid transparent;
                }

                QListWidget::item:selected {
                    background-color: #263442;
                    border: 2px solid #2f80ed;
                    border-radius: 4px;
                    color: #ffffff;
                }
            """)

            for row in range(
                self.page_list.count()
            ):
                item = self.page_list.item(row)

                if (
                    item is None
                    or row >= len(self.image_paths)
                ):
                    continue

                file_name = Path(
                    self.image_paths[row]
                ).name

                item.setText(
                    file_name
                )

        else:
            self.page_list.setViewMode(
                QListView.ViewMode.IconMode
            )

            self.page_list.setIconSize(
                QSize(100, 75)
            )

            self.page_list.setGridSize(
                QSize(
                    available_width,
                    142,
                )
            )

            self.page_list.setStyleSheet("""
                QListWidget::item {
                    padding-top: 34px;
                    padding-left: 4px;
                    padding-right: 4px;
                    padding-bottom: 4px;
                    margin: 2px;
                    border: 2px solid transparent;
                    color: #d0d0d0;
                }

                QListWidget::item:selected {
                    background-color: #263442;
                    border: 2px solid #2f80ed;
                    border-radius: 4px;
                    color: #ffffff;
                }
            """)

        for row in range(
            self.page_list.count()
        ):
            item = self.page_list.item(row)

            if (
                item is None
                or row >= len(self.image_paths)
            ):
                continue

            file_name = Path(
                self.image_paths[row]
            ).name

            rect_count = self.get_page_rect_count(
                row
            )

            if mode == "compact":
                item.setText(
                    file_name
                )
            else:
                item.setText(
                    file_name
                )
        self.page_list.viewport().update()

    def record_copied_rects_source_page(self):
        if (
            self.current_page_index < 0
            or self.current_page_index
            >= len(self.image_paths)
        ):
            self.copied_rects_source_page_index = -1
            self.copied_rects_source_image_path = None
            return

        self.copied_rects_source_page_index = (
            self.current_page_index
        )

        self.copied_rects_source_image_path = (
            self.image_paths[
                self.current_page_index
            ]
        )

    def cut_selected_rects(self):
        key_event = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_X,
            Qt.KeyboardModifier.ControlModifier,
        )

        self.preview_area.keyPressEvent(
            key_event
        )

    def copy_selected_rects(self):
        key_event = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier,
        )

        self.preview_area.keyPressEvent(
            key_event
        )


    def update_edit_menu_state(self):
        common_undo_entry = (
            self.undo_history.peek_undo()
        )

        common_rect_undo_available = (
            common_undo_entry is not None
            and common_undo_entry.get("type") == "rect_edit"
            and isinstance(
                common_undo_entry.get("before"),
                dict,
            )
            and isinstance(
                common_undo_entry.get("after"),
                dict,
            )
            and bool(common_undo_entry.get("page_id"))
        )

        common_bulk_undo_available = (
            common_undo_entry is not None
            and common_undo_entry.get("type") == "bulk_paste"
        )

        common_page_delete_undo_available = (
            common_undo_entry is not None
            and common_undo_entry.get("type") == "page_delete"
        )

        undo_available = (
            bool(self.preview_area.undo_stack)
            or self.has_bulk_paste_undo()
            or common_rect_undo_available
            or common_bulk_undo_available
            or common_page_delete_undo_available
        )

        common_redo_entry = (
            self.undo_history.peek_redo()
        )


        common_redo_available = (
            common_redo_entry is not None
            and common_redo_entry.get("type") == "rect_edit"
            and isinstance(
                common_redo_entry.get("after"),
                dict,
            )
            and bool(common_redo_entry.get("page_id"))
        )


        common_bulk_redo_available = (
            common_redo_entry is not None
            and common_redo_entry.get("type") == "bulk_paste"
        )

        common_page_delete_redo_available = (
            common_redo_entry is not None
            and common_redo_entry.get("type") == "page_delete"
        )

        redo_available = (
            bool(self.preview_area.redo_stack)
            or self.has_bulk_paste_redo()
            or common_redo_available
            or common_bulk_redo_available
            or common_page_delete_redo_available
        )


        selected_indexes = set(
            self.preview_area.selected_rects
        )

        if (
            not selected_indexes
            and 0
            <= self.preview_area.selected_rect
            < len(self.preview_area.rects)
        ):
            selected_indexes.add(
                self.preview_area.selected_rect
            )

        has_selected_rects = bool(
            selected_indexes
        )

        self.undo_action.setEnabled(
            undo_available
        )

        self.redo_action.setEnabled(
            redo_available
        )

        # 現段階では切り取り・コピーを
        # 1枚表示中に限って有効にする
        single_view_active = (
            self.central_view_stack.currentWidget()
            is self.preview_area
        )

        self.cut_action.setEnabled(
            has_selected_rects
            and single_view_active
        )

        self.copy_action.setEnabled(
            has_selected_rects
            and single_view_active
        )

        self.update_bulk_paste_actions_state()

    def update_bulk_paste_actions_state(self):
        # 複数枚表示側の一括貼り付けは
        # 操作対象の整理が完了するまで無効にする
        if (
            self.central_view_stack.currentWidget()
            is self.multi_page_scroll
        ):
            self.paste_selected_pages_action.setEnabled(
                False
            )

            self.paste_all_pages_action.setEnabled(
                False
            )

            return

        # コピー済みの切り抜き枠があるか
        has_copied_rects = bool(
            self.preview_area.copied_rects
        )

        source_page_index = -1

        saved_source_index = (
            self.copied_rects_source_page_index
        )

        saved_source_path = (
            self.copied_rects_source_image_path
        )

        # コピー後にページ削除などで
        # ページ番号が変わっていない場合
        if (
            0 <= saved_source_index
            < len(self.image_paths)
            and saved_source_path is not None
            and self.image_paths[
                saved_source_index
            ] == saved_source_path
        ):
            source_page_index = (
                saved_source_index
            )

        # ページ番号が変わった場合は、
        # 画像パスからコピー元を探し直す
        elif (
            saved_source_path is not None
            and saved_source_path
            in self.image_paths
        ):
            source_page_index = (
                self.image_paths.index(
                    saved_source_path
                )
            )

        selected_target_exists = any(
            self.page_list.row(item)
            != source_page_index
            for item
            in self.page_list.selectedItems()
        )

        all_target_exists = any(
            row != source_page_index
            for row in range(
                len(self.image_paths)
            )
        )

        self.paste_selected_pages_action.setEnabled(
            has_copied_rects
            and selected_target_exists
        )

        self.paste_all_pages_action.setEnabled(
            has_copied_rects
            and all_target_exists
        )

    def update_page_label(self):
        total = len(self.image_paths)

        if total == 0 or self.current_page_index < 0:
            self.page_label.setText(
                "0 / 0"
            )

            self.prev_button.setEnabled(
                False
            )

            self.next_button.setEnabled(
                False
            )

            return

        self.page_label.setText(
            f"{self.current_page_index + 1} / {total}"
        )

        self.prev_button.setEnabled(
            self.current_page_index > 0
        )

        self.next_button.setEnabled(
            self.current_page_index
            < total - 1
        )

    def has_bulk_paste_undo(
        self,
    ):
        return self.bulk_paste_undo_state is not None

    def has_bulk_paste_redo(
        self,
    ):
        return self.bulk_paste_redo_state is not None

    def clear_bulk_paste_undo_on_rect_change(
        self,
        *args,
    ):
        if self.bulk_paste_in_progress:
            return

        self.bulk_paste_undo_state = None
        self.bulk_paste_redo_state = None

    def capture_page_rect_states(
        self,
        rows,
    ):
        states = {}

        for row in sorted(set(rows)):
            if (
                row < 0
                or row >= len(self.image_paths)
            ):
                continue

            states[row] = {
                "rects": [
                    tuple(rect)
                    for rect in self.page_rects.get(
                        row,
                        [],
                    )
                ],
                "angles": list(
                    self.page_angles.get(
                        row,
                        [],
                    )
                ),
                "aspect_modes": list(
                    self.page_aspect_modes.get(
                        row,
                        [],
                    )
                ),
                "group_ids": list(
                    self.page_group_ids.get(
                        row,
                        [],
                    )
                ),
            }

        return states


    def restore_page_rect_states(
        self,
        states,
    ):
        if not isinstance(states, dict) or not states:
            return False

        # 復元を始める前に全ページを検証する
        sequence_keys = (
            "rects",
            "angles",
            "aspect_modes",
            "group_ids",
        )

        for row, state in states.items():
            if (
                not isinstance(row, int)
                or isinstance(row, bool)
                or row < 0
                or row >= len(self.image_paths)
                or not isinstance(state, dict)
            ):
                print(
                    "[RESTORE INVALID PAGE] "
                    f"row={row}"
                )
                return False

            for key in sequence_keys:
                value = state.get(key, [])

                if not isinstance(value, (list, tuple)):
                    print(
                        "[RESTORE INVALID DATA] "
                        f"row={row} key={key}"
                    )
                    return False

            for rect in state.get("rects", []):
                if (
                    not isinstance(rect, (list, tuple))
                    or len(rect) != 4
                ):
                    print(
                        "[RESTORE INVALID RECT] "
                        f"row={row}"
                    )
                    return False

        # 基本検証が通った場合だけ復元する
        for row, state in states.items():

            self.page_rects[row] = [

                tuple(rect)
                for rect in state.get(
                    "rects",
                    [],
                )
            ]

            self.page_angles[row] = list(
                state.get(
                    "angles",
                    [],
                )
            )

            self.page_aspect_modes[row] = list(
                state.get(
                    "aspect_modes",
                    [],
                )
            )

            self.page_group_ids[row] = list(
                state.get(
                    "group_ids",
                    [],
                )
            )

        current_row = self.current_page_index

        if (
            current_row in states
            and 0 <= current_row
            < len(self.image_paths)
        ):
            state = states[current_row]

            current_rects = [
                tuple(rect)
                for rect in state.get(
                    "rects",
                    [],
                )
            ]

            current_group_ids = list(
                state.get(
                    "group_ids",
                    [],
                )
            )

            self.preview_area.set_rects(
                current_rects,
                group_ids=current_group_ids,
            )

            self.preview_area.rect_angles = list(
                state.get(
                    "angles",
                    [],
                )
            )

            self.preview_area.rect_aspect_modes = list(
                state.get(
                    "aspect_modes",
                    [],
                )
            )

            self.detected_rects = list(
                current_rects
            )

            self.preview_area.update()

            self.update_crop_preview()
            self.update_current_rect_count_status()


        self.apply_page_list_display_mode()

        # 復元されたページのサムネイルを更新
        for row in states:
            if (
                isinstance(row, int)
                and 0 <= row < len(self.image_paths)
            ):
                self.update_page_thumbnail_overlay(row)

        self.page_list.viewport().update()

        self.mark_project_modified()

        return True


    def build_bulk_paste_history_entry(
        self,
        before_states,
        after_states,
        page_count,
    ):
        """一括貼り付けの共通Undo履歴データを作成する。"""

        import copy

        page_ids = {}

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        for row in after_states:
            if not isinstance(row, int):
                return None

            if not (0 <= row < self.page_list.count()):
                return None

            item = self.page_list.item(row)

            if item is None:
                return None


            page_id = item.data(page_id_role)

            if not page_id:
                import uuid

                page_id = uuid.uuid4().hex

                item.setData(
                    page_id_role,
                    page_id,
                )

            page_ids[row] = page_id


        return {
            "type": "bulk_paste",
            "page_ids": page_ids,
            "before": copy.deepcopy(before_states),
            "after": copy.deepcopy(after_states),
            "page_count": page_count,
        }


    def resolve_bulk_paste_history_rows(
        self,
        entry,
    ):
        """ページ固有IDから一括貼り付けの復元先を取得する。"""

        if not isinstance(entry, dict):
            return None

        page_ids = entry.get("page_ids")

        if not isinstance(page_ids, dict) or not page_ids:
            return None

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        current_rows_by_id = {}

        for row in range(self.page_list.count()):
            item = self.page_list.item(row)

            if item is None:
                continue

            page_id = item.data(page_id_role)

            if page_id:
                current_rows_by_id[page_id] = row

        resolved_rows = {}

        for original_row, page_id in page_ids.items():
            if page_id not in current_rows_by_id:
                return None

            resolved_rows[original_row] = (
                current_rows_by_id[page_id]
            )

        return resolved_rows


    def restore_bulk_paste_history_entry(
        self,
        entry,
        state_key,
    ):
        """一括貼り付け履歴をページ固有IDで復元する。"""

        import copy

        if state_key not in ("before", "after"):
            return False

        if not isinstance(entry, dict):
            return False

        states = entry.get(state_key)

        if not isinstance(states, dict) or not states:
            return False

        resolved_rows = (
            self.resolve_bulk_paste_history_rows(
                entry
            )
        )

        if resolved_rows is None:
            return False

        # 一部のページだけを復元しないよう、
        # 全対象ページを先に検証する
        if set(states.keys()) != set(resolved_rows.keys()):
            return False

        restored_states = {}

        for original_row, state in states.items():
            current_row = resolved_rows[original_row]

            if current_row in restored_states:
                return False

            if not isinstance(state, dict):
                return False

            restored_states[current_row] = (
                copy.deepcopy(state)
            )

        return self.restore_page_rect_states(
            restored_states
        )


    def undo_common_bulk_paste(self):
        """共通履歴から一括貼り付けをUndoする。"""

        entry = self.undo_history.peek_undo()

        if (
            entry is None
            or entry.get("type") != "bulk_paste"
        ):
            return False

        restored = (
            self.restore_bulk_paste_history_entry(
                entry,
                "before",
            )
        )

        if not restored:
            print(
                "[COMMON BULK UNDO FAILED]"
            )
            return False

        self.undo_history.commit_undo()

        # 共通Undo後のメニューとショートカットを更新
        self.update_edit_menu_state()

        page_count = entry.get(
            "page_count",
            0,
        )

        self.status_label.setText(
            self.tr(
                "{count}画像への"
                "一括貼り付けを元に戻しました。"
            ).format(
                count=page_count
            )
        )

        print(
            "[COMMON BULK UNDO] "
            f"pages={page_count}"
        )

        return True


    def redo_common_bulk_paste(self):
        """共通履歴から一括貼り付けをRedoする。"""

        entry = self.undo_history.peek_redo()

        if (
            entry is None
            or entry.get("type") != "bulk_paste"
        ):
            return False

        restored = (
            self.restore_bulk_paste_history_entry(
                entry,
                "after",
            )
        )

        if not restored:
            print(
                "[COMMON BULK REDO FAILED]"
            )
            return False

        self.undo_history.commit_redo()

        # 共通Redo後のメニューとショートカットを更新
        self.update_edit_menu_state()

        page_count = entry.get(
            "page_count",
            0,
        )

        self.status_label.setText(
            self.tr(
                "{count}画像への"
                "一括貼り付けをやり直しました。"
            ).format(
                count=page_count
            )
        )

        print(
            "[COMMON BULK REDO] "
            f"pages={page_count}"
        )

        return True


    def undo_bulk_paste_if_available(
        self,
    ):
        if self.bulk_paste_undo_state is None:
            return False

        undo_state = (
            self.bulk_paste_undo_state
        )

        restored = self.restore_page_rect_states(
            undo_state.get(
                "before",
                {},
            )
        )

        if not restored:
            return False

        self.bulk_paste_redo_state = (
            undo_state
        )

        self.bulk_paste_undo_state = None

        # Undo後のRedo操作をすぐに有効化する
        self.update_edit_menu_state()

        page_count = undo_state.get(
            "page_count",
            0,
        )

        self.status_label.setText(
            self.tr(
                "{count}画像への"
                "一括貼り付けを元に戻しました。"
            ).format(
                count=page_count
            )
        )

        return True

    def redo_bulk_paste_if_available(
        self,
    ):
        if self.bulk_paste_redo_state is None:
            return False

        redo_state = (
            self.bulk_paste_redo_state
        )

        restored = self.restore_page_rect_states(
            redo_state.get(
                "after",
                {},
            )
        )

        if not restored:
            return False

        self.bulk_paste_undo_state = (
            redo_state
        )

        self.bulk_paste_redo_state = None

        page_count = redo_state.get(
            "page_count",
            0,
        )

        self.status_label.setText(
            self.tr(
                "{count}画像への"
                "一括貼り付けをやり直しました。"
            ).format(
                count=page_count
            )
        )

        return True

    def paste_copied_rects_to_page_rows(
        self,
        target_rows,
    ):
        if not self.preview_area.copied_rects:
            self.status_label.setText(
                self.tr(
                    "先に切り抜き枠をコピーしてください。"
                )
            )
            return 0

        valid_rows = sorted({
            row
            for row in target_rows
            if (
                0 <= row
                < len(self.image_paths)
            )
        })

        if not valid_rows:
            self.status_label.setText(
                self.tr(
                    "貼り付け先の画像を選択してください。"
                )
            )
            return 0


        # 現在ページの未保存状態を先に保持する
        self.save_current_page_rects()

        # 一括貼り付け前に、直前の通常編集の
        # 未確定スナップショットを確定する
        latest_entry = self.undo_history.peek_undo()

        if (
            latest_entry is not None
            and latest_entry.get("type") == "rect_edit"
            and latest_entry.get("after") is None
        ):
            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            current_item = self.page_list.item(
                self.current_page_index
            )

            current_page_id = (
                current_item.data(page_id_role)
                if current_item is not None
                else None
            )

            if (
                current_page_id is not None
                and current_page_id == latest_entry.get("page_id")
            ):
                import copy

                latest_entry["after"] = copy.deepcopy(
                    {
                        "rects": self.preview_area.rects,
                        "angles": self.preview_area.rect_angles,
                        "aspect_modes": self.preview_area.rect_aspect_modes,
                        "group_ids": self.preview_area.rect_group_ids,
                        "mosaic_rects": self.preview_area.mosaic_rects,
                        "mosaic_angles": self.preview_area.mosaic_rect_angles,
                    }
                )

                print(
                    "[UNDO BEFORE BULK SNAPSHOT] "
                    f"rects={len(latest_entry['after']['rects'])}"
                )

        # 一括貼り付け前の対象ページ状態を保存する
        before_states = (

            self.capture_page_rect_states(
                valid_rows
            )
        )

        original_page_index = (
            self.current_page_index
        )

        copied_rects = list(
            self.preview_area.copied_rects
        )

        # ---------------------------------
        # コピー元画像サイズの予備取得
        # ---------------------------------
        fallback_source_width = 0
        fallback_source_height = 0

        source_path = (
            self.copied_rects_source_image_path
        )

        if (
            source_path is not None
            and Path(source_path).is_file()
        ):
            try:
                with Image.open(
                    source_path
                ) as source_image:
                    (
                        fallback_source_width,
                        fallback_source_height,
                    ) = source_image.size

            except Exception:
                fallback_source_width = 0
                fallback_source_height = 0

        pasted_page_count = 0

        self.bulk_paste_in_progress = True

        try:
            for row in valid_rows:
                target_path = (
                    self.image_paths[row]
                )

                # ---------------------------------
                # フル画像は読み込まず、
                # 画像サイズだけ取得する
                # ---------------------------------
                try:
                    with Image.open(
                        target_path
                    ) as target_image:
                        (
                            target_width,
                            target_height,
                        ) = target_image.size

                except Exception as e:
                    print(
                        "一括貼り付け時に"
                        "画像サイズを取得できませんでした: "
                        f"{target_path} / {e}"
                    )
                    continue

                if (
                    target_width <= 0
                    or target_height <= 0
                ):
                    continue

                target_rects = list(
                    self.page_rects.get(
                        row,
                        [],
                    )
                )

                target_angles = list(
                    self.page_angles.get(
                        row,
                        [],
                    )
                )

                target_aspect_modes = list(
                    self.page_aspect_modes.get(
                        row,
                        [],
                    )
                )

                target_group_ids = list(
                    self.page_group_ids.get(
                        row,
                        [],
                    )
                )

                # ---------------------------------
                # 既存データの長さを枠数へ合わせる
                # ---------------------------------
                while (
                    len(target_angles)
                    < len(target_rects)
                ):
                    target_angles.append(
                        0.0
                    )

                if (
                    len(target_angles)
                    > len(target_rects)
                ):
                    target_angles = (
                        target_angles[
                            :len(target_rects)
                        ]
                    )

                while (
                    len(target_aspect_modes)
                    < len(target_rects)
                ):
                    target_aspect_modes.append(
                        "free"
                    )

                if (
                    len(target_aspect_modes)
                    > len(target_rects)
                ):
                    target_aspect_modes = (
                        target_aspect_modes[
                            :len(target_rects)
                        ]
                    )

                while (
                    len(target_group_ids)
                    < len(target_rects)
                ):
                    target_group_ids.append(
                        None
                    )

                if (
                    len(target_group_ids)
                    > len(target_rects)
                ):
                    target_group_ids = (
                        target_group_ids[
                            :len(target_rects)
                        ]
                    )

                # ---------------------------------
                # グループIDの衝突を避ける
                # ---------------------------------
                existing_group_ids = [
                    group_id
                    for group_id
                    in target_group_ids
                    if (
                        isinstance(group_id, int)
                        and not isinstance(
                            group_id,
                            bool,
                        )
                    )
                ]

                if existing_group_ids:
                    next_group_id = (
                        max(existing_group_ids)
                        + 1
                    )
                else:
                    next_group_id = 1

                group_id_map = {}

                added_count = 0

                for copied in copied_rects:
                    copied_rect = copied.get(
                        "rect"
                    )

                    if (
                        copied_rect is None
                        or len(copied_rect) < 4
                    ):
                        continue

                    x, y, w, h = (
                        copied_rect[:4]
                    )

                    source_width = copied.get(
                        "source_width",
                        fallback_source_width,
                    )

                    source_height = copied.get(
                        "source_height",
                        fallback_source_height,
                    )

                    try:
                        source_width = int(
                            source_width
                        )

                        source_height = int(
                            source_height
                        )

                    except (
                        TypeError,
                        ValueError,
                    ):
                        source_width = (
                            fallback_source_width
                        )

                        source_height = (
                            fallback_source_height
                        )

                    scale_x = 1.0
                    scale_y = 1.0

                    if (
                        source_width > 0
                        and source_height > 0
                    ):
                        scale_x = (
                            target_width
                            / source_width
                        )

                        scale_y = (
                            target_height
                            / source_height
                        )

                    new_rect = (
                        int(round(
                            x * scale_x
                        )),
                        int(round(
                            y * scale_y
                        )),
                        max(
                            1,
                            int(round(
                                w * scale_x
                            )),
                        ),
                        max(
                            1,
                            int(round(
                                h * scale_y
                            )),
                        ),
                    )

                    angle = copied.get(
                        "angle",
                        0.0,
                    )

                    aspect_mode = copied.get(
                        "aspect_mode",
                        "free",
                    )

                    source_group_id = copied.get(
                        "group_id",
                        None,
                    )

                    new_group_id = None

                    if source_group_id is not None:
                        if (
                            source_group_id
                            not in group_id_map
                        ):
                            group_id_map[
                                source_group_id
                            ] = next_group_id

                            next_group_id += 1

                        new_group_id = (
                            group_id_map[
                                source_group_id
                            ]
                        )

                    target_rects.append(
                        new_rect
                    )

                    target_angles.append(
                        angle
                    )

                    target_aspect_modes.append(
                        aspect_mode
                    )

                    target_group_ids.append(
                        new_group_id
                    )

                    added_count += 1

                if added_count <= 0:
                    continue

                # ---------------------------------
                # PhotoCanvasへページごとに表示せず、
                # ページデータへ直接反映する
                # ---------------------------------
                self.page_rects[
                    row
                ] = target_rects

                self.page_angles[
                    row
                ] = target_angles

                self.page_aspect_modes[
                    row
                ] = target_aspect_modes

                self.page_group_ids[
                    row
                ] = target_group_ids

                pasted_page_count += 1

        finally:
            self.bulk_paste_in_progress = False

        # 貼り付け後の状態を保存する
        after_states = (
            self.capture_page_rect_states(
                valid_rows
            )
        )

        # ---------------------------------
        # 元々表示していたページへ戻す
        # ---------------------------------
        self.current_page_index = (
            original_page_index
        )

        if (
            0 <= original_page_index
            < len(self.image_paths)
        ):

            import copy

            # 一括貼り付け後の表示用データを独立してコピーする
            saved_rects = copy.deepcopy(
                self.page_rects.get(
                    original_page_index,
                    [],
                )
            )

            saved_group_ids = list(
                self.page_group_ids.get(
                    original_page_index,
                    [],
                )
            )


            self.preview_area.set_rects(
                saved_rects,
                group_ids=saved_group_ids,
            )

            self.detected_rects = list(
                saved_rects
            )

            saved_angles = list(
                self.page_angles.get(
                    original_page_index,
                    [],
                )
            )

            self.preview_area.rect_angles = (
                saved_angles
            )

            while (
                len(
                    self.preview_area.rect_angles
                )
                < len(
                    self.preview_area.rects
                )
            ):
                self.preview_area.rect_angles.append(
                    0.0
                )

            if (
                len(
                    self.preview_area.rect_angles
                )
                > len(
                    self.preview_area.rects
                )
            ):
                self.preview_area.rect_angles = (
                    self.preview_area.rect_angles[
                        :len(
                            self.preview_area.rects
                        )
                    ]
                )

            self.restore_current_page_aspect_modes()
            self.restore_current_page_mosaic_rects()

            self.preview_area.update()

            self.update_crop_preview()
            self.update_current_rect_count_status()
            self.update_page_label()


        # ページ一覧の枠数表示を最後に一度だけ更新
        self.apply_page_list_display_mode()

        if pasted_page_count > 0:

            # 一括貼り付け後の切り抜き枠を
            # 対象ページのサムネイルに反映する
            for row in valid_rows:
                before_state = before_states.get(row, {})
                after_state = after_states.get(row, {})

                if before_state != after_state:
                    self.update_page_thumbnail_overlay(row)

            self.page_list.viewport().update()


            # 一括貼り付け操作ごとに固有IDを発行する
            import uuid

            bulk_operation_id = uuid.uuid4().hex

            self.bulk_paste_undo_state = {
                "operation_id": bulk_operation_id,
                "before": before_states,
                "after": after_states,
                "page_count": pasted_page_count,
            }




            self.bulk_paste_redo_state = None

            # 共通Undo用の履歴データを生成する
            # この段階ではまだ登録しない
            bulk_history_entry = (
                self.build_bulk_paste_history_entry(
                    before_states,
                    after_states,
                    pasted_page_count,
                )
            )



            if bulk_history_entry is not None:
                bulk_history_entry["operation_id"] = (
                    bulk_operation_id
                )

                # 一括貼り付けを共通履歴へ正式登録
                self.undo_history.record(
                    bulk_history_entry
                )

                # この操作は共通履歴が管理するため、
                # 旧方式には同じ操作を残さない
                self.bulk_paste_undo_state = None
                self.bulk_paste_redo_state = None

                print(
                    "[BULK HISTORY REGISTERED] "
                    f"pages={bulk_history_entry['page_count']} "
                    f"ids={len(bulk_history_entry['page_ids'])} "
                    f"operation_id={bulk_operation_id[:8]}"
                )

            else:
                print(
                    "[BULK HISTORY PREPARE FAILED]"
                )


            self.mark_project_modified()

            # 一括貼り付け後にUndo/Redoの有効状態を更新
            self.update_edit_menu_state()

        return pasted_page_count


    def paste_copied_rects_to_selected_pages(
        self,
    ):
        selected_items = (
            self.page_list.selectedItems()
        )

        if not selected_items:
            self.status_label.setText(
                self.tr(
                    "貼り付け先の画像を選択してください。"
                )
            )
            return

        source_page_index = -1

        # まず、コピー時のページ番号と画像パスの両方が
        # 現在も一致しているか確認する
        saved_source_index = (
            self.copied_rects_source_page_index
        )

        saved_source_path = (
            self.copied_rects_source_image_path
        )

        if (
            0 <= saved_source_index
            < len(self.image_paths)
            and saved_source_path is not None
            and self.image_paths[
                saved_source_index
            ] == saved_source_path
        ):
            source_page_index = (
                saved_source_index
            )

        # コピー後にページ削除などで番号が変わった場合は、
        # 画像パスからコピー元を探し直す
        elif (
            saved_source_path is not None
            and saved_source_path
            in self.image_paths
        ):
            source_page_index = (
                self.image_paths.index(
                    saved_source_path
                )
            )

        target_rows = [
            self.page_list.row(item)
            for item in selected_items
            if (
                self.page_list.row(item)
                != source_page_index
            )
        ]

        if not target_rows:
            self.status_label.setText(
                self.tr(
                    "貼り付け先の画像がありません。"
                )
            )
            return

        pasted_page_count = (
            self.paste_copied_rects_to_page_rows(
                target_rows
            )
        )

        if pasted_page_count > 0:
            self.status_label.setText(
                self.tr(
                    "{count}画像へ"
                    "貼り付けました。"
                ).format(
                    count=pasted_page_count
                )
            )

    def paste_copied_rects_to_all_pages(
        self,
    ):
        if not self.image_paths:
            self.status_label.setText(
                self.tr(
                    "貼り付け先の画像がありません。"
                )
            )
            return

        if not self.preview_area.copied_rects:
            self.status_label.setText(
                self.tr(
                    "先に切り抜き枠をコピーしてください。"
                )
            )
            return

        source_page_index = -1

        # まず、コピー時のページ番号と画像パスの両方が
        # 現在も一致しているか確認する
        saved_source_index = (
            self.copied_rects_source_page_index
        )

        saved_source_path = (
            self.copied_rects_source_image_path
        )

        if (
            0 <= saved_source_index
            < len(self.image_paths)
            and saved_source_path is not None
            and self.image_paths[
                saved_source_index
            ] == saved_source_path
        ):
            source_page_index = (
                saved_source_index
            )

        # コピー後にページ削除などで番号が変わった場合は、
        # 画像パスからコピー元を探し直す
        elif (
            saved_source_path is not None
            and saved_source_path
            in self.image_paths
        ):
            source_page_index = (
                self.image_paths.index(
                    saved_source_path
                )
            )

        target_rows = [
            row
            for row in range(
                len(self.image_paths)
            )
            if row != source_page_index
        ]

        if not target_rows:
            self.status_label.setText(
                self.tr(
                    "貼り付け先の画像がありません。"
                )
            )
            return

        pasted_page_count = (
            self.paste_copied_rects_to_page_rows(
                target_rows
            )
        )

        if pasted_page_count > 0:
            self.status_label.setText(
                self.tr(
                    "{count}画像へ"
                    "貼り付けました。"
                ).format(
                    count=pasted_page_count
                )
            )



    def record_page_rect_undo_state(
        self,
        page_index,
        canvas,
        before_state=None,
        after_state=None,
    ):
        """指定ページとキャンバスの編集状態を履歴へ登録する。"""

        # 一括貼り付け中は通常の枠編集として登録しない
        if self.bulk_paste_in_progress:
            return False

        if (
            type(page_index) is not int
            or not 0 <= page_index < len(self.image_paths)
        ):
            return False

        if canvas is None:
            return False

        # 編集前状態が指定されていない場合は
        # 従来どおりキャンバスのUndo履歴から取得する
        if before_state is None:
            if not canvas.undo_stack:
                return False

            before_state = canvas.undo_stack[-1]

        if not isinstance(before_state, dict):
            return False

        if (
            after_state is not None
            and not isinstance(after_state, dict)
        ):
            return False

        import copy
        import uuid

        # 編集前・編集後の状態を独立させる
        before_state = copy.deepcopy(
            before_state
        )

        if after_state is not None:
            after_state = copy.deepcopy(
                after_state
            )

        page_item = self.page_list.item(
            page_index
        )

        if page_item is None:
            return False

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        page_id = page_item.data(
            page_id_role
        )

        if not page_id:
            page_id = uuid.uuid4().hex

            page_item.setData(
                page_id_role,
                page_id,
            )

        # 同じページの直前の編集結果を確定する
        previous_entry = self.undo_history.peek_undo()

        if (
            previous_entry is not None
            and previous_entry.get("type") == "rect_edit"
            and previous_entry.get("page_id") == page_id
            and previous_entry.get("after") is None
        ):
            previous_entry["after"] = copy.deepcopy(
                before_state
            )

            print(
                "[UNDO SNAPSHOT COMPLETED] "
                f"after={len(previous_entry['after']['rects'])}"
            )

        entry = {
            "type": "rect_edit",
            "page_id": page_id,
            "page_index": page_index,
            "image_path": self.image_paths[page_index],
            "before": before_state,
        }

        # 編集後状態が指定されている場合は
        # 編集前・編集後の状態を同時に登録する
        if after_state is not None:
            entry["after"] = after_state

        self._canvas_undo_events.append(
            entry
        )

        if len(self._canvas_undo_events) > 30:
            self._canvas_undo_events.pop(0)

        # 共通Undo履歴にも登録する
        self.undo_history.record(
            copy.deepcopy(
                self._canvas_undo_events[-1]
            )
        )

        latest_entry = self.undo_history.peek_undo()

        print(
            "[UNDO HISTORY RECORD]",
            latest_entry["type"],
        )

        self.update_edit_menu_state()

        return True


    def get_page_edit_state(self, page_index):
        """指定ページの保存済み編集状態を取得する。"""
        if not (
            0 <= page_index < len(self.image_paths)
        ):
            return None

        import copy

        return copy.deepcopy(
            {
                "rects": self.page_rects.get(
                    page_index, []
                ),
                "angles": self.page_angles.get(
                    page_index, []
                ),
                "aspect_modes": self.page_aspect_modes.get(
                    page_index, []
                ),
                "group_ids": self.page_group_ids.get(
                    page_index, []
                ),
                "mosaic_rects": self.page_mosaic_rects.get(
                    page_index, []
                ),
                "mosaic_angles": self.page_mosaic_angles.get(
                    page_index, []
                ),
            }
        )

    def save_page_edit_state(self, page_index, canvas):
        """指定ページに指定キャンバスの編集状態を保存する。"""

        if not (
            0 <= page_index < len(self.image_paths)
        ):
            return False

        import copy

        state = canvas.capture_edit_state()

        # 通常枠は元のリスト・タプル形式を保持する
        self.page_rects[page_index] = copy.deepcopy(
            canvas.rects
        )

        self.page_angles[page_index] = state["angles"]
        self.page_aspect_modes[page_index] = state[
            "aspect_modes"
        ]
        self.page_group_ids[page_index] = state[
            "group_ids"
        ]
        self.page_mosaic_rects[page_index] = state[
            "mosaic_rects"
        ]
        self.page_mosaic_angles[page_index] = state[
            "mosaic_angles"
        ]

        return True


    def sync_multi_page_edit_state(self, page_index, canvas):
        """複数枚表示側の編集状態を保存・同期する。"""
        if not self.save_page_edit_state(
            page_index,
            canvas,
        ):
            return False

        # 現在選択中のページと異なる場合は、
        # 1枚表示側のキャンバスを変更しない
        if page_index != self.current_page_index:
            return True

        state = self.get_page_edit_state(
            page_index
        )

        if state is None:
            return False

        # 同期中の信号による意図しない処理を防ぐ
        previous_blocked = (
            self.preview_area.blockSignals(True)
        )

        try:
            self.preview_area.restore_edit_state(
                state
            )
        finally:
            self.preview_area.blockSignals(
                previous_blocked
            )

        return True


    def is_registered_multi_page_canvas(
        self,
        page_index,
        page_id,
        canvas,
    ):
        """現在有効なページとキャンバスの組み合わせを確認する。"""

        # 1枚表示中に届いた古い通知は処理しない
        if (
            self.central_view_stack.currentWidget()
            is not self.multi_page_scroll
        ):
            return False

        # ページ番号の有効性を確認する
        if (
            type(page_index) is not int
            or not 0 <= page_index < len(self.image_paths)
        ):
            return False

        # ページ固有IDが存在することを確認する
        if (
            not isinstance(page_id, str)
            or not page_id
        ):
            return False

        page_item = self.page_list.item(
            page_index
        )

        if page_item is None:
            return False

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        # 同じページ番号でも別の画像なら処理しない
        if page_item.data(page_id_role) != page_id:
            return False

        # 古いキャンバスからの通知を拒否する
        if canvas is None:
            return False

        current_canvas = (
            self.multi_page_overview.get_page_canvas(
                page_index
            )
        )

        if current_canvas is not canvas:
            return False

        return True

    def is_registered_multi_page_history_available(
        self,
        page_index,
        page_id,
        canvas,
        action,
    ):
        """複数枚表示側で共通Undo/Redoを利用できるか判定する。"""

        if not self.is_registered_multi_page_canvas(
            page_index,
            page_id,
            canvas,
        ):
            return False

        if self.bulk_paste_in_progress:
            return False

        if action == "undo":
            entry = self.undo_history.peek_undo()

        elif action == "redo":
            entry = self.undo_history.peek_redo()

        else:
            return False

        if not isinstance(entry, dict):
            return False

        operation_type = entry.get("type")

        # 共通履歴に登録されているページ操作
        if operation_type in (
            "page_delete",
            "bulk_paste",
        ):
            return True

        # 通常の枠編集は履歴が確定している場合のみ有効
        return (
            operation_type == "rect_edit"
            and isinstance(entry.get("before"), dict)
            and isinstance(entry.get("after"), dict)
            and bool(entry.get("page_id"))
        )

    def dispatch_registered_multi_page_history_action(
        self,
        page_index,
        page_id,
        canvas,
        action,
    ):
        """複数枚表示側のUndo/Redoを共通処理へ渡す。"""

        if not self.is_registered_multi_page_canvas(
            page_index,
            page_id,
            canvas,
        ):
            # 無効なキャンバスの個別履歴を実行させない
            return True

        if self.bulk_paste_in_progress:
            return True

        if action == "undo":
            self.undo_with_page_fallback()

        elif action == "redo":
            self.redo_with_page_fallback()

        # PhotoCanvas側の個別Undo/Redoへ処理を渡さない
        return True

    def refresh_multi_page_canvas_from_saved_state(
        self,
        page_index,
    ):
        """保存済み編集状態を複数枚表示側へ反映する。"""

        # 複数枚表示中でなければ更新する必要はない
        if (
            self.central_view_stack.currentWidget()
            is not self.multi_page_scroll
        ):
            return True

        if (
            type(page_index) is not int
            or not 0 <= page_index < len(self.image_paths)
        ):
            return False

        canvas = self.multi_page_overview.get_page_canvas(
            page_index
        )

        # 閲覧専用ページなど、編集用キャンバスが
        # 存在しない場合は更新不要
        if canvas is None:
            return True

        page_item = self.page_list.item(
            page_index
        )

        if page_item is None:
            return False

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        page_id = page_item.data(
            page_id_role
        )

        # 現在登録されているキャンバスであることを確認
        if not self.is_registered_multi_page_canvas(
            page_index,
            page_id,
            canvas,
        ):
            return False

        state = self.get_page_edit_state(
            page_index
        )

        if not isinstance(state, dict):
            return False

        # 復元処理を新しい編集として扱わないようにする
        previous_blocked = canvas.blockSignals(
            True
        )

        try:
            canvas.restore_edit_state(
                state
            )

        finally:
            canvas.blockSignals(
                previous_blocked
            )

        # 復元前の個別履歴や未確定状態を残さない
        canvas.undo_stack.clear()
        canvas.redo_stack.clear()

        canvas._pending_multi_page_undo_state = None

        return True

    def finalize_registered_multi_page_undo_state(
        self,
        page_index,
        page_id,
        canvas,
    ):
        """複数枚表示側の編集が完了したときにUndo履歴を確定する。"""

        # 現在登録されているキャンバスであることを確認
        if not self.is_registered_multi_page_canvas(
            page_index,
            page_id,
            canvas,
        ):
            return False

        if self.bulk_paste_in_progress:
            return False

        pending = getattr(
            canvas,
            "_pending_multi_page_undo_state",
            None,
        )

        # 編集前状態がない場合は履歴を登録しない
        if pending is None:
            return True

        if not isinstance(pending, dict):
            return False

        if pending.get("page_id") != page_id:
            return False

        before_state = pending.get(
            "before"
        )

        if not isinstance(before_state, dict):
            return False

        # 編集後の状態を取得する
        after_state = canvas.capture_edit_state()

        if not isinstance(after_state, dict):
            return False

        # 編集前後に変化がなければ履歴を登録しない
        if before_state == after_state:
            canvas._pending_multi_page_undo_state = None
            return True

        # 編集前・編集後の状態を共通Undo履歴へ登録する
        recorded = self.record_page_rect_undo_state(
            page_index,
            canvas,
            before_state=before_state,
            after_state=after_state,
        )

        if not recorded:
            return False

        # 登録成功後に一時保持していた状態を解除する
        canvas._pending_multi_page_undo_state = None

        # 非表示の1枚表示側に残っている
        # 古い個別履歴を誤って実行させない
        self.preview_area.undo_stack.clear()
        self.preview_area.redo_stack.clear()

        # 従来方式の一括貼り付け履歴も整理する
        self.clear_bulk_paste_undo_on_rect_change()

        # 履歴整理後のメニュー有効状態を更新する
        self.update_edit_menu_state()

        return True

    def record_registered_multi_page_undo_state(
        self,
        page_index,
        page_id,
        canvas,
    ):
        """複数枚表示側の編集前状態を履歴登録のため一時保持する。"""

        if not self.is_registered_multi_page_canvas(
            page_index,
            page_id,
            canvas,
        ):
            return False

        if self.bulk_paste_in_progress:
            return False

        if not canvas.undo_stack:
            return False

        import copy

        before_state = copy.deepcopy(
            canvas.undo_stack[-1]
        )

        if not isinstance(before_state, dict):
            return False

        # 実際の編集が完了するまで共通履歴には登録しない
        canvas._pending_multi_page_undo_state = {
            "page_id": page_id,
            "before": before_state,
        }

        # 編集前状態の一時保持に成功したため、
        # 複数枚表示側の個別履歴は残さない
        canvas.undo_stack.clear()
        canvas.redo_stack.clear()

        return True


    def sync_registered_multi_page_edit_state(
        self,
        page_index,
        page_id,
        canvas,
    ):
        """現在有効なページとキャンバスだけを同期する。"""

        if not self.is_registered_multi_page_canvas(
            page_index,
            page_id,
            canvas,
        ):
            return False

        # すべての安全確認が通った場合のみ同期する
        if not self.sync_multi_page_edit_state(
            page_index,
            canvas,
        ):
            return False

        # 編集状態の保存・同期に成功した場合のみ、
        # プロジェクトを未保存状態として扱う
        self.mark_project_modified()

        # 編集データの同期成功後にUndo履歴を確定する
        history_finalized = (
            self.finalize_registered_multi_page_undo_state(
                page_index,
                page_id,
                canvas,
            )
        )

        if not history_finalized:
            print(
                "[MULTI PAGE UNDO FINALIZE FAILED] "
                f"page={page_index} "
                f"page_id={page_id}"
            )

        if page_index == self.current_page_index:
            import copy

            # 現在ページの表示用データも同期する
            self.detected_rects = copy.deepcopy(
                self.preview_area.rects
            )

            # 左側のサムネイルと枠数表示を更新する
            self.update_current_page_list_item_text()

            # 右側の切り抜きプレビューを更新する
            self.update_crop_preview()

        else:
            # 別ページを編集した場合は、
            # 対象ページのサムネイルだけを更新する
            self.update_page_thumbnail_overlay(
                page_index
            )

            self.update_export_button_state()

        return history_finalized


    def save_current_page_rects(self):
        if not self.save_page_edit_state(
            self.current_page_index,
            self.preview_area,
        ):
            return

        self.update_current_page_list_item_text()



    def build_project_data(self):
        self.save_current_page_rects()

        pages = []

        for page_index, image_path in enumerate(
            self.image_paths
        ):
            rects = self.page_rects.get(
                page_index,
                [],
            )

            angles = self.page_angles.get(
                page_index,
                [],
            )

            aspect_modes = (
                self.page_aspect_modes.get(
                    page_index,
                    [],
                )
            )

            group_ids = (
                self.page_group_ids.get(
                    page_index,
                    [],
                )
            )

            mosaic_rects = (
                self.page_mosaic_rects.get(
                    page_index,
                    [],
                )
            )

            mosaic_angles = (
                self.page_mosaic_angles.get(
                    page_index,
                    [],
                )
            )

            if (
                page_index
                < len(self.page_export_enabled)
            ):
                export_enabled = bool(
                    self.page_export_enabled[
                        page_index
                    ]
                )
            else:
                export_enabled = True

            # プロジェクト保存時にもページ固有IDを保持
            import uuid

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            page_item = self.page_list.item(page_index)

            page_id = (
                page_item.data(page_id_role)
                if page_item is not None
                else None
            )

            if not page_id:
                page_id = uuid.uuid4().hex

                if page_item is not None:
                    page_item.setData(
                        page_id_role,
                        page_id,
                    )

            pages.append(
                {
                    "image_path": image_path,
                    "page_id": page_id,
                    "rects": [
                        list(rect)
                        for rect in rects
                    ],
                    "angles": list(angles),
                    "aspect_modes": [
                        str(mode)
                        for mode in aspect_modes
                    ],
                    "group_ids": list(
                        group_ids
                    ),
                    "mosaic_rects": [
                        list(rect)
                        for rect in mosaic_rects
                    ],
                    "mosaic_angles": list(
                        mosaic_angles
                    ),
                    "export_enabled": (
                        export_enabled
                    ),
                }
            )

        project_data = {
            "version": PROJECT_FORMAT_VERSION,
            "current_page_index": self.current_page_index,
            "pages": pages,
            "settings": {
                "dpi": self.dpi_spin.value(),
                "margin_mm": self.margin_spin.value(),
                "jpeg_quality": (
                    self.jpeg_quality_spin.value()
                ),
            },
        }

        return project_data

    def restore_current_page_aspect_modes(
        self,
    ):
        saved_modes = (
            self.page_aspect_modes.get(
                self.current_page_index,
                [],
            )
        )

        self.preview_area.rect_aspect_modes = [
            str(mode)
            for mode in saved_modes
        ]

        while (
            len(
                self.preview_area.rect_aspect_modes
            )
            < len(self.preview_area.rects)
        ):
            self.preview_area.rect_aspect_modes.append(
                "free"
            )

        if (
            len(
                self.preview_area.rect_aspect_modes
            )
            > len(self.preview_area.rects)
        ):
            self.preview_area.rect_aspect_modes = (
                self.preview_area.rect_aspect_modes[
                    :len(self.preview_area.rects)
                ]
            )

    def restore_current_page_mosaic_rects(
        self,
    ):
        if self.current_page_index < 0:
            self.preview_area.mosaic_rects = []
            self.preview_area.mosaic_rect_angles = []
            self.preview_area.selected_mosaic_rect = -1
            return

        saved_mosaic_rects = (
            self.page_mosaic_rects.get(
                self.current_page_index,
                [],
            )
        )

        saved_mosaic_angles = (
            self.page_mosaic_angles.get(
                self.current_page_index,
                [],
            )
        )

        self.preview_area.mosaic_rects = [
            tuple(rect)
            for rect in saved_mosaic_rects
        ]

        self.preview_area.mosaic_rect_angles = [
            float(angle)
            for angle in saved_mosaic_angles
        ]

        # 旧プロジェクトには角度情報がないため、
        # 足りない分は0度で補完する。
        while (
            len(
                self.preview_area.mosaic_rect_angles
            )
            < len(
                self.preview_area.mosaic_rects
            )
        ):
            self.preview_area.mosaic_rect_angles.append(
                0.0
            )

        if (
            len(
                self.preview_area.mosaic_rect_angles
            )
            > len(
                self.preview_area.mosaic_rects
            )
        ):
            self.preview_area.mosaic_rect_angles = (
                self.preview_area.mosaic_rect_angles[
                    :len(
                        self.preview_area.mosaic_rects
                    )
                ]
            )

        self.preview_area.selected_mosaic_rect = -1
        self.preview_area.adding_mosaic_rect = False
        self.preview_area.mosaic_dragging = False
        self.preview_area.mosaic_drag_undo_saved = False
        self.preview_area.mosaic_resizing = False
        self.preview_area.mosaic_resize_handle = None
        self.preview_area.mosaic_resize_start_rect = None
        self.preview_area.mosaic_resize_undo_saved = False

        self.preview_area.mosaic_rotating = False
        self.preview_area.mosaic_rotation_start_pointer_angle = (
            None
        )
        self.preview_area.mosaic_rotation_start_rect_angle = (
            0.0
        )
        self.preview_area.mosaic_rotation_undo_saved = False
        self.preview_area.mosaic_rotation_changed = False
        self.preview_area.hover_mosaic_rotate_handle = False

        self.preview_area.update()

    def read_recovery_data(
        self,
        recovery_path,
    ):
        try:
            with open(
                recovery_path,
                "r",
                encoding="utf-8",
            ) as file:
                recovery_data = json.load(
                    file
                )

        except Exception as e:
            print(
                "Recovery読み込みエラー: "
                f"{recovery_path}: {e}"
            )
            return None

        if not isinstance(
            recovery_data,
            dict,
        ):
            print(
                "Recovery形式エラー: "
                f"{recovery_path}"
            )
            return None

        recovery_format_version = (
            recovery_data.get(
                "recovery_format_version"
            )
        )

        if (
            isinstance(
                recovery_format_version,
                bool,
            )
            or not isinstance(
                recovery_format_version,
                int,
            )
        ):
            print(
                "Recoveryバージョンエラー: "
                f"{recovery_path}"
            )
            return None

        if (
            recovery_format_version
            != RECOVERY_FORMAT_VERSION
        ):
            print(
                "未対応Recovery形式: "
                f"{recovery_path} "
                f"(version "
                f"{recovery_format_version})"
            )
            return None

        project_data = recovery_data.get(
            "project_data"
        )

        if not isinstance(
            project_data,
            dict,
        ):
            print(
                "Recoveryプロジェクトデータエラー: "
                f"{recovery_path}"
            )
            return None

        return recovery_data

    def check_for_recovery_files(self):
        try:
            recovery_files = sorted(
                self.recovery_dir.glob(
                    "recovery_*.json"
                ),
                key=lambda path: (
                    path.stat().st_mtime
                ),
                reverse=True,
            )

        except Exception as e:
            print(
                "Recovery検索エラー: "
                f"{e}"
            )
            return

        recovery_files = [
            path
            for path in recovery_files
            if path
            != self.recovery_file_path
        ]

        # 有効なRecovery候補をすべて収集する
        valid_recovery_candidates = []

        for candidate_path in recovery_files:
            candidate_data = (
                self.read_recovery_data(
                    candidate_path
                )
            )

            if candidate_data is None:
                continue

            valid_recovery_candidates.append(
                (
                    candidate_path,
                    candidate_data,
                )
            )

        if not valid_recovery_candidates:
            return

        # 複数のRecoveryがある場合は選択してもらう
        if len(valid_recovery_candidates) > 1:
            recovery_labels = []

            for candidate_path, candidate_data in (
                valid_recovery_candidates
            ):
                saved_at = candidate_data.get(
                    "saved_at"
                )

                if isinstance(saved_at, (int, float)):
                    saved_at_text = time.strftime(
                        "%Y/%m/%d %H:%M:%S",
                        time.localtime(saved_at),
                    )
                else:
                    saved_at_text = self.tr(
                        "日時不明"
                    )

                source_path = candidate_data.get(
                    "source_project_path"
                )

                if source_path:
                    project_name = Path(
                        source_path
                    ).name
                else:
                    project_name = self.tr(
                        "未保存の作業"
                    )

                recovery_labels.append(
                    f"{saved_at_text} | "
                    f"{project_name} | "
                    f"{candidate_path.name}"
                )

            selected_label, accepted = (
                QInputDialog.getItem(
                    self,
                    self.tr("復元する作業の選択"),
                    self.tr(
                        "復元する作業を選択してください。\n"
                        "選択しなかったデータは削除されません。"
                    ),
                    recovery_labels,
                    0,
                    False,
                )
            )

            if not accepted:
                return

            selected_index = (
                recovery_labels.index(
                    selected_label
                )
            )

            recovery_path, recovery_data = (
                valid_recovery_candidates[
                    selected_index
                ]
            )

        else:
            recovery_path, recovery_data = (
                valid_recovery_candidates[0]
            )

        project_data = recovery_data.get(
            "project_data"
        )

        message_box = QMessageBox(
            self
        )

        message_box.setIcon(
            QMessageBox.Icon.Warning
        )

        message_box.setWindowTitle(
            self.tr(
                "作業の復元"
            )
        )

        message_box.setText(
            self.tr(
                "前回の自動保存データが"
                "見つかりました。\n\n"
                "前回の作業が正常に終了しなかった"
                "可能性があります。"
            )
        )

        message_box.setInformativeText(
            self.tr(
                "自動保存された作業を"
                "復元しますか？"
            )
        )

        restore_button = (
            message_box.addButton(
                self.tr(
                    "復元する"
                ),
                QMessageBox.ButtonRole.AcceptRole,
            )
        )

        discard_button = (
            message_box.addButton(
                self.tr(
                    "破棄する"
                ),
                QMessageBox.ButtonRole.DestructiveRole,
            )
        )

        message_box.addButton(
            self.tr(
                "キャンセル"
            ),
            QMessageBox.ButtonRole.RejectRole,
        )

        message_box.exec()

        clicked_button = (
            message_box.clickedButton()
        )

        if clicked_button is restore_button:
            self.restore_recovery_file(
                recovery_path,
                project_data,
            )
            return

        if clicked_button is discard_button:
            try:
                recovery_path.unlink()

            except Exception as e:
                print(
                    "Recovery削除エラー: "
                    f"{e}"
                )

    def restore_recovery_file(
        self,
        recovery_path,
        project_data,
    ):
        pages = project_data.get(
            "pages",
            [],
        )

        missing_image_paths = []

        for page in pages:
            if not isinstance(
                page,
                dict,
            ):
                continue

            image_path = page.get(
                "image_path"
            )

            if not image_path:
                continue

            if not Path(
                image_path
            ).exists():
                missing_image_paths.append(
                    image_path
                )

        if missing_image_paths:
            QMessageBox.warning(
                self,
                self.tr(
                    "元画像が見つかりません"
                ),
                self.tr(
                    "自動保存データは見つかりましたが、"
                    "元画像の一部が見つからないため"
                    "復元できませんでした。\n\n"
                    "元画像を元の場所へ戻してから、"
                    "もう一度復元してください。\n\n"
                    "Recoveryデータは削除されません。"
                ),
            )

            self.status_label.setText(
                self.tr(
                    "❌ 元画像が見つからないため復元できません"
                )
            )
            return

        temporary_project_path = (
            self.recovery_dir
            / (
                "restore_"
                f"{os.getpid()}.acsp.json"
            )
        )

        try:
            self.write_project_file_safely(
                temporary_project_path,
                project_data,
            )

            self.load_project(
                file_path=str(
                    temporary_project_path
                )
            )

            recovery_loaded = (
                self.current_project_path
                == str(
                    temporary_project_path
                )
            )

            if not recovery_loaded:
                return

            self.current_project_path = None
            self.project_modified = True

            try:
                recovery_path.unlink()

            except Exception as e:
                print(
                    "Recovery削除エラー: "
                    f"{e}"
                )

            self.autosave_last_snapshot = None

            self.status_label.setText(
                self.tr(
                    "✅ 自動保存から作業を復元しました"
                )
            )

        except Exception as e:
            print(
                "Recovery復元エラー: "
                f"{e}"
            )

            self.status_label.setText(
                self.tr(
                    "❌ 自動保存からの復元に失敗しました"
                )
            )

        finally:
            if temporary_project_path.exists():
                try:
                    temporary_project_path.unlink()

                except Exception:
                    pass

    def clear_recovery_file(self):
        recovery_path = getattr(
            self,
            "recovery_file_path",
            None,
        )

        if (
            recovery_path is not None
            and recovery_path.exists()
        ):
            try:
                recovery_path.unlink()

            except Exception as e:
                print(
                    "Recoveryファイル削除エラー: "
                    f"{e}"
                )

        self.autosave_last_snapshot = None

    def perform_autosave(self):
        if not self.project_modified:
            return

        if not self.image_paths:
            return

        if self.detection_running:
            return

        if self.export_running:
            return

        if self.bulk_paste_in_progress:
            return

        try:
            project_data = (
                self.build_project_data()
            )

            snapshot = json.dumps(
                project_data,
                ensure_ascii=False,
                sort_keys=True,
                separators=(
                    ",",
                    ":",
                ),
            )

            if (
                snapshot
                == self.autosave_last_snapshot
            ):
                return

            recovery_data = {
                "recovery_format_version": (
                    RECOVERY_FORMAT_VERSION
                ),
                "saved_at": time.time(),
                "source_project_path": (
                    self.current_project_path
                ),
                "project_data": project_data,
            }

            self.write_project_file_safely(
                self.recovery_file_path,
                recovery_data,
            )

            self.autosave_last_snapshot = (
                snapshot
            )

        except Exception as e:
            print(
                "Auto Saveエラー: "
                f"{e}"
            )

    def write_project_file_safely(
        self,
        file_path,
        project_data,
    ):
        target_path = Path(
            file_path
        )

        target_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        temp_path = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target_path.parent,
                prefix=(
                    f".{target_path.name}."
                ),
                suffix=".tmp",
                delete=False,
            ) as temp_file:
                temp_path = Path(
                    temp_file.name
                )

                json.dump(
                    project_data,
                    temp_file,
                    ensure_ascii=False,
                    indent=2,
                )

                temp_file.flush()

                os.fsync(
                    temp_file.fileno()
                )

            os.replace(
                temp_path,
                target_path,
            )

        except Exception:
            if (
                temp_path is not None
                and temp_path.exists()
            ):
                try:
                    temp_path.unlink()
                except Exception:
                    pass

            raise

    def save_project(self):
        project_data = self.build_project_data()

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr(
                "作業を保存"
            ),
            "",
            "AlbumCrop Studio Project (*.acsp.json)",
        )

        if not file_path:
            return

        if not file_path.lower().endswith(
            ".acsp.json"
        ):
            file_path += ".acsp.json"

        project_path = Path(file_path)

        if project_path.exists():
            message_box = QMessageBox(
                self
            )

            message_box.setIcon(
                QMessageBox.Icon.Warning
            )

            message_box.setWindowTitle(
                self.tr(
                    "上書き確認"
                )
            )

            message_box.setText(
                self.tr(
                    "同じ名前のプロジェクトファイルが"
                    "すでに存在します。\n\n"
                    "上書きしますか？"
                )
            )

            message_box.setStandardButtons(
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel
            )

            message_box.setDefaultButton(
                QMessageBox.StandardButton.Cancel
            )

            message_box.button(
                QMessageBox.StandardButton.Yes
            ).setText(
                self.tr("上書き")
            )

            message_box.button(
                QMessageBox.StandardButton.Cancel
            ).setText(
                self.tr("キャンセル")
            )

            reply = message_box.exec()

            if reply != QMessageBox.StandardButton.Yes:
                self.status_label.setText(
                    self.tr(
                        "プロジェクト保存をキャンセルしました"
                    )
                )
                return

        try:
            self.write_project_file_safely(
                file_path,
                project_data,
            )

            self.current_project_path = file_path
            self.project_modified = False

            self.clear_recovery_file()

            self.status_label.setText(
                self.tr(
                    "✅ 作業を保存しました"
                )
            )

        except Exception as e:
            print(
                f"プロジェクト保存エラー: {e}"
            )

            self.status_label.setText(
                self.tr(
                    "❌ 作業の保存に失敗しました"
                )
            )

    def save_project_overwrite(self):
        # まだ保存先が決まっていない場合は
        # 従来の「作業を保存」を使う
        if not self.current_project_path:
            self.save_project()
            return

        project_data = self.build_project_data()

        try:
            self.write_project_file_safely(
                self.current_project_path,
                project_data,
            )

            self.project_modified = False

            self.clear_recovery_file()

            self.status_label.setText(
                self.tr(
                    "✅ 作業を上書き保存しました"
                )
            )

        except Exception as e:
            print(
                f"プロジェクト上書き保存エラー: {e}"
            )

            self.status_label.setText(
                self.tr(
                    "❌ 作業の上書き保存に失敗しました"
                )
            )

    def load_project(
        self,
        checked=False,
        file_path=None,
    ):
        if not self.confirm_discard_changes():
            return

        if file_path is None:
            file_path, _ = (
                QFileDialog.getOpenFileName(
                    self,
                    self.tr(
                        "作業を開く"
                    ),
                    "",
                    (
                        "AlbumCrop Studio Project "
                        "(*.acsp.json)"
                    ),
                )
            )

        if not file_path:
            return

        try:
            with open(
                file_path,
                "r",
                encoding="utf-8",
            ) as file:
                project_data = json.load(file)

        except Exception as e:
            print(
                f"プロジェクト読み込みエラー: {e}"
            )

            QMessageBox.warning(
                self,
                self.tr(
                    "作業の読み込みエラー"
                ),
                self.tr(
                    "プロジェクトファイルを"
                    "読み込めませんでした。\n\n"
                    "ファイルが破損しているか、"
                    "正しいAlbumCrop Studio"
                    "プロジェクトではない"
                    "可能性があります。"
                ),
            )

            self.status_label.setText(
                self.tr(
                    "❌ 作業の読み込みに失敗しました"
                )
            )
            return

        raw_project_version = project_data.get(
            "version",
            1,
        )

        if isinstance(
            raw_project_version,
            bool,
        ):
            project_version = None

        elif isinstance(
            raw_project_version,
            int,
        ):
            project_version = raw_project_version

        elif (
            isinstance(
                raw_project_version,
                str,
            )
            and raw_project_version.isdigit()
        ):
            project_version = int(
                raw_project_version
            )

        else:
            project_version = None

        if (
            project_version is None
            or project_version
            < MIN_SUPPORTED_PROJECT_FORMAT_VERSION
        ):
            QMessageBox.warning(
                self,
                self.tr(
                    "プロジェクト形式エラー"
                ),
                self.tr(
                    "このプロジェクトファイルの"
                    "形式バージョンを認識できません。\n\n"
                    "ファイルが破損している可能性があるため、"
                    "読み込みを中止しました。"
                ),
            )

            self.status_label.setText(
                self.tr(
                    "❌ プロジェクト形式を認識できません"
                )
            )
            return

        if (
            project_version
            > PROJECT_FORMAT_VERSION
        ):
            QMessageBox.warning(
                self,
                self.tr(
                    "新しいプロジェクト形式"
                ),
                self.tr(
                    "このプロジェクトは、"
                    "現在のAlbumCrop Studioより"
                    "新しい形式で保存されています。\n\n"
                    "プロジェクト形式: {project_version}\n"
                    "対応形式: {supported_version}まで\n\n"
                    "データを保護するため、"
                    "読み込みを中止しました。"
                ).format(
                    project_version=project_version,
                    supported_version=(
                        PROJECT_FORMAT_VERSION
                    ),
                ),
            )

            self.status_label.setText(
                self.tr(
                    "❌ 新しい形式のプロジェクトは開けません"
                )
            )
            return

        pages = project_data.get(
            "pages",
            [],
        )

        if not pages:
            self.status_label.setText(
                self.tr(
                    "❌ プロジェクトに画像がありません"
                )
            )
            return

        # ---------------------------------
        # Free版のプロジェクトページ数制限
        # ---------------------------------
        max_pages = get_max_pages()

        if (
            max_pages is not None
            and len(pages) > max_pages
        ):
            QMessageBox.information(
                self,
                self.tr(
                    "Free版のページ数制限"
                ),
                self.tr(
                    "このプロジェクトには"
                    "{page_count}ページ含まれています。\n\n"
                    "AlbumCrop Studio Freeで"
                    "開けるプロジェクトは"
                    "最大{max_pages}ページまでです。\n\n"
                    "プロジェクトの内容を保護するため、"
                    "読み込みを中止しました。"
                ).format(
                    page_count=len(pages),
                    max_pages=max_pages,
                ),
            )

            self.status_label.setText(
                self.tr(
                    "プロジェクトを開けません: "
                    "{page_count}ページ"
                ).format(
                    page_count=len(pages)
                )
            )

            return

        # 元画像がすべて存在するか確認
        missing_files = []

        for page_data in pages:
            image_path = page_data.get(
                "image_path",
                "",
            )

            if (
                not image_path
                or not Path(image_path).exists()
            ):
                missing_files.append(
                    image_path
                )

        if missing_files:
            missing_names = "\n".join(
                Path(path).name
                if path
                else self.tr(
                    "(ファイルパスなし)"
                )
                for path in missing_files[:10]
            )

            if len(missing_files) > 10:
                missing_names += (
                    "\n"
                    + self.tr(
                        "ほか {count} 件"
                    ).format(
                        count=(
                            len(missing_files)
                            - 10
                        )
                    )
                )

            QMessageBox.warning(
                self,
                self.tr(
                    "元画像が見つかりません"
                ),
                self.tr(
                    "プロジェクトで使用している"
                    "元画像が見つかりません。\n\n"
                    "{missing_names}\n\n"
                    "元画像を元の場所に戻してから、"
                    "もう一度プロジェクトを開いてください。"
                ).format(
                    missing_names=missing_names
                ),
            )

            self.status_label.setText(
                self.tr(
                    "❌ 元画像が見つかりません"
                )
            )
            return

        # プロジェクト切り替え前に
        # 古い複数枚表示キャンバスを無効化する
        self.set_central_view_mode("single")

        self.multi_page_overview.set_pages([])

        # 現在の状態をいったん初期化
        self.image_paths = []
        self.page_rects = {}
        self.page_angles = {}
        self.page_aspect_modes = {}
        self.page_group_ids = {}
        self.page_mosaic_rects = {}
        self.page_mosaic_angles = {}
        self.deleted_pages_stack = []
        self.page_export_enabled = []

        # 別プロジェクトの操作履歴を引き継がない
        self.undo_history.clear()
        self._canvas_undo_events.clear()
        self.preview_area.undo_stack.clear()
        self.preview_area.redo_stack.clear()

        # 旧方式の一括貼り付け履歴も初期化する
        self.bulk_paste_undo_state = None
        self.bulk_paste_redo_state = None

        self.page_list.clear()

        # 保存されたページ情報を復元
        for page_index, page_data in enumerate(
            pages
        ):
            image_path = page_data.get(
                "image_path",
                "",
            )

            rects = page_data.get(
                "rects",
                [],
            )

            angles = page_data.get(
                "angles",
                [],
            )

            aspect_modes = page_data.get(
                "aspect_modes",
                [],
            )

            group_ids = page_data.get(
                "group_ids",
                [],
            )

            mosaic_rects = page_data.get(
                "mosaic_rects",
                [],
            )

            mosaic_angles = page_data.get(
                "mosaic_angles",
                [],
            )

            normalized_aspect_modes = [
                str(mode)
                for mode in aspect_modes
            ]

            while (
                len(normalized_aspect_modes)
                < len(rects)
            ):
                normalized_aspect_modes.append(
                    "free"
                )

            if (
                len(normalized_aspect_modes)
                > len(rects)
            ):
                normalized_aspect_modes = (
                    normalized_aspect_modes[
                        :len(rects)
                    ]
                )

            normalized_group_ids = list(
                group_ids
            )

            while (
                len(normalized_group_ids)
                < len(rects)
            ):
                normalized_group_ids.append(
                    None
                )

            if (
                len(normalized_group_ids)
                > len(rects)
            ):
                normalized_group_ids = (
                    normalized_group_ids[
                        :len(rects)
                    ]
                )

            normalized_mosaic_angles = []

            for angle in mosaic_angles:
                try:
                    normalized_angle = float(
                        angle
                    )

                except (
                    TypeError,
                    ValueError,
                    OverflowError,
                ):
                    normalized_angle = 0.0

                if not math.isfinite(
                    normalized_angle
                ):
                    normalized_angle = 0.0

                normalized_mosaic_angles.append(
                    normalized_angle
                )

            while (
                len(normalized_mosaic_angles)
                < len(mosaic_rects)
            ):
                normalized_mosaic_angles.append(
                    0.0
                )

            if (
                len(normalized_mosaic_angles)
                > len(mosaic_rects)
            ):
                normalized_mosaic_angles = (
                    normalized_mosaic_angles[
                        :len(mosaic_rects)
                    ]
                )

            export_enabled = bool(
                page_data.get(
                    "export_enabled",
                    True,
                )
            )

            self.image_paths.append(
                image_path
            )

            self.page_export_enabled.append(
                export_enabled
            )

            self.page_rects[
                page_index
            ] = [
                tuple(rect)
                for rect in rects
            ]

            self.page_angles[
                page_index
            ] = list(
                angles
            )

            self.page_aspect_modes[
                page_index
            ] = list(
                normalized_aspect_modes
            )

            self.page_group_ids[
                page_index
            ] = list(
                normalized_group_ids
            )

            self.page_mosaic_rects[
                page_index
            ] = [
                tuple(rect)
                for rect in mosaic_rects
                if len(rect) >= 4
            ]

            self.page_mosaic_angles[
                page_index
            ] = list(
                normalized_mosaic_angles[
                    :len(
                        self.page_mosaic_rects[
                            page_index
                        ]
                    )
                ]
            )

            while (
                len(
                    self.page_mosaic_angles[
                        page_index
                    ]
                )
                < len(
                    self.page_mosaic_rects[
                        page_index
                    ]
                )
            ):
                self.page_mosaic_angles[
                    page_index
                ].append(
                    0.0
                )

            # サムネイルを作成
            item_name = Path(
                image_path
            ).name

            thumbnail = QPixmap()

            try:
                with Image.open(
                    image_path
                ) as pil_image:
                    pil_image = pil_image.convert(
                        "RGB"
                    )

                    pil_image.thumbnail(
                        (120, 90)
                    )

                    buffer = BytesIO()

                    pil_image.save(
                        buffer,
                        format="PNG",
                    )

                    thumbnail.loadFromData(
                        buffer.getvalue(),
                        "PNG",
                    )

            except Exception as e:
                print(
                    f"サムネイル作成エラー: "
                    f"{image_path} / {e}"
                )

            item = QListWidgetItem(
                QIcon(thumbnail),
                item_name,
            )

            item.setData(
                Qt.ItemDataRole.UserRole,
                export_enabled,
            )

            # 保存されたページ固有IDを復元する
            import uuid

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            page_id = page_data.get(
                "page_id"
            )

            # 古いプロジェクトにはIDがないため、
            # その場合は新しいIDを発行する
            if not isinstance(page_id, str) or not page_id:
                page_id = uuid.uuid4().hex

            item.setData(
                page_id_role,
                page_id,
            )

            self.page_list.addItem(
                item
            )

        # 設定を復元
        settings = project_data.get(
            "settings",
            {},
        )

        self.dpi_spin.setValue(
            int(
                settings.get(
                    "dpi",
                    Config.get_dpi(),
                )
            )
        )

        self.margin_spin.setValue(
            int(
                settings.get(
                    "margin_mm",
                    Config.get_margin_mm(),
                )
            )
        )

        self.jpeg_quality_spin.setValue(
            int(
                settings.get(
                    "jpeg_quality",
                    Config.get_jpeg_quality(),
                )
            )
        )

        # 保存時のページ位置を復元
        self.current_page_index = int(
            project_data.get(
                "current_page_index",
                0,
            )
        )

        if (
            self.current_page_index < 0
            or self.current_page_index
            >= len(self.image_paths)
        ):
            self.current_page_index = 0

        # 現在ページを表示
        self.load_image(
            self.image_paths[
                self.current_page_index
            ]
        )

        saved_rects = self.page_rects.get(
            self.current_page_index,
            [],
        )

        saved_group_ids = (
            self.page_group_ids.get(
                self.current_page_index,
                [],
            )
        )


        saved_angles = self.page_angles.get(
            self.current_page_index,
            [],
        )

        # プロジェクト内の保存データと編集用データを分離する
        import copy

        self.preview_area.set_rects(
            copy.deepcopy(saved_rects),
            group_ids=saved_group_ids,
        )

        self.preview_area.rect_angles = list(
            saved_angles
        )


        while len(
            self.preview_area.rect_angles
        ) < len(
            self.preview_area.rects
        ):
            self.preview_area.rect_angles.append(
                0.0
            )

        self.restore_current_page_aspect_modes()
        self.restore_current_page_mosaic_rects()

        self.detected_rects = list(
            saved_rects
        )

        self.page_list.setCurrentRow(
            self.current_page_index
        )

        self.delete_page_button.setEnabled(
            True
        )

        self.current_project_path = file_path
        self.project_modified = False

        self.status_label.setText(
            self.tr(
                "✅ 作業を読み込みました"
            )
        )

        self.update_crop_preview()
        self.update_page_label()
        self.apply_page_list_display_mode()
        self.preview_area.update()

        # ---------------------------------
        # プロジェクト読込後、
        # 全ページのサムネイルを再生成し、
        # 保存済み切り抜き枠を反映する
        # ---------------------------------
        self.start_thumbnail_generation(
            self.image_paths
        )

    def change_page_from_list(self, row):
        if row < 0:
            return

        if row >= len(self.image_paths):
            return

        if row == self.current_page_index:
            return

        self.save_current_page_rects()

        # ページを離れる前に編集後の状態を保存する
        entry = self.undo_history.peek_undo()

        if (
            entry is not None
            and entry.get("type") == "rect_edit"
            and entry.get("after") is None
        ):
            page_item = self.page_list.item(
                self.current_page_index
            )

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            if (
                page_item is not None
                and page_item.data(page_id_role)
                == entry.get("page_id")
            ):
                import copy

                entry["after"] = copy.deepcopy(
                    {
                        "rects": self.preview_area.rects,
                        "angles": self.preview_area.rect_angles,
                        "aspect_modes": self.preview_area.rect_aspect_modes,
                        "group_ids": self.preview_area.rect_group_ids,
                        "mosaic_rects": self.preview_area.mosaic_rects,
                        "mosaic_angles": self.preview_area.mosaic_rect_angles,
                    }
                )

                print(
                    "[UNDO PAGE SNAPSHOT] "
                    f"before={len(entry['before']['rects'])} "
                    f"after={len(entry['after']['rects'])}"
                )

        # 別ページの編集履歴を誤適用しないため、
        # 共通Undo完成までページ切り替え時に履歴をクリアする
        self.preview_area.undo_stack.clear()
        self.preview_area.redo_stack.clear()

        self.current_page_index = row

        self.load_image(
            self.image_paths[
                self.current_page_index
            ]
        )


        saved_rects = self.page_rects.get(
            self.current_page_index,
            [],
        )

        saved_group_ids = (
            self.page_group_ids.get(
                self.current_page_index,
                [],
            )
        )

        # 保存済みデータと表示用データの参照共有を防ぐ
        import copy

        self.preview_area.set_rects(
            copy.deepcopy(saved_rects),
            group_ids=saved_group_ids,
        )

        self.detected_rects = list(
            saved_rects
        )


        saved_angles = self.page_angles.get(
            self.current_page_index,
            [],
        )

        self.preview_area.rect_angles = list(
            saved_angles
        )

        while len(
            self.preview_area.rect_angles
        ) < len(
            self.preview_area.rects
        ):
            self.preview_area.rect_angles.append(
                0.0
            )

        self.restore_current_page_aspect_modes()
        self.restore_current_page_mosaic_rects()

        self.preview_area.update()

        self.update_current_rect_count_status()

        self.delete_page_button.setEnabled(
            True
        )

        self.update_crop_preview()
        self.update_page_label()

    def delete_current_page(
        self,
        row=None,
        record_history=True,
        rows=None,
    ):
        if isinstance(row, bool):
            row = None

        # Redoではページ固有IDから特定した
        # ページ番号を直接指定できるようにする
        if rows is not None:
            if (
                not isinstance(rows, (list, tuple))
                or not rows
                or any(
                    type(index) is not int
                    or index < 0
                    or index >= len(self.image_paths)
                    for index in rows
                )
                or len(set(rows)) != len(rows)
            ):
                print(
                    "[PAGE DELETE BLOCKED] invalid rows"
                )
                return

            selected_rows = sorted(
                rows,
                reverse=True,
            )

        elif row is not None:
            if (
                row < 0
                or row >= len(self.image_paths)
            ):
                return

            selected_rows = [
                row
            ]

        else:
            selected_items = (
                self.page_list.selectedItems()
            )

            if not selected_items:
                return

            selected_rows = sorted(
                {
                    self.page_list.row(
                        item
                    )
                    for item
                    in selected_items
                },
                reverse=True,
            )

        if not selected_rows:
            return

        self.save_current_page_rects()

        old_image_paths = list(
            self.image_paths
        )

        old_export_enabled = list(
            self.page_export_enabled
        )

        old_page_rects = dict(
            self.page_rects
        )

        old_page_angles = dict(
            self.page_angles
        )

        old_page_aspect_modes = dict(
            self.page_aspect_modes
        )

        old_page_group_ids = dict(
            self.page_group_ids
        )

        old_page_mosaic_rects = dict(
            self.page_mosaic_rects
        )

        old_page_mosaic_angles = dict(
            self.page_mosaic_angles
        )

        delete_row_set = set(
            selected_rows
        )

        # ---------------------------------
        # Undo用データを先にまとめて保存する
        # ---------------------------------
        deleted_group = []

        for delete_index in selected_rows:
            if (
                delete_index < 0
                or delete_index >= len(
                    old_image_paths
                )
            ):
                continue

            if (
                delete_index
                < len(old_export_enabled)
            ):
                deleted_export_enabled = (
                    old_export_enabled[
                        delete_index
                    ]
                )
            else:
                deleted_export_enabled = True

            # 削除するページの固有IDを取得する
            page_item = self.page_list.item(
                delete_index
            )

            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            deleted_page_id = (
                page_item.data(page_id_role)
                if page_item is not None
                else None
            )

            deleted_group.append(
                {
                    "index": delete_index,
                    "page_id": deleted_page_id,
                    "path": (
                        old_image_paths[
                            delete_index
                        ]
                    ),
                    "rects": list(
                        old_page_rects.get(
                            delete_index,
                            [],
                        )
                    ),
                    "angles": list(
                        old_page_angles.get(
                            delete_index,
                            [],
                        )
                    ),
                    "aspect_modes": list(
                        old_page_aspect_modes.get(
                            delete_index,
                            [],
                        )
                    ),
                    "group_ids": list(
                        old_page_group_ids.get(
                            delete_index,
                            [],
                        )
                    ),
                    "mosaic_rects": list(
                        old_page_mosaic_rects.get(
                            delete_index,
                            [],
                        )
                    ),
                    "mosaic_angles": list(
                        old_page_mosaic_angles.get(
                            delete_index,
                            [],
                        )
                    ),
                    "export_enabled": (
                        deleted_export_enabled
                    ),
                }
            )

        if not deleted_group:
            return

        # ページ番号が変化する前に、
        # 古い複数枚表示キャンバスを無効化する
        self.set_central_view_mode("single")

        self.multi_page_overview.set_pages([])

        deleting_all_pages = (
            len(delete_row_set)
            >= len(old_image_paths)
        )

        # ---------------------------------
        # 全ページ削除なら、
        # 不要になったサムネイル生成を止める
        # ---------------------------------
        if deleting_all_pages:
            self.thumbnail_pending_paths.clear()

            if (
                self.thumbnail_running
                and self.thumbnail_worker
                is not None
            ):
                self.thumbnail_worker.cancel()

        # ---------------------------------
        # 残すページの旧index → 新indexを
        # 一度だけ作成する
        # ---------------------------------
        index_map = {}

        new_image_paths = []
        new_export_enabled = []

        for old_index, image_path in enumerate(
            old_image_paths
        ):
            if old_index in delete_row_set:
                continue

            new_index = len(
                new_image_paths
            )

            index_map[
                old_index
            ] = new_index

            new_image_paths.append(
                image_path
            )

            if (
                old_index
                < len(old_export_enabled)
            ):
                new_export_enabled.append(
                    old_export_enabled[
                        old_index
                    ]
                )
            else:
                new_export_enabled.append(
                    True
                )

        # ---------------------------------
        # ページ別データも一度だけ再構築する
        # ---------------------------------
        self.page_rects = {
            new_index: list(
                old_page_rects.get(
                    old_index,
                    [],
                )
            )
            for old_index, new_index
            in index_map.items()
            if old_index in old_page_rects
        }

        self.page_angles = {
            new_index: list(
                old_page_angles.get(
                    old_index,
                    [],
                )
            )
            for old_index, new_index
            in index_map.items()
            if old_index in old_page_angles
        }

        self.page_aspect_modes = {
            new_index: list(
                old_page_aspect_modes.get(
                    old_index,
                    [],
                )
            )
            for old_index, new_index
            in index_map.items()
            if old_index in old_page_aspect_modes
        }

        self.page_group_ids = {
            new_index: list(
                old_page_group_ids.get(
                    old_index,
                    [],
                )
            )
            for old_index, new_index
            in index_map.items()
            if old_index in old_page_group_ids
        }

        self.page_mosaic_rects = {
            new_index: list(
                old_page_mosaic_rects.get(
                    old_index,
                    [],
                )
            )
            for old_index, new_index
            in index_map.items()
            if old_index in old_page_mosaic_rects
        }

        self.page_mosaic_angles = {
            new_index: list(
                old_page_mosaic_angles.get(
                    old_index,
                    [],
                )
            )
            for old_index, new_index
            in index_map.items()
            if old_index in old_page_mosaic_angles
        }

        self.image_paths = (
            new_image_paths
        )

        self.page_export_enabled = (
            new_export_enabled
        )

        # 削除していないページの書き出し進捗を保持し、
        # 新しいページ番号に付け替える
        old_export_page_progress = self.export_page_progress

        self.export_page_progress = {
            new_index: old_export_page_progress[old_index].copy()
            for old_index, new_index in index_map.items()
            if old_index in old_export_page_progress
        }

        # ---------------------------------
        # QListWidgetはSignalと描画を止めて
        # まとめて削除する
        # ---------------------------------
        self.page_list.blockSignals(
            True
        )

        self.page_list.setUpdatesEnabled(
            False
        )

        try:
            for delete_index in selected_rows:
                if (
                    0 <= delete_index
                    < self.page_list.count()
                ):
                    self.page_list.takeItem(
                        delete_index
                    )

        finally:
            self.page_list.setUpdatesEnabled(
                True
            )

            self.page_list.blockSignals(
                False
            )

        self.deleted_pages_stack.append(
            {
                "type": "group",
                "pages": deleted_group,
            }
        )


        # 通常の削除では共通履歴へ登録する。
        # Redoから再削除する場合は二重登録しない。
        if record_history:
            import copy

            self._canvas_undo_events.append(
                {
                    "type": "page_delete",
                    "deleted_pages": copy.deepcopy(
                        self.deleted_pages_stack[-1]
                    ),
                }
            )

            # 準備段階の記録件数を制限
            if len(self._canvas_undo_events) > 30:
                self._canvas_undo_events.pop(0)

            # 共通Undo履歴へ登録
            self.undo_history.record(
                copy.deepcopy(
                    self._canvas_undo_events[-1]
                )
            )

            latest_entry = self.undo_history.peek_undo()

            print(
                "[UNDO HISTORY RECORD]",
                latest_entry["type"],
            )
        else:
            print(
                "[PAGE DELETE REDO MODE] "
                "history registration skipped"
            )


        # 共通Undo履歴の記録順序を確認する一時診断
        print("[COMMON UNDO HISTORY]")

        for number, entry in enumerate(
            self._canvas_undo_events,
            start=1,
        ):
            print(
                f"  {number}: {entry['type']}"
            )

        # ---------------------------------
        # 全ページ削除後
        # ---------------------------------
        if not self.image_paths:
            self.current_page_index = -1
            self.current_image_path = None
            self.current_pixmap = None
            self.detected_rects = []

            self.preview_area.set_image(
                None
            )

            self.preview_area.set_rects(
                []
            )

            self.page_label.setText(
                "0 / 0"
            )

            self.update_current_rect_count_status()

            self.clear_crop_preview()

            self.delete_page_button.setEnabled(
                False
            )

            # ---------------------------------
            # 全ページ削除後は空状態へ戻す
            # ---------------------------------
            self.edit_group.setEnabled(
                False
            )

            self.save_button.setEnabled(
                False
            )

            self.save_project_button.setEnabled(
                False
            )

            self.save_project_as_button.setEnabled(
                False
            )

            self.save_action.setEnabled(
                False
            )

            self.save_as_action.setEnabled(
                False
            )

            self.zoom_out_button.setEnabled(
                False
            )

            self.zoom_in_button.setEnabled(
                False
            )

            self.fit_button.setEnabled(
                False
            )

            self.export_all_on_button.setEnabled(
                False
            )

            self.export_all_off_button.setEnabled(
                False
            )

            self.project_modified = True

            self.page_list.viewport().update()

            # 全ページ削除が正常に完了
            return True

        # ---------------------------------
        # 一部削除の場合は、
        # 削除位置に最も近い残存ページを表示する
        # ---------------------------------
        first_deleted_index = min(
            selected_rows
        )

        self.current_page_index = min(
            first_deleted_index,
            len(self.image_paths) - 1,
        )

        self.load_image(
            self.image_paths[
                self.current_page_index
            ]
        )


        import copy

        # ページ削除後の表示用データを独立してコピーする
        saved_rects = copy.deepcopy(
            self.page_rects.get(
                self.current_page_index,
                [],
            )
        )

        saved_group_ids = list(
            self.page_group_ids.get(
                self.current_page_index,
                [],
            )
        )

        self.preview_area.set_rects(
            saved_rects,
            group_ids=saved_group_ids,
        )

        self.detected_rects = list(
            saved_rects
        )


        saved_angles = list(
            self.page_angles.get(
                self.current_page_index,
                [],
            )
        )

        self.preview_area.rect_angles = (
            saved_angles
        )

        while (
            len(
                self.preview_area.rect_angles
            )
            < len(
                self.preview_area.rects
            )
        ):
            self.preview_area.rect_angles.append(
                0.0
            )

        if (
            len(
                self.preview_area.rect_angles
            )
            > len(
                self.preview_area.rects
            )
        ):
            self.preview_area.rect_angles = (
                self.preview_area.rect_angles[
                    :len(
                        self.preview_area.rects
                    )
                ]
            )

        self.restore_current_page_aspect_modes()
        self.restore_current_page_mosaic_rects()

        self.preview_area.update()

        self.page_list.setCurrentRow(
            self.current_page_index
        )

        self.update_current_rect_count_status()

        self.delete_page_button.setEnabled(
            True
        )

        self.project_modified = True

        self.update_crop_preview()
        self.update_page_label()

        self.apply_page_list_display_mode()

        # ページ削除後のUndo有効状態を更新
        self.update_edit_menu_state()

        # 一部ページ削除が正常に完了
        return True

    def restore_deleted_page(self):
        if not self.deleted_pages_stack:
            return

        # 復元対象がすでに存在する場合、
        # 同じページを重複して挿入しない
        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        existing_page_ids = {
            self.page_list.item(row).data(page_id_role)
            for row in range(self.page_list.count())
        }

        pending = self.deleted_pages_stack[-1]

        pending_pages = (
            pending["pages"]
            if pending.get("type") == "group"
            else [pending]
        )

        for page in pending_pages:
            page_id = page.get("page_id")

            if page_id and page_id in existing_page_ids:
                print(
                    "[UNDO RESTORE BLOCKED] "
                    "page already exists"
                )
                return

        # ページ復元によってページ番号が変化する前に、
        # 古い複数枚表示キャンバスを無効化する
        self.set_central_view_mode("single")

        self.multi_page_overview.set_pages([])

        deleted = self.deleted_pages_stack.pop()

        # ページ復元によって変わるページ番号に合わせて、
        # 残存ページの書き出し進捗を付け替える
        if deleted.get("type") == "group":
            restore_indices = sorted(
                page["index"]
                for page in deleted["pages"]
            )
        else:
            restore_indices = [
                deleted["index"]
            ]

        new_progress = dict(
            self.export_page_progress
        )

        current_length = len(
            self.image_paths
        )

        for index in restore_indices:
            insert_at = min(
                index,
                current_length
            )

            new_progress = {
                (
                    old_index + 1
                    if old_index >= insert_at
                    else old_index
                ): progress
                for old_index, progress
                in new_progress.items()
            }

            current_length += 1

        self.export_page_progress = new_progress

        # 複数ページ削除のUndo
        if deleted.get("type") == "group":
            pages = sorted(
                deleted["pages"],
                key=lambda page: page["index"],
            )

            for page in pages:
                restore_index = page["index"]
                restore_path = page["path"]
                restore_rects = page["rects"]
                restore_angles = page.get(
                    "angles",
                    [],
                )

                restore_aspect_modes = page.get(
                    "aspect_modes",
                    [],
                )

                restore_group_ids = page.get(
                    "group_ids",
                    [],
                )

                restore_mosaic_rects = page.get(
                    "mosaic_rects",
                    [],
                )

                restore_mosaic_angles = page.get(
                    "mosaic_angles",
                    [],
                )

                restore_export_enabled = bool(
                    page.get(
                        "export_enabled",
                        True,
                    )
                )

                if restore_index > len(self.image_paths):
                    restore_index = len(self.image_paths)

                self.image_paths.insert(
                    restore_index,
                    restore_path,
                )

                self.page_export_enabled.insert(
                    restore_index,
                    restore_export_enabled,
                )

                new_page_rects = {}

                for old_index, rects in self.page_rects.items():
                    if old_index >= restore_index:
                        new_page_rects[old_index + 1] = rects
                    else:
                        new_page_rects[old_index] = rects

                new_page_rects[restore_index] = list(
                    restore_rects
                )

                new_page_angles = {}

                for old_index, angles in self.page_angles.items():
                    if old_index >= restore_index:
                        new_page_angles[old_index + 1] = angles
                    else:
                        new_page_angles[old_index] = angles

                new_page_angles[
                    restore_index
                ] = list(
                    restore_angles
                )

                new_page_aspect_modes = {}

                for (
                    old_index,
                    aspect_modes,
                ) in self.page_aspect_modes.items():
                    if old_index >= restore_index:
                        new_page_aspect_modes[
                            old_index + 1
                        ] = aspect_modes
                    else:
                        new_page_aspect_modes[
                            old_index
                        ] = aspect_modes

                new_page_aspect_modes[
                    restore_index
                ] = list(
                    restore_aspect_modes
                )

                self.page_angles = (
                    new_page_angles
                )

                self.page_aspect_modes = (
                    new_page_aspect_modes
                )

                new_page_group_ids = {}

                for (
                    old_index,
                    group_ids,
                ) in self.page_group_ids.items():
                    if old_index >= restore_index:
                        new_page_group_ids[
                            old_index + 1
                        ] = group_ids
                    else:
                        new_page_group_ids[
                            old_index
                        ] = group_ids

                new_page_group_ids[
                    restore_index
                ] = list(
                    restore_group_ids
                )

                self.page_group_ids = (
                    new_page_group_ids
                )

                new_page_mosaic_rects = {}

                for (
                    old_index,
                    mosaic_rects,
                ) in self.page_mosaic_rects.items():
                    if old_index >= restore_index:
                        new_page_mosaic_rects[
                            old_index + 1
                        ] = mosaic_rects
                    else:
                        new_page_mosaic_rects[
                            old_index
                        ] = mosaic_rects

                new_page_mosaic_rects[
                    restore_index
                ] = [
                    tuple(rect)
                    for rect in restore_mosaic_rects
                ]

                self.page_mosaic_rects = (
                    new_page_mosaic_rects
                )

                new_page_mosaic_angles = {}

                for (
                    old_index,
                    mosaic_angles,
                ) in self.page_mosaic_angles.items():
                    if old_index >= restore_index:
                        new_page_mosaic_angles[
                            old_index + 1
                        ] = mosaic_angles
                    else:
                        new_page_mosaic_angles[
                            old_index
                        ] = mosaic_angles

                new_page_mosaic_angles[
                    restore_index
                ] = list(
                    restore_mosaic_angles
                )

                self.page_mosaic_angles = (
                    new_page_mosaic_angles
                )

                self.page_rects = new_page_rects

                item_name = Path(restore_path).name

                thumbnail = QPixmap(restore_path)

                item = QListWidgetItem(
                    QIcon(thumbnail),
                    item_name,
                )

                item.setData(
                    Qt.ItemDataRole.UserRole,
                    restore_export_enabled,
                )

                self.page_list.insertItem(
                    restore_index,
                    item,
                )

            first_index = pages[0]["index"]

            self.current_page_index = min(
                first_index,
                len(self.image_paths) - 1,
            )

        # 1ページ削除のUndo
        else:
            restore_index = deleted["index"]
            restore_path = deleted["path"]
            restore_rects = deleted["rects"]

            restore_aspect_modes = deleted.get(
                "aspect_modes",
                [],
            )

            restore_export_enabled = bool(
                deleted.get(
                    "export_enabled",
                    True,
                )
            )

            if restore_index > len(self.image_paths):
                restore_index = len(self.image_paths)

            self.image_paths.insert(
                restore_index,
                restore_path,
            )

            self.page_export_enabled.insert(
                restore_index,
                restore_export_enabled,
            )

            new_page_rects = {}

            for old_index, rects in self.page_rects.items():
                if old_index >= restore_index:
                    new_page_rects[old_index + 1] = rects
                else:
                    new_page_rects[old_index] = rects

            new_page_rects[
                restore_index
            ] = list(
                restore_rects
            )

            new_page_aspect_modes = {}

            for (
                old_index,
                aspect_modes,
            ) in self.page_aspect_modes.items():
                if old_index >= restore_index:
                    new_page_aspect_modes[
                        old_index + 1
                    ] = aspect_modes
                else:
                    new_page_aspect_modes[
                        old_index
                    ] = aspect_modes

            new_page_aspect_modes[
                restore_index
            ] = list(
                restore_aspect_modes
            )

            self.page_rects = new_page_rects

            self.page_aspect_modes = (
                new_page_aspect_modes
            )

            item_name = Path(
                restore_path
            ).name

            thumbnail = QPixmap(
                restore_path
            )

            if not thumbnail.isNull():
                thumbnail = thumbnail.scaled(
                    120,
                    90,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )

            item = QListWidgetItem(
                QIcon(thumbnail),
                item_name,
            )

            item.setData(
                Qt.ItemDataRole.UserRole,
                restore_export_enabled,
            )

            self.page_list.insertItem(
                restore_index,
                item,
            )

            self.current_page_index = restore_index

        # 復元したページに元の固有IDを引き継ぐ
        import uuid

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        restored_pages = (
            deleted["pages"]
            if deleted.get("type") == "group"
            else [deleted]
        )

        for page in restored_pages:
            restore_index = page["index"]

            if not (
                0 <= restore_index < self.page_list.count()
            ):
                continue

            item = self.page_list.item(restore_index)

            if item is None:
                continue

            page_id = page.get("page_id")

            if not page_id:
                page_id = uuid.uuid4().hex

            item.setData(
                page_id_role,
                page_id,
            )

            # Undo統合のための一時診断
            original_id = page.get("page_id")
            restored_id = item.data(page_id_role)

            if original_id is None:
                result = "NEW_ID（削除前はIDなし）"
            elif original_id == restored_id:
                result = "OK（同じIDを維持）"
            else:
                result = "NG（IDが一致しない）"

            print(
                f"[UNDO PAGE ID] "
                f"page={restore_index + 1} "
                f"result={result}"
            )

        # 復元後の現在ページを表示
        self.load_image(
            self.image_paths[self.current_page_index]
        )


        saved_rects = self.page_rects.get(
            self.current_page_index,
            [],
        )

        saved_group_ids = (
            self.page_group_ids.get(
                self.current_page_index,
                [],
            )
        )

        # 復元したページの保存データと表示用データを分離
        import copy

        self.preview_area.set_rects(
            copy.deepcopy(saved_rects),
            group_ids=saved_group_ids,
        )

        self.detected_rects = list(
            saved_rects
        )


        saved_angles = self.page_angles.get(
            self.current_page_index,
            [],
        )

        self.preview_area.rect_angles = list(
            saved_angles
        )

        while len(self.preview_area.rect_angles) < len(
            self.preview_area.rects
        ):
            self.preview_area.rect_angles.append(0.0)

        self.restore_current_page_aspect_modes()
        self.restore_current_page_mosaic_rects()

        self.preview_area.update()

        self.page_list.setCurrentRow(
            self.current_page_index
        )

        # 復元前の選択位置が残らないようにする
        self.page_list.clearSelection()

        # 復元したページだけを選択する
        for page in restored_pages:
            restore_index = page["index"]

            if 0 <= restore_index < self.page_list.count():
                item = self.page_list.item(restore_index)

                if item is not None:
                    item.setSelected(True)

        self.delete_page_button.setEnabled(True)

        self.update_current_rect_count_status()

        self.update_crop_preview()
        self.update_page_label()

        # ---------------------------------
        # ページ復元後、全サムネイルの
        # 切り抜き枠を再描画する
        # ---------------------------------
        for row in range(
            len(self.image_paths)
        ):
            self.update_page_thumbnail_overlay(
                row
            )

        # 復元が完了したページ削除操作を共通履歴から除外
        # 別の操作履歴は残し、対応する削除履歴だけを探す
        for event_index in range(
            len(self._canvas_undo_events) - 1,
            -1,
            -1,
        ):
            event = self._canvas_undo_events[event_index]

            if (
                event.get("type") == "page_delete"
                and event.get("deleted_pages") == deleted
            ):
                self._canvas_undo_events.pop(event_index)
                break

        # 復元したページ削除の履歴を同期する
        latest_entry = self.undo_history.peek_undo()

        if (
            latest_entry is not None
            and latest_entry.get("type") == "page_delete"
            and latest_entry.get("deleted_pages") == deleted
        ):
            # 最新操作のUndoなのでRedo履歴へ移す
            self.undo_history.commit_undo()

            print(
                "[UNDO HISTORY SYNC] "
                "page deletion moved to redo"
            )
        else:
            # 専用復元操作で古い削除履歴を復元した場合は、
            # 該当する記録だけを取り除く
            for event_index in range(
                len(self.undo_history.undo_stack) - 1,
                -1,
                -1,
            ):
                event = self.undo_history.undo_stack[event_index]

                if (
                    event.get("type") == "page_delete"
                    and event.get("deleted_pages") == deleted
                ):
                    self.undo_history.undo_stack.pop(event_index)
                    break

        # ページ復元後のUndo／Redo有効状態を更新
        self.update_edit_menu_state()



    def undo_with_page_fallback(self):
        """既存Undoとページをまたぐ共通Undoの振り分け。"""

        entry = self.undo_history.peek_undo()

        # 最新の操作がページ削除なら、
        # 既存の共通Undo処理でページを復元する
        if (
            entry is not None
            and entry.get("type") == "page_delete"
        ):
            self.undo_last_action()
            return

        # 共通履歴の最新操作が一括貼り付けなら
        # 共通Undoを優先する
        if (
            entry is not None
            and entry.get("type") == "bulk_paste"
        ):
            self.undo_common_bulk_paste()
            return

        # 複数枚表示中は、非表示の1枚表示側の
        # 個別Undo履歴ではなく共通履歴を使用する
        if (
            self.central_view_stack.currentWidget()
            is self.multi_page_scroll
        ):
            if (
                entry is not None
                and entry.get("type") == "rect_edit"
                and isinstance(entry.get("before"), dict)
                and isinstance(entry.get("after"), dict)
                and bool(entry.get("page_id"))
            ):
                self.undo_last_action()

            return

        # 従来の一括貼り付け履歴も引き続き利用する
        if self.has_bulk_paste_undo():
            self.undo_bulk_paste_if_available()
            return



        if (
            entry is not None
            and entry.get("type") == "rect_edit"
            and isinstance(entry.get("before"), dict)
            and isinstance(entry.get("after"), dict)
        ):
            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            current_item = self.page_list.item(
                self.current_page_index
            )

            current_page_id = (
                current_item.data(page_id_role)
                if current_item is not None
                else None
            )

            # 別ページの編集履歴はPhotoCanvasに渡さない
            if current_page_id != entry.get("page_id"):
                self.undo_last_action()
                return

            # 現在ページでも、切り替えによって
            # PhotoCanvas履歴が消えている場合は共通Undoを使用
            if not self.preview_area.undo_stack:
                self.undo_last_action()
                return

        # 通常のUndoは従来の処理を使用
        self.preview_area.undo()

    def undo_last_action(self):
        """共通Undoの実行窓口。"""

        entry = self.undo_history.peek_undo()

        if entry is None:
            return

        operation_type = entry.get("type")

        if operation_type == "page_delete":
            # 復元対象が既存の削除履歴と一致する場合のみ実行
            if not self.deleted_pages_stack:
                return

            deleted = self.deleted_pages_stack[-1]

            if entry.get("deleted_pages") != deleted:
                return

            self.restore_deleted_page()
            return

        if operation_type == "rect_edit":
            import copy

            before_state = entry.get("before")

            if not isinstance(before_state, dict):
                return

            # ページ番号ではなく固有IDから対象を探す
            page_id_role = (
                Qt.ItemDataRole.UserRole.value + 1
            )

            target_row = -1

            for row in range(self.page_list.count()):
                item = self.page_list.item(row)

                if (
                    item is not None
                    and item.data(page_id_role)
                    == entry.get("page_id")
                ):
                    target_row = row
                    break

            if target_row < 0:
                return

            # 編集後の状態が未確定の場合に限り、
            # 現在ページの状態をRedo用に確保する
            if not isinstance(entry.get("after"), dict):
                if target_row != self.current_page_index:
                    # 別ページの未確定状態は取得しない
                    return

                entry["after"] = copy.deepcopy(
                    {
                        "rects": self.preview_area.rects,
                        "angles": self.preview_area.rect_angles,
                        "aspect_modes": self.preview_area.rect_aspect_modes,
                        "group_ids": self.preview_area.rect_group_ids,
                        "mosaic_rects": self.preview_area.mosaic_rects,
                        "mosaic_angles": self.preview_area.mosaic_rect_angles,
                    }
                )

            # 編集元のページへ移動する
            if target_row != self.current_page_index:
                self.change_page_from_list(target_row)
                self.page_list.setCurrentRow(target_row)

            if self.current_page_index != target_row:
                return

            # 切り抜き枠の編集前の状態を復元する
            restored = self.restore_page_rect_states(
                {target_row: before_state}
            )

            if not restored:
                return

            # モザイク情報も同じ状態へ戻す
            self.page_mosaic_rects[target_row] = [
                tuple(rect)
                for rect in before_state.get(
                    "mosaic_rects", []
                )
            ]

            self.page_mosaic_angles[target_row] = list(
                before_state.get("mosaic_angles", [])
            )

            self.restore_current_page_mosaic_rects()

            # 古いPhotoCanvas履歴を誤適用させない
            self.preview_area.undo_stack.clear()
            self.preview_area.redo_stack.clear()

            self.save_current_page_rects()
            self.update_page_thumbnail_overlay(target_row)
            self.preview_area.update()

            # 復元が成功した後に履歴を移動
            self.undo_history.commit_undo()

            # 復元された編集状態を複数枚表示側にも反映する
            if not self.refresh_multi_page_canvas_from_saved_state(
                target_row
            ):
                print(
                    "[MULTI PAGE UNDO REFRESH FAILED] "
                    f"page={target_row + 1}"
                )

            # Undo成功後のメニュー有効状態を更新する
            self.update_edit_menu_state()

            print(
                "[COMMON UNDO EXECUTED] "
                f"page={target_row + 1} "
                f"rects={len(self.preview_area.rects)}"
            )

            return

    def resolve_page_delete_redo_rows(self, entry):
        """ページ削除Redoの対象を固有IDで特定する。"""

        if not isinstance(entry, dict):
            return None

        if entry.get("type") != "page_delete":
            return None

        deleted = entry.get("deleted_pages")

        if not isinstance(deleted, dict):
            return None

        if deleted.get("type") == "group":
            pages = deleted.get("pages")
        else:
            pages = [deleted]

        if not isinstance(pages, list) or not pages:
            return None

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        target_rows = []
        used_rows = set()

        for page in pages:
            if not isinstance(page, dict):
                return None

            page_id = page.get("page_id")
            image_path = page.get("path")

            if not page_id or not isinstance(image_path, str):
                return None

            matches = []

            for row in range(self.page_list.count()):
                item = self.page_list.item(row)

                if (
                    item is not None
                    and item.data(page_id_role) == page_id
                ):
                    matches.append(row)

            # 対象が存在しない、または重複している場合は中止
            if len(matches) != 1:
                return None

            target_row = matches[0]

            # IDだけでなく画像パスも照合する
            if (
                target_row >= len(self.image_paths)
                or self.image_paths[target_row] != image_path
                or target_row in used_rows
            ):
                return None

            used_rows.add(target_row)
            target_rows.append(target_row)

        # ページ削除は後ろから実行する
        return sorted(target_rows, reverse=True)

    def redo_last_page_delete(self):
        """共通履歴を使ってページ削除をやり直す。"""

        entry = self.undo_history.peek_redo()

        if (
            entry is None
            or entry.get("type") != "page_delete"
        ):
            return False

        target_rows = self.resolve_page_delete_redo_rows(
            entry
        )

        if not target_rows:
            print(
                "[PAGE DELETE REDO BLOCKED] "
                "target pages not found"
            )
            return False

        before_page_count = len(self.image_paths)
        before_stack_count = len(self.deleted_pages_stack)

        # 新しい履歴を登録せずに削除する
        result = self.delete_current_page(
            rows=target_rows,
            record_history=False,
        )

        # 削除処理が完了したことを確認する
        if (
            result is not True
            or len(self.image_paths)
            != before_page_count - len(target_rows)
            or len(self.deleted_pages_stack)
            != before_stack_count + 1
        ):
            print(
                "[PAGE DELETE REDO FAILED] "
                "deletion result mismatch"
            )
            return False

        # 復元用に保存された削除データも照合する
        if (
            self.deleted_pages_stack[-1]
            != entry.get("deleted_pages")
        ):
            print(
                "[PAGE DELETE REDO WARNING] "
                "deleted snapshot mismatch"
            )
            return False

        # 削除成功を確認してから履歴を移動する
        self.undo_history.commit_redo()

        self.update_edit_menu_state()

        print(
            "[COMMON PAGE DELETE REDO] "
            f"pages={len(target_rows)}"
        )

        return True

    def redo_with_page_fallback(self):
        """既存Redoと共通Redoの振り分け。"""

        print(
            "[REDO DIAG] "
            f"bulk_redo={self.has_bulk_paste_redo()} "
            f"canvas_redo={len(self.preview_area.redo_stack)} "
            f"common_redo={self.undo_history.peek_redo() is not None}"
        )

        entry = self.undo_history.peek_redo()

        # 最新操作がページ削除なら、
        # 共通履歴から削除をやり直す
        if (
            entry is not None
            and entry.get("type") == "page_delete"
        ):
            self.redo_last_page_delete()
            return

        # 共通履歴の最新操作が一括貼り付けなら
        # 共通Redoを優先する
        if (
            entry is not None
            and entry.get("type") == "bulk_paste"
        ):
            self.redo_common_bulk_paste()
            return

        # 複数枚表示中は、非表示の1枚表示側の
        # 個別Redo履歴ではなく共通履歴を使用する
        if (
            self.central_view_stack.currentWidget()
            is self.multi_page_scroll
        ):
            if (
                entry is not None
                and entry.get("type") == "rect_edit"
                and isinstance(entry.get("before"), dict)
                and isinstance(entry.get("after"), dict)
                and bool(entry.get("page_id"))
            ):
                self.redo_last_rect_edit()

            return

        # PhotoCanvasのRedo履歴があれば従来処理を優先
        if self.preview_area.redo_stack:
            self.preview_area.redo()
            return

        # 一括貼り付けのRedoも従来処理を優先

        if self.has_bulk_paste_redo():
            self.preview_area.redo()
            return

        entry = self.undo_history.peek_redo()

        # 共通履歴に切り抜き枠編集がある場合だけ実行
        if (
            entry is not None
            and entry.get("type") == "rect_edit"
            and isinstance(entry.get("after"), dict)
            and entry.get("page_id")
        ):
            self.redo_last_rect_edit()
            return

        # その他の操作は従来処理へ
        self.preview_area.redo()



    def redo_last_rect_edit(self):
        """切り抜き枠編集の共通Redoを実行する。"""

        import copy

        entry = self.undo_history.peek_redo()

        if entry is None:
            return

        # 現段階では切り抜き枠の編集だけを対象にする
        if entry.get("type") != "rect_edit":
            return

        after_state = entry.get("after")

        if not isinstance(after_state, dict):
            return

        page_id = entry.get("page_id")

        if not page_id:
            return

        page_id_role = (
            Qt.ItemDataRole.UserRole.value + 1
        )

        target_row = -1

        # ページ固有IDから復元先を探す
        for row in range(self.page_list.count()):
            item = self.page_list.item(row)

            if (
                item is not None
                and item.data(page_id_role) == page_id
            ):
                target_row = row
                break

        if target_row < 0:
            return

        # 対象ページへ移動する
        if target_row != self.current_page_index:
            self.change_page_from_list(target_row)
            self.page_list.setCurrentRow(target_row)

        if self.current_page_index != target_row:
            return

        # 編集後の状態を復元する
        restored = self.restore_page_rect_states(
            {
                target_row: copy.deepcopy(after_state)
            }
        )

        if not restored:
            return

        # モザイク情報も復元する
        self.page_mosaic_rects[target_row] = [
            tuple(rect)
            for rect in after_state.get(
                "mosaic_rects", []
            )
        ]

        self.page_mosaic_angles[target_row] = list(
            after_state.get("mosaic_angles", [])
        )

        self.restore_current_page_mosaic_rects()

        # 古いPhotoCanvas履歴の誤適用を防ぐ
        self.preview_area.undo_stack.clear()
        self.preview_area.redo_stack.clear()

        self.save_current_page_rects()
        self.update_page_thumbnail_overlay(target_row)
        self.preview_area.update()

        # 復元が成功した場合だけ履歴を移動する
        self.undo_history.commit_redo()

        # 復元された編集状態を複数枚表示側にも反映する
        if not self.refresh_multi_page_canvas_from_saved_state(
            target_row
        ):
            print(
                "[MULTI PAGE REDO REFRESH FAILED] "
                f"page={target_row + 1}"
            )

        # Redo成功後のメニュー有効状態を更新する
        self.update_edit_menu_state()

        print(
            "[COMMON REDO EXECUTED] "
            f"page={target_row + 1} "
            f"rects={len(self.preview_area.rects)}"
        )

    def show_previous_page(self):
        if not self.image_paths:
            return

        if self.current_page_index <= 0:
            return

        self.save_current_page_rects()

        self.current_page_index -= 1

        self.load_image(
            self.image_paths[self.current_page_index]
        )


        saved_rects = self.page_rects.get(
            self.current_page_index,
            [],
        )

        saved_group_ids = (
            self.page_group_ids.get(
                self.current_page_index,
                [],
            )
        )

        # 保存済みデータと表示用データの参照共有を防ぐ
        import copy

        self.preview_area.set_rects(
            copy.deepcopy(saved_rects),
            group_ids=saved_group_ids,
        )

        self.detected_rects = list(
            saved_rects
        )


        saved_angles = self.page_angles.get(
            self.current_page_index,
            [],
        )

        self.preview_area.rect_angles = list(
            saved_angles
        )

        while len(
            self.preview_area.rect_angles
        ) < len(
            self.preview_area.rects
        ):
            self.preview_area.rect_angles.append(
                0.0
            )

        self.restore_current_page_aspect_modes()
        self.restore_current_page_mosaic_rects()

        self.preview_area.update()   

        self.update_current_rect_count_status()

        self.update_crop_preview()

        self.page_list.setCurrentRow(
            self.current_page_index
        ) 

        self.update_page_label()

    def show_next_page(self):
        if not self.image_paths:
            return

        if self.current_page_index >= len(self.image_paths) - 1:
            return

        self.save_current_page_rects()

        self.current_page_index += 1

        self.load_image(
            self.image_paths[self.current_page_index]
        )


        saved_rects = self.page_rects.get(
            self.current_page_index,
            [],
        )

        saved_group_ids = (
            self.page_group_ids.get(
                self.current_page_index,
                [],
            )
        )

        # 保存済みデータと表示用データの参照共有を防ぐ
        import copy

        self.preview_area.set_rects(
            copy.deepcopy(saved_rects),
            group_ids=saved_group_ids,
        )

        self.detected_rects = list(
            saved_rects
        )


        saved_angles = self.page_angles.get(
            self.current_page_index,
            [],
        )

        self.preview_area.rect_angles = list(
            saved_angles
        )

        while len(
            self.preview_area.rect_angles
        ) < len(
            self.preview_area.rects
        ):
            self.preview_area.rect_angles.append(
                0.0
            )

        self.restore_current_page_aspect_modes()
        self.restore_current_page_mosaic_rects()

        self.preview_area.update()    

        self.update_current_rect_count_status()

        self.update_crop_preview()

        self.page_list.setCurrentRow(
            self.current_page_index
        )

        self.update_page_label()


    def store_pixmap_cache(
        self,
        file_path,
        pixmap,
    ):
        if pixmap is None:
            return

        if pixmap.isNull():
            return

        cache_key = str(
            Path(file_path)
        )

        if cache_key in self.pixmap_cache:
            self.pixmap_cache.pop(
                cache_key
            )

        self.pixmap_cache[
            cache_key
        ] = pixmap

        while (
            len(self.pixmap_cache)
            > self.pixmap_cache_limit
        ):
            oldest_key = next(
                iter(self.pixmap_cache)
            )

            self.pixmap_cache.pop(
                oldest_key
            )

    def get_cached_pixmap(
        self,
        file_path,
    ):
        cache_key = str(
            Path(file_path)
        )

        pixmap = self.pixmap_cache.get(
            cache_key
        )

        if pixmap is None:
            return None

        # 最近使った画像として末尾へ移動
        self.pixmap_cache.pop(
            cache_key
        )

        self.pixmap_cache[
            cache_key
        ] = pixmap

        return pixmap

    def get_or_load_edit_pixmap(
        self,
        file_path,
    ):
        """編集用の元画像をキャッシュから取得、または読み込む。"""

        path = Path(file_path)

        pixmap = self.get_cached_pixmap(
            path
        )

        if pixmap is not None:
            return pixmap

        try:
            from app.edit_image_loader import (
                load_edit_rgb_data,
            )

            w, h, data = load_edit_rgb_data(
                path
            )

            qimage = QImage(
                data,
                w,
                h,
                w * 3,
                QImage.Format.Format_RGB888,
            )

            pixmap = QPixmap.fromImage(
                qimage
            )

        except Exception:
            print(
                "=" * 60
            )

            traceback.print_exc()

            print(
                "=" * 60
            )

            return None

        if pixmap.isNull():
            return None

        self.store_pixmap_cache(
            path,
            pixmap,
        )

        return pixmap

    def load_image(self, file_path):
        path = Path(
            file_path
        )

        if path.suffix.lower() not in [
            ".jpg",
            ".jpeg",
            ".png",
            ".tif",
            ".tiff",
        ]:
            self.preview_area.setText(
                self.tr(
                    "対応していないファイル形式です。"
                )
            )
            return

        # ---------------------------------
        # 共通処理から編集用画像を取得する
        # ---------------------------------
        pixmap = self.get_or_load_edit_pixmap(
            path
        )

        if pixmap is None:
            return

        self.current_image_path = str(
            path
        )

        self.current_pixmap = pixmap
        self.detected_rects = []

        self.preview_area.set_image(
            pixmap
        )

        self.preview_area.set_rects(
            []
        )

        # ---------------------------------
        # 表示モードに応じて編集・書き出しを有効化
        # ---------------------------------
        self.update_edit_group_for_view_mode()

        self.save_button.setEnabled(
            True
        )

        self.save_project_button.setEnabled(
            True
        )

        self.save_project_as_button.setEnabled(
            True
        )

        self.save_action.setEnabled(
            True
        )

        self.save_as_action.setEnabled(
            True
        )

        self.zoom_out_button.setEnabled(
            True
        )

        self.zoom_in_button.setEnabled(
            True
        )

        self.fit_button.setEnabled(
            True
        )

        self.export_all_on_button.setEnabled(
            True
        )

        self.export_all_off_button.setEnabled(
            True
        )

        self.update_current_rect_count_status()

        if hasattr(
            self,
            "add_rect_button",
        ):
            self.add_rect_button.setChecked(
                False
            )

            self.preview_area.set_add_mode(
                False
            )


    def show_image(self):
        if self.current_pixmap is None:
            return

        import copy

        self.preview_area.set_image(self.current_pixmap)
        self.preview_area.set_rects(
            copy.deepcopy(self.detected_rects)
        )


    def detect_photos(self):
        if not self.current_image_path:
            self.preview_area.setText(
                self.tr(
                    "先に画像を読み込んでください。"
                )
            )
            return

        if self.detection_running:
            return

        if self.preview_area.rects:
            message_box = QMessageBox(
                self
            )

            message_box.setIcon(
                QMessageBox.Icon.Warning
            )

            message_box.setWindowTitle(
                self.tr(
                    "自動検出の確認"
                )
            )

            message_box.setText(
                self.tr(
                    "既存の切り抜き枠があります。"
                )
            )

            message_box.setInformativeText(
                self.tr(
                    "自動検出を実行すると、現在の切り抜き枠を"
                    "検出結果で置き換えます。\n\n"
                    "続行しますか？"
                )
            )

            continue_button = (
                message_box.addButton(
                    self.tr("続行"),
                    QMessageBox.ButtonRole.AcceptRole,
                )
            )

            message_box.addButton(
                self.tr("キャンセル"),
                QMessageBox.ButtonRole.RejectRole,
            )

            message_box.exec()

            if (
                message_box.clickedButton()
                is not continue_button
            ):
                return

        self.detection_running = True

        self.detection_image_path = (
            self.current_image_path
        )

        self.set_detection_controls_enabled(
            False
        )

        # 終了時に同じ画像へ結果を反映するため、
        # 検出開始時のパスをWorkerへ渡す
        image_path = self.detection_image_path

        self.status_label.setText(
            self.tr(
                "🔍 写真を検出中..."
            )
        )

        # 0, 0は処理時間が未確定の進捗表示
        self.progress_bar.setRange(
            0,
            0,
        )

        self.progress_bar.setVisible(
            True
        )

        self.detection_thread = QThread()

        self.detection_worker = DetectionWorker(
            image_path
        )

        self.detection_worker.moveToThread(
            self.detection_thread
        )

        self.detection_thread.started.connect(
            self.detection_worker.run
        )

        self.detection_worker.finished.connect(
            self.detection_finished
        )

        self.detection_worker.failed.connect(
            self.detection_failed
        )

        self.detection_worker.finished.connect(
            self.detection_thread.quit
        )

        self.detection_worker.failed.connect(
            self.detection_thread.quit
        )

        self.detection_worker.finished.connect(
            self.detection_worker.deleteLater
        )

        self.detection_worker.failed.connect(
            self.detection_worker.deleteLater
        )

        self.detection_thread.finished.connect(
            self.detection_thread_finished
        )

        self.detection_thread.finished.connect(
            self.detection_thread.deleteLater
        )

        self.detection_thread.start()

    def generate_manual_rects(self):
        if self.current_pixmap is None:
            self.status_label.setText(
                self.tr(
                    "先に画像を読み込んでください。"
                )
            )
            return

        count = self.manual_count_spin.value()

        image_w = self.current_pixmap.width()
        image_h = self.current_pixmap.height()

        if count <= 4:
            columns = 2
        elif count <= 6:
            columns = 3
        else:
            columns = 4

        rows = (
            count + columns - 1
        ) // columns

        margin_x = int(
            image_w * 0.05
        )

        margin_y = int(
            image_h * 0.05
        )

        usable_w = (
            image_w - margin_x * 2
        )

        usable_h = (
            image_h - margin_y * 2
        )

        cell_w = (
            usable_w / columns
        )

        cell_h = (
            usable_h / rows
        )

        # 枠生成前の状態をUndo履歴へ保存
        self.preview_area.save_undo_state()

        rects = list(
            self.preview_area.rects
        )

        angles = list(
            self.preview_area.rect_angles
        )

        aspect_modes = list(
            self.preview_area.rect_aspect_modes
        )

        for index in range(count):
            row = index // columns
            column = index % columns

            x = (
                margin_x
                + int(column * cell_w)
            )

            y = (
                margin_y
                + int(row * cell_h)
            )

            w = int(
                cell_w * 0.8
            )

            h = int(
                cell_h * 0.8
            )

            rects.append(
                (
                    x,
                    y,
                    w,
                    h,
                )
            )

            # 生成枠はすべて0度
            angles.append(0.0)

            # 自動配置された枠は自由変形
            aspect_modes.append(
                "free"
            )

        self.preview_area.set_rects(
            rects
        )

        self.preview_area.rect_angles = angles
        self.preview_area.rect_aspect_modes = (
            aspect_modes
        )


        self.preview_area.selected_rect = -1

        # 手動配置した枠と検出結果の参照共有を防ぐ
        import copy

        self.detected_rects = copy.deepcopy(
            rects
        )

        self.preview_area.rects_changed.emit()
        self.preview_area.update()


        self.update_current_rect_count_status()

        self.save_current_page_rects()

        # 枠生成後、キーボード操作の入力先を
        # キャンバスへ戻す
        self.preview_area.setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def copy_selected_rect(self):
        selected_index = self.preview_area.selected_rect

        if selected_index < 0:
            self.status_label.setText(
                self.tr(
                    "コピーする枠を選択してください。"
                )
            )
            return

        if selected_index >= len(self.preview_area.rects):
            return

        x, y, w, h = self.preview_area.rects[selected_index]

        offset = 30

        copied_rect = (
            x + offset,
            y + offset,
            w,
            h,
        )

        new_rects = list(
            self.preview_area.rects
        )
        new_rects.append(
            copied_rect
        )

        new_group_ids = list(
            self.preview_area.rect_group_ids
        )

        while (
            len(new_group_ids)
            < len(self.preview_area.rects)
        ):
            new_group_ids.append(
                None
            )

        if (
            len(new_group_ids)
            > len(self.preview_area.rects)
        ):
            new_group_ids = new_group_ids[
                :len(self.preview_area.rects)
            ]

        # コピーされた枠は独立した通常枠として追加
        new_group_ids.append(
            None
        )


        self.preview_area.set_rects(
            new_rects,
            group_ids=new_group_ids,
        )

        # コピー後の検出結果データを編集用データから独立させる
        import copy

        self.detected_rects = copy.deepcopy(
            new_rects
        )

        self.save_current_page_rects()

        self.update_current_rect_count_status()


    def toggle_add_mode(self):
        self.preview_area.set_add_mode(
            self.add_rect_button.isChecked()
        )

    def toggle_mosaic_create_mode(
        self,
        enabled,
    ):
        if enabled:
            if (
                self.composite_member_edit_button.isChecked()
            ):
                self.composite_member_edit_button.setChecked(
                    False
                )

            self.status_label.setText(
                self.tr(
                    "モザイク枠作成モード"
                )
            )

        self.preview_area.set_mosaic_create_mode(
            enabled
        )

        if not enabled:
            self.update_current_rect_count_status()

        self.preview_area.setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def group_selected_rects_from_button(
        self,
    ):
        self.preview_area.group_selected_rects()

        self.preview_area.setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def ungroup_selected_rect_from_button(
        self,
    ):
        self.preview_area.ungroup_selected_rect()

        self.preview_area.setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def toggle_composite_member_edit_mode(
        self,
        enabled,
    ):
        self.preview_area.set_composite_member_edit_mode(
            enabled
        )

        if enabled:
            self.status_label.setText(
                self.tr(
                    "構成領域編集モード"
                )
            )
        else:
            self.update_current_rect_count_status()

        self.preview_area.setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def save_settings(self):
        Config.set_dpi(
            self.dpi_spin.value()
        )

        Config.set_jpeg_quality(
            self.jpeg_quality_spin.value()
        )

        Config.set_margin_mm(
            self.margin_spin.value()
        )

    def toggle_export_pause(
        self,
    ):
        if self.export_process is None:
            return

        if (
            self.export_process.state()
            == QProcess.ProcessState.NotRunning
        ):
            return

        if self.export_paused:
            self.export_process.write(
                b"resume\n"
            )

            self.export_paused = False

            self.export_pause_button.setText(
                self.tr("一時停止")
            )

            self.status_label.setText(
                self.tr(
                    "✂️ 書き出しを再開しました"
                )
            )

        else:
            self.export_process.write(
                b"pause\n"
            )

            self.export_paused = True

            self.export_pause_button.setText(
                self.tr("再開")
            )

            self.status_label.setText(
                self.tr(
                    "⏸️ 書き出しを一時停止しました"
                )
            )

    def request_export_stop(
        self,
    ):
        if self.export_process is None:
            return

        if (
            self.export_process.state()
            == QProcess.ProcessState.NotRunning
        ):
            return

        waiting_count = len(
            self.export_queue
        )

        self.export_queue.clear()

        self.update_export_queue_label()

        self.export_stop_button.setEnabled(
            False
        )

        self.export_pause_button.setEnabled(
            False
        )

        self.export_stop_button.setText(
            self.tr("停止中…")
        )

        if waiting_count > 0:
            self.status_label.setText(
                self.tr(
                    "⏹️ 書き出しを停止しています..."
                    " 待機中の{count}件も取り消しました"
                ).format(
                    count=waiting_count
                )
            )

        else:
            self.status_label.setText(
                self.tr(
                    "⏹️ 書き出しを停止しています..."
                )
            )

        self.export_process.write(
            b"stop\n"
        )

    def update_export_queue_label(
        self,
    ):
        waiting_count = len(
            self.export_queue
        )

        if waiting_count > 0:
            self.export_queue_label.setText(
                self.tr(
                    "書き出し待機: {count}件"
                ).format(
                    count=waiting_count
                )
            )

            self.export_queue_label.setVisible(
                True
            )

        else:
            self.export_queue_label.setVisible(
                False
            )

    def enqueue_export_job(
        self,
        export_job,
    ):
        self.export_queue.append(
            export_job
        )

        self.update_export_queue_label()

        if (
            self.export_process is None
            and self.current_export_job is None
        ):
            self.start_next_export_job()

    def start_next_export_job(
        self,
    ):
        if not self.export_queue:
            return

        if self.export_process is not None:
            return

        self.current_export_job = (
            self.export_queue.pop(0)
        )

        self.update_export_queue_label()

        self.start_export_process(
            self.current_export_job
        )

    def start_export_process(
        self,
        export_job,
    ):
        if self.export_process is not None:
            raise RuntimeError(
                "書き出しプロセスはすでに起動しています"
            )

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".json",
            prefix="acs_export_job_",
            delete=False,
        ) as job_file:
            job_file.write(
                export_job.to_json()
            )

            self.export_process_job_path = Path(
                job_file.name
            )

        self.export_process_stdout_buffer = ""
        self.export_process_stdout_parse_buffer = ""
        self.export_process_stderr_buffer = ""

        self.export_page_progress = {}

        self.page_list.viewport().update()

        self.export_process = QProcess(
            self
        )

        self.export_process.setProcessChannelMode(
            QProcess.ProcessChannelMode.SeparateChannels
        )

        project_root = (
            Path(__file__).resolve().parent.parent
        )

        self.export_process.setWorkingDirectory(
            str(project_root)
        )

        if getattr(
            sys,
            "frozen",
            False,
        ):
            arguments = [
                "--export-worker",
                str(
                    self.export_process_job_path
                ),
            ]

        else:
            arguments = [
                "-m",
                "app.export_process",
                str(
                    self.export_process_job_path
                ),
            ]

        self.export_process.readyReadStandardOutput.connect(
            self.read_export_process_output
        )

        self.export_process.readyReadStandardError.connect(
            self.read_export_process_error
        )

        self.export_process.finished.connect(
            self.export_process_finished
        )

        self.export_process.start(
            sys.executable,
            arguments,
        )

        self.export_paused = False

        self.export_pause_button.setText(
            self.tr("一時停止")
        )

        self.export_pause_button.setEnabled(
            True
        )

        self.export_stop_button.setText(
            self.tr("停止")
        )

        self.export_stop_button.setEnabled(
            True
        )

        self.export_running = True

        self.progress_bar.setValue(
            0
        )

        self.progress_bar.setVisible(
            True
        )

        self.save_button.setText(
            self.tr("切り抜き")
        )

        self.update_export_button_state()

    def read_export_process_output(
        self,
    ):
        if self.export_process is None:
            return

        data = (
            self.export_process.readAllStandardOutput()
        )

        text = bytes(
            data
        ).decode(
            "utf-8",
            errors="replace",
        )

        self.export_process_stdout_buffer += text
        self.export_process_stdout_parse_buffer += text

        while "\n" in (
            self.export_process_stdout_parse_buffer
        ):
            line, remaining = (
                self.export_process_stdout_parse_buffer.split(
                    "\n",
                    1,
                )
            )

            self.export_process_stdout_parse_buffer = (
                remaining
            )

            line = line.strip()

            if not line:
                continue

            try:
                result = json.loads(
                    line
                )

            except json.JSONDecodeError:
                print(
                    line
                )
                continue

            status = result.get(
                "status"
            )

            if status == "page_progress":
                try:
                    page_index = int(
                        result["page_index"]
                    )

                    page_saved_count = int(
                        result["saved_count"]
                    )

                    page_total_count = int(
                        result["total_count"]
                    )

                except (
                    KeyError,
                    TypeError,
                    ValueError,
                ):
                    continue

                self.export_page_progress[
                    page_index
                ] = {
                    "saved_count": (
                        page_saved_count
                    ),
                    "total_count": (
                        page_total_count
                    ),
                }

                self.page_list.viewport().update()

                continue

            if status != "progress":
                continue

            try:
                value = int(
                    result["value"]
                )

                saved_count = int(
                    result["saved_count"]
                )

                total_crops = int(
                    result["total_crops"]
                )

            except (
                KeyError,
                TypeError,
                ValueError,
            ):
                continue

            self.update_export_progress(
                value,
                saved_count,
                total_crops,
            )

    def read_export_process_error(
        self,
    ):
        if self.export_process is None:
            return

        data = (
            self.export_process.readAllStandardError()
        )

        text = bytes(
            data
        ).decode(
            "utf-8",
            errors="replace",
        )

        self.export_process_stderr_buffer += text

    def export_process_finished(
        self,
        exit_code,
        exit_status,
    ):
        if self.export_process is not None:
            self.read_export_process_output()
            self.read_export_process_error()

        stdout_text = (
            self.export_process_stdout_buffer.strip()
        )

        stderr_text = (
            self.export_process_stderr_buffer.strip()
        )

        saved_count = None
        stopped_count = None
        error_message = None

        if (
            exit_code == 0
            and stdout_text
        ):
            result = None

            stdout_lines = [
                line.strip()
                for line
                in stdout_text.splitlines()
                if line.strip()
            ]

            for line in reversed(
                stdout_lines
            ):
                try:
                    candidate = json.loads(
                        line
                    )
                except json.JSONDecodeError:
                    continue

                if (
                    candidate.get("status")
                    in (
                        "finished",
                        "stopped",
                        "failed",
                    )
                ):
                    result = candidate
                    break

            if result is None:
                error_message = (
                    "書き出し結果を解析できませんでした。"
                )

            elif (
                result.get("status")
                == "finished"
            ):
                try:
                    saved_count = int(
                        result["saved_count"]
                    )
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                ) as e:
                    error_message = (
                        "書き出し結果を解析できませんでした。"
                        f"\n詳細: {e}"
                    )

            elif (
                result.get("status")
                == "stopped"
            ):
                try:
                    stopped_count = int(
                        result["saved_count"]
                    )
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                ) as e:
                    error_message = (
                        "停止結果を解析できませんでした。"
                        f"\n詳細: {e}"
                    )

            else:
                error_message = (
                    result.get(
                        "message",
                        "書き出し結果が不正です",
                    )
                )

        else:
            if stderr_text:
                try:
                    result = json.loads(
                        stderr_text
                    )

                    error_message = (
                        result.get(
                            "message",
                            stderr_text,
                        )
                    )

                except json.JSONDecodeError:
                    error_message = stderr_text

            else:
                error_message = (
                    "書き出しプロセスが"
                    f"終了コード {exit_code} で終了しました"
                )

        if self.export_process_job_path is not None:
            try:
                self.export_process_job_path.unlink(
                    missing_ok=True
                )
            except OSError:
                pass

        if self.export_process is not None:
            self.export_process.deleteLater()

        self.export_process = None
        self.export_process_job_path = None
        self.export_process_stdout_buffer = ""
        self.export_process_stdout_parse_buffer = ""
        self.export_process_stderr_buffer = ""

        self.current_export_job = None

        if saved_count is not None:
            self.export_finished(
                saved_count
            )

            if self.export_queue:
                self.start_next_export_job()

        elif stopped_count is not None:
            self.export_stopped(
                stopped_count
            )

        else:
            self.export_failed(
                error_message
            )

    def save_crops(self):
        """表示状態を整えてから書き出し処理を開始する。"""

        if self.export_preparing:
            return

        self.export_preparing = True

        try:
            # 直接編集の試験段階では、
            # 1枚表示へ戻してから書き出す
            if (
                self.central_view_stack.currentWidget()
                is self.multi_page_scroll
            ):
                self.set_central_view_mode(
                    "single"
                )

            self._save_crops_impl()

        finally:
            self.export_preparing = False


    def _save_crops_impl(self):
        self.save_button.setEnabled(False)

        self.save_button.setText(
            self.tr("切り抜き中…")
        )

        self.status_label.setText(
            self.tr(
                "✂️ 切り抜き中..."
            )
        )
        QApplication.processEvents()

        # 現在編集中のページ状態を保存
        self.save_current_page_rects()

        if not self.image_paths:
            print(
                "画像が読み込まれていません"
            )

            self.status_label.setText(
                self.tr(
                    "画像が読み込まれていません"
                )
            )

            self.save_button.setEnabled(
                True
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            return

        # ---------------------------------
        # エディション別の書き出し対象
        # ---------------------------------
        checked_page_indexes = {
            page_index
            for page_index in range(
                len(self.image_paths)
            )
            if (
                page_index
                < len(self.page_export_enabled)
                and self.page_export_enabled[
                    page_index
                ]
            )
        }

        if is_multi_page_export_enabled():
            # Internal版:
            # チェックされた複数ページを書き出す
            export_page_indexes = (
                checked_page_indexes
            )

        else:
            # Free版:
            # 1回につき1ページだけ書き出す
            if len(checked_page_indexes) > 1:
                QMessageBox.information(
                    self,
                    self.tr(
                        "Free版の書き出しについて"
                    ),
                    self.tr(
                        "AlbumCrop Studio Freeでは、"
                        "一度に書き出せるのは"
                        "1ページずつです。\n\n"
                        "書き出したいページを"
                        "1ページだけチェックしてから、"
                        "もう一度「切り抜き」を"
                        "実行してください。"
                    ),
                )

                self.status_label.setText(
                    self.tr(
                        "書き出し対象を1ページだけ"
                        "選択してください"
                    )
                )

                self.save_button.setEnabled(
                    True
                )

                self.save_button.setText(
                    self.tr("切り抜き")
                )

                return

            export_page_indexes = (
                checked_page_indexes
            )

        if not export_page_indexes:
            print(
                "書き出し対象のページがありません"
            )

            self.status_label.setText(
                self.tr(
                    "書き出し対象のページがありません"
                )
            )

            self.save_button.setEnabled(
                True
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            return

        # 書き出し対象ページの
        # 実際の切り抜き単位数を確認
        total_crops = sum(
            self.count_crop_units(
                self.page_rects.get(
                    page_index,
                    [],
                ),
                self.page_group_ids.get(
                    page_index,
                    [],
                ),
            )
            for page_index
            in export_page_indexes
        )
        if total_crops == 0:
            print(
                "書き出し対象ページに枠がありません"
            )

            self.status_label.setText(
                self.tr(
                    "書き出し対象ページに枠がありません"
                )
            )

            self.save_button.setEnabled(
                True
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            return

        # ---------------------------------
        # 書き出し設定ダイアログ
        # ---------------------------------
        from app.export_dialog import ExportDialog

        export_items = []
        export_unit_keys = []

        for page_index in sorted(
            export_page_indexes
        ):
            page_rects = self.page_rects.get(
                page_index,
                [],
            )

            page_group_ids = (
                self.page_group_ids.get(
                    page_index,
                    [],
                )
            )

            crop_count = self.count_crop_units(
                page_rects,
                page_group_ids,
            )

            image_path = self.image_paths[
                page_index
            ]

            for crop_index in range(
                1,
                crop_count + 1,
            ):
                export_items.append(
                    build_export_filename(
                        image_path,
                        crop_index,
                    )
                )

                export_unit_keys.append(
                    (
                        page_index,
                        crop_index,
                    )
                )

        initial_output_directory = str(
            Path(
                self.current_image_path
            ).parent
        )

        export_dialog = ExportDialog(
            export_items,
            initial_output_directory,
            self,
        )

        if (
            export_dialog.exec()
            != QDialog.DialogCode.Accepted
        ):
            self.status_label.setText(
                self.tr(
                    "書き出しをキャンセルしました"
                )
            )

            self.save_button.setEnabled(
                True
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            return

        selected_export_indexes = (
            export_dialog.selected_export_indexes()
        )

        selected_export_units = {
            export_unit_keys[
                export_index
            ]
            for export_index
            in selected_export_indexes
            if (
                0
                <= export_index
                < len(export_unit_keys)
            )
        }

        individual_settings = (
            export_dialog.selected_individual_settings()
        )

        individual_export_settings = {}

        for (
            export_index,
            settings,
        ) in individual_settings.items():
            if not (
                0
                <= export_index
                < len(export_unit_keys)
            ):
                continue

            export_unit = export_unit_keys[
                export_index
            ]

            if (
                export_unit
                not in selected_export_units
            ):
                continue

            individual_export_settings[
                export_unit
            ] = {
                "dpi": int(
                    settings["dpi"]
                ),
                "jpeg_quality": int(
                    settings["jpeg_quality"]
                ),
                "margin_mm": float(
                    settings["margin_mm"]
                ),
            }

        if not selected_export_units:
            self.status_label.setText(
                self.tr(
                    "書き出し対象が選択されていません"
                )
            )

            self.save_button.setEnabled(
                True
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            return

        total_crops = len(
            selected_export_units
        )

        self.status_label.setText(
            self.tr(
                "✂️ 切り抜き中: "
                "{saved} / {total}枚"
            ).format(
                saved=0,
                total=total_crops,
            )
        )

        output_dir_text = (
            export_dialog.selected_output_directory()
        )

        if not output_dir_text:
            self.status_label.setText(
                self.tr(
                    "保存先フォルダを選択してください"
                )
            )

            self.save_button.setEnabled(
                True
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            return

        output_dir = Path(
            output_dir_text
        )

        # -------------------------
        # 同名ファイルの事前確認
        # -------------------------

        existing_files = []

        planned_output_names = set()
        duplicate_output_names = set()

        for (
            page_index,
            crop_index,
        ) in sorted(
            selected_export_units
        ):
            image_path = self.image_paths[
                page_index
            ]

            output_filename = (
                build_export_filename(
                    image_path,
                    crop_index,
                )
            )

            output_name_key = (
                output_filename.casefold()
            )

            if (
                output_name_key
                in planned_output_names
            ):
                duplicate_output_names.add(
                    output_filename
                )
            else:
                planned_output_names.add(
                    output_name_key
                )

            output_path = (
                output_dir
                / output_filename
            )

            if output_path.exists():
                existing_files.append(
                    output_path
                )

        if duplicate_output_names:
            duplicate_text = "\n".join(
                sorted(
                    duplicate_output_names
                )
            )

            QMessageBox.warning(
                self,
                self.tr(
                    "書き出しファイル名の重複"
                ),
                self.tr(
                    "同じ書き出しファイル名が"
                    "複数の元画像から生成されます。\n\n"
                    "{files}\n\n"
                    "元画像のファイル名を変更してから、"
                    "もう一度書き出してください。"
                ).format(
                    files=duplicate_text
                ),
            )

            self.status_label.setText(
                self.tr(
                    "書き出しをキャンセルしました"
                )
            )

            self.save_button.setEnabled(True)
            return

        if existing_files:
            message_box = QMessageBox(
                self
            )

            message_box.setIcon(
                QMessageBox.Icon.Warning
            )

            message_box.setWindowTitle(
                self.tr(
                    "上書き確認"
                )
            )

            message_box.setText(
                self.tr(
                    "保存先に同名ファイルが"
                    "{count}件あります。\n\n"
                    "既存のファイルを"
                    "上書きしますか？"
                ).format(
                    count=len(existing_files)
                )
            )

            message_box.setStandardButtons(
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel
            )

            message_box.setDefaultButton(
                QMessageBox.StandardButton.Cancel
            )

            message_box.button(
                QMessageBox.StandardButton.Yes
            ).setText(
                self.tr("上書き")
            )

            message_box.button(
                QMessageBox.StandardButton.Cancel
            ).setText(
                self.tr("キャンセル")
            )

            reply = message_box.exec()

            if (
                reply
                != QMessageBox.StandardButton.Yes
            ):
                self.status_label.setText(
                    self.tr(
                        "書き出しをキャンセルしました"
                    )
                )

                self.save_button.setEnabled(True)

                self.save_button.setText(
                    self.tr("切り抜き")
                )

                return

        dpi = (
            export_dialog.selected_dpi()
        )

        jpeg_quality = (
            export_dialog.selected_jpeg_quality()
        )

        margin_mm = (
            export_dialog.selected_margin_mm()
        )

        margin_px = int(
            (margin_mm / 25.4) * dpi
        )

        export_job = ExportJob(
            image_paths=list(
                self.image_paths
            ),
            page_rects={
                page_index: list(rects)
                for page_index, rects
                in self.page_rects.items()
            },
            page_angles={
                page_index: list(angles)
                for page_index, angles
                in self.page_angles.items()
            },
            page_group_ids={
                page_index: list(group_ids)
                for page_index, group_ids
                in self.page_group_ids.items()
            },
            page_mosaic_rects={
                page_index: list(mosaic_rects)
                for page_index, mosaic_rects
                in self.page_mosaic_rects.items()
            },
            output_dir=output_dir,
            dpi=dpi,
            margin_px=margin_px,
            jpeg_quality=jpeg_quality,
            total_crops=total_crops,
            export_page_indexes=set(
                export_page_indexes
            ),
            page_mosaic_angles={
                page_index: list(angles)
                for page_index, angles
                in self.page_mosaic_angles.items()
            },
            selected_export_units=set(
                selected_export_units
            ),
            individual_export_settings={
                export_unit: dict(settings)
                for export_unit, settings
                in individual_export_settings.items()
            },
        )

        # 進捗バーを表示
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)

        QApplication.processEvents()

        self.export_running = True
        self.save_button.setEnabled(False)

        print(
            f"保存先: {output_dir}"
        )

        try:
            self.enqueue_export_job(
                export_job
            )

            self.save_button.setText(
                self.tr("切り抜き")
            )

            self.update_export_button_state()

        except Exception as e:
            self.export_failed(
                str(e)
            )

    def confirm_discard_changes(self):
        if not self.project_modified:
            return True

        message_box = QMessageBox(
            self
        )

        message_box.setIcon(
            QMessageBox.Icon.Question
        )

        message_box.setWindowTitle(
            self.tr(
                "未保存の変更"
            )
        )

        message_box.setText(
            self.tr(
                "保存されていない変更があります。\n\n"
                "作業を保存しますか？"
            )
        )

        message_box.setStandardButtons(
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )

        message_box.setDefaultButton(
            QMessageBox.StandardButton.Save
        )

        message_box.button(
            QMessageBox.StandardButton.Save
        ).setText(
            self.tr("保存")
        )

        message_box.button(
            QMessageBox.StandardButton.Discard
        ).setText(
            self.tr("保存せず終了")
        )

        message_box.button(
            QMessageBox.StandardButton.Cancel
        ).setText(
            self.tr("キャンセル")
        )

        reply = message_box.exec()

        if reply == QMessageBox.StandardButton.Save:
            self.save_project_overwrite()
            return not self.project_modified

        if reply == QMessageBox.StandardButton.Discard:
            return True

        return False

    def closeEvent(self, event):
        if self.detection_running:
            QMessageBox.information(
                self,
                self.tr(
                    "自動検出中"
                ),
                self.tr(
                    "現在、写真の自動検出を実行しています。\n\n"
                    "検出が完了してから、"
                    "もう一度終了してください。"
                ),
            )

            event.ignore()
            return

        if not self.confirm_discard_changes():
            event.ignore()
            return

        # ---------------------------------
        # 編集用画像の読み込みを安全に停止する
        # ---------------------------------
        self.cancel_multi_page_image_loading()

        if not self.edit_image_load_controller.shutdown(
            5000
        ):
            QMessageBox.information(
                self,
                self.tr("画像を読み込み中"),
                self.tr(
                    "現在、編集用画像の読み込みを実行しています。\n\n"
                    "処理が停止してから、"
                    "もう一度終了してください。"
                ),
            )

            event.ignore()
            return

        # ---------------------------------
        # サムネイルWorkerを安全に停止する
        # ---------------------------------
        self.thumbnail_pending_paths.clear()

        if (
            self.thumbnail_running
            and self.thumbnail_worker
            is not None
        ):
            self.thumbnail_worker.cancel()

        if (
            self.thumbnail_thread
            is not None
            and self.thumbnail_thread.isRunning()
        ):
            self.thumbnail_thread.quit()

            if not self.thumbnail_thread.wait(
                5000
            ):
                QMessageBox.information(
                    self,
                    self.tr(
                        "画像を読み込み中"
                    ),
                    self.tr(
                        "現在、画像の準備処理を実行しています。\n\n"
                        "処理が停止してから、"
                        "もう一度終了してください。"
                    ),
                )

                event.ignore()
                return

        self.clear_recovery_file()
        event.accept()

    def show_quick_start(self):
        QMessageBox.information(
            self,
            self.tr(
                "クイックスタート"
            ),
            self.tr(
                "AlbumCrop Studioの基本的な使い方\n\n"
                "1. 画像またはPDFを開く\n"
                "   「画像を開く」またはドラッグ＆ドロップで"
                "資料を読み込みます。\n\n"
                "2. 切り抜き枠を作る\n"
                "   「写真を自動検出」で写真を検出するか、"
                "枠を手動で作成・配置します。\n\n"
                "3. 枠を確認・調整する\n"
                "   枠の位置・大きさ・角度などを"
                "必要に応じて調整します。\n\n"
                "4. 切り抜く\n"
                "   右側のプレビューを確認し、"
                "「切り抜き」から画像を書き出します。\n\n"
                "作業内容は「作業を保存」で"
                "プロジェクトとして保存できます。"
            ),
        )

    def show_beta_detection_info(self):
        QMessageBox.information(
            self,
            self.tr("自動検出（β版）について"),
            self.tr(
                "写真の自動検出機能は、現在β版です。\n\n"
                "画像の背景、写真の配置、境界線などにより、"
                "検出漏れや誤検出が発生する場合があります。\n\n"
                "自動検出後は、切り抜き枠の位置や大きさを"
                "確認してください。\n"
                "必要に応じて、枠の追加・修正・削除を"
                "手動で行うことができます。\n\n"
                "この機能は今後も改善を継続する予定です。"
            ),
        )

    def show_about_dialog(self):
        dialog = AboutDialog(self)
        dialog.exec()

    def show_settings_dialog(self):
        dialog = SettingsDialog(self)

        result = dialog.exec()

        if not result:
            return

        self.dpi_spin.setValue(
            Config.get_dpi()
        )

        self.margin_spin.setValue(
            Config.get_margin_mm()
        )

        self.jpeg_quality_spin.setValue(
            Config.get_jpeg_quality()
        )

        self.update_dpi_preset(
            self.dpi_spin.value()
        )

        self.status_label.setText(
            self.tr(
                "✅ 設定を保存しました"
            )
        )

        if not dialog.restart_requested:
            return

        if not self.close():
            return

        if getattr(
            sys,
            "frozen",
            False,
        ):
            program = sys.executable
            arguments = list(
                sys.argv[1:]
            )

        else:
            program = sys.executable
            arguments = [
                str(
                    Path(
                        sys.argv[0]
                    ).resolve()
                )
            ]

            arguments.extend(
                sys.argv[1:]
            )

        QProcess.startDetached(
            program,
            arguments,
        )

    def apply_edit_layout_mode(
        self,
        mode,
    ):
        if not hasattr(
            self,
            "edit_layout",
        ):
            return

        if mode == self.edit_layout_mode:
            return

        widgets = [
            self.detect_button,
            self.count_widget,
            self.generate_rects_button,
            self.edit_separator_1,
            self.mosaic_create_button,
            self.edit_separator_2,
            self.composite_create_button,
            self.composite_ungroup_button,
            self.composite_member_edit_button,
            self.edit_separator_3,
            self.aspect_ratio_widget,
        ]

        for widget in widgets:
            self.edit_layout.removeWidget(
                widget
            )

        for column in range(12):
            self.edit_layout.setColumnStretch(
                column,
                0,
            )

        if mode == "wide":
            self.edit_separator_1.setVisible(
                True
            )

            self.edit_separator_2.setVisible(
                True
            )

            self.edit_separator_3.setVisible(
                True
            )

            self.edit_layout.addWidget(
                self.detect_button,
                0,
                0,
            )

            self.edit_layout.addWidget(
                self.count_widget,
                0,
                1,
            )

            self.edit_layout.addWidget(
                self.generate_rects_button,
                0,
                2,
            )

            self.edit_layout.addWidget(
                self.edit_separator_1,
                0,
                3,
            )

            self.edit_layout.addWidget(
                self.composite_create_button,
                0,
                4,
            )

            self.edit_layout.addWidget(
                self.composite_ungroup_button,
                0,
                5,
            )

            self.edit_layout.addWidget(
                self.composite_member_edit_button,
                0,
                6,
            )

            self.edit_layout.addWidget(
                self.edit_separator_2,
                0,
                7,
            )

            self.edit_layout.addWidget(
                self.aspect_ratio_widget,
                0,
                8,
            )

            self.edit_layout.addWidget(
                self.edit_separator_3,
                0,
                9,
            )

            self.edit_layout.addWidget(
                self.mosaic_create_button,
                0,
                10,
            )

            self.edit_layout.setColumnStretch(
                11,
                1,
            )

        else:
            self.edit_separator_1.setVisible(
                False
            )

            self.edit_separator_2.setVisible(
                False
            )

            self.edit_separator_3.setVisible(
                False
            )

            self.edit_layout.addWidget(
                self.detect_button,
                0,
                0,
            )

            self.edit_layout.addWidget(
                self.count_widget,
                0,
                1,
            )

            self.edit_layout.addWidget(
                self.generate_rects_button,
                0,
                2,
            )

            self.edit_layout.addWidget(
                self.composite_create_button,
                1,
                0,
            )

            self.edit_layout.addWidget(
                self.composite_ungroup_button,
                1,
                1,
            )

            self.edit_layout.addWidget(
                self.composite_member_edit_button,
                1,
                2,
            )

            self.edit_layout.addWidget(
                self.aspect_ratio_widget,
                1,
                3,
            )

            self.edit_layout.addWidget(
                self.mosaic_create_button,
                1,
                4,
            )

            self.edit_layout.setColumnStretch(
                5,
                1,
            )

        self.edit_layout_mode = mode


    def update_edit_layout_mode(self):
        if not hasattr(
            self,
            "edit_group",
        ):
            return

        available_width = (
            self.edit_group.contentsRect().width()
        )

        widgets = [
            self.detect_button,
            self.count_widget,
            self.generate_rects_button,
            self.mosaic_create_button,
            self.composite_create_button,
            self.composite_ungroup_button,
            self.composite_member_edit_button,
            self.aspect_ratio_widget,
        ]

        required_width = sum(
            widget.sizeHint().width()
            for widget in widgets
        )

        spacing = (
            self.edit_layout.horizontalSpacing()
        )

        required_width += (
            spacing
            * (len(widgets) - 1)
        )

        # 少しだけ余裕を持たせる
        required_width += 24

        if available_width >= required_width:
            mode = "wide"
        else:
            mode = "compact"

        self.apply_edit_layout_mode(
            mode
        )


    def resizeEvent(self, event):
        super().resizeEvent(
            event
        )

        QTimer.singleShot(
            0,
            self.update_edit_layout_mode,
        )

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            file_path = event.mimeData().urls()[0].toLocalFile()
            suffix = Path(file_path).suffix.lower()

            if suffix in [
                ".jpg",
                ".jpeg",
                ".png",
                ".tif",
                ".tiff",
                ".pdf",
            ]:
                event.acceptProposedAction()
                return

        event.ignore()

    def keyPressEvent(self, event):
        super().keyPressEvent(event)

    def apply_mosaic_to_preview_pixmap(
        self,
        pixmap,
        mosaic_rects,
        mosaic_angles=None,
    ):
        if (
            pixmap is None
            or pixmap.isNull()
            or not mosaic_rects
        ):
            return pixmap

        result = pixmap.copy()

        if mosaic_angles is None:
            mosaic_angles = []

        block_size = 36

        for mosaic_index, rect in enumerate(
            mosaic_rects
        ):
            if (
                not isinstance(
                    rect,
                    (list, tuple),
                )
                or len(rect) != 4
            ):
                continue

            try:
                x, y, w, h = (
                    float(value)
                    for value in rect
                )

            except (
                TypeError,
                ValueError,
                OverflowError,
            ):
                continue

            if not all(
                math.isfinite(value)
                for value in (
                    x,
                    y,
                    w,
                    h,
                )
            ):
                continue

            if w <= 0 or h <= 0:
                continue

            angle = 0.0

            if mosaic_index < len(
                mosaic_angles
            ):
                try:
                    angle = float(
                        mosaic_angles[
                            mosaic_index
                        ]
                    )

                except (
                    TypeError,
                    ValueError,
                    OverflowError,
                ):
                    angle = 0.0

            if not math.isfinite(angle):
                angle = 0.0

            center_x = x + w / 2
            center_y = y + h / 2

            angle_rad = math.radians(
                angle
            )

            cos_a = math.cos(
                angle_rad
            )

            sin_a = math.sin(
                angle_rad
            )

            corners = []

            for local_x, local_y in (
                (-w / 2, -h / 2),
                (w / 2, -h / 2),
                (w / 2, h / 2),
                (-w / 2, h / 2),
            ):
                rotated_x = (
                    center_x
                    + local_x * cos_a
                    - local_y * sin_a
                )

                rotated_y = (
                    center_y
                    + local_x * sin_a
                    + local_y * cos_a
                )

                corners.append(
                    (
                        rotated_x,
                        rotated_y,
                    )
                )

            left = max(
                0,
                int(
                    math.floor(
                        min(
                            point[0]
                            for point in corners
                        )
                    )
                ),
            )

            top = max(
                0,
                int(
                    math.floor(
                        min(
                            point[1]
                            for point in corners
                        )
                    )
                ),
            )

            right = min(
                result.width(),
                int(
                    math.ceil(
                        max(
                            point[0]
                            for point in corners
                        )
                    )
                ),
            )

            bottom = min(
                result.height(),
                int(
                    math.ceil(
                        max(
                            point[1]
                            for point in corners
                        )
                    )
                ),
            )

            if (
                right <= left
                or bottom <= top
            ):
                continue

            region_width = (
                right - left
            )

            region_height = (
                bottom - top
            )

            mosaic_region = result.copy(
                left,
                top,
                region_width,
                region_height,
            )

            reduced_width = max(
                1,
                region_width // block_size,
            )

            reduced_height = max(
                1,
                region_height // block_size,
            )

            reduced = mosaic_region.scaled(
                reduced_width,
                reduced_height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

            pixelated = reduced.scaled(
                region_width,
                region_height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )

            mosaic_path = QPainterPath()

            mosaic_path.moveTo(
                corners[0][0],
                corners[0][1],
            )

            for point_x, point_y in corners[
                1:
            ]:
                mosaic_path.lineTo(
                    point_x,
                    point_y,
                )

            mosaic_path.closeSubpath()

            painter = QPainter(
                result
            )

            painter.setClipPath(
                mosaic_path
            )

            painter.drawPixmap(
                left,
                top,
                pixelated,
            )

            painter.end()

        return result

    def create_rotated_crop_pixmap(
        self,
        x,
        y,
        w,
        h,
        angle,
        source_pixmap=None,
    ):
        if source_pixmap is None:
            source_pixmap = (
                self.current_pixmap
            )

        if source_pixmap is None:
            return QPixmap()

        # 回転していない枠は、
        # 従来どおりそのまま切り抜く
        if abs(angle) < 0.001:
            return source_pixmap.copy(
                int(x),
                int(y),
                int(w),
                int(h),
            )

        # 切り抜き先のサイズ
        crop_w = max(
            1,
            int(round(w)),
        )

        crop_h = max(
            1,
            int(round(h)),
        )

        result = QPixmap(
            crop_w,
            crop_h,
        )

        result.fill(
            Qt.GlobalColor.transparent
        )

        painter = QPainter(
            result
        )

        painter.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform,
            True,
        )

        # 出力画像の中心を原点にする
        painter.translate(
            crop_w / 2,
            crop_h / 2,
        )

        # 枠の回転を打ち消して水平化
        painter.rotate(
            -angle
        )

        # 元画像上の枠中心が、
        # 出力画像の中心へ来るよう移動
        center_x = x + w / 2
        center_y = y + h / 2

        painter.translate(
            -center_x,
            -center_y,
        )

        # 元画像を描画
        painter.drawPixmap(
            0,
            0,
            source_pixmap,
        )

        painter.end()

        return result

    def build_preview_crop_units(self):
        rects = self.preview_area.rects
        group_ids = self.preview_area.rect_group_ids

        units = []
        seen_group_ids = set()

        for index in range(len(rects)):
            group_id = None

            if index < len(group_ids):
                group_id = group_ids[index]

            if group_id is None:
                units.append(
                    {
                        "group_id": None,
                        "indexes": [index],
                    }
                )
                continue

            if group_id in seen_group_ids:
                continue

            member_indexes = [
                member_index
                for member_index, current_group_id
                in enumerate(group_ids)
                if current_group_id == group_id
            ]

            if not member_indexes:
                continue

            units.append(
                {
                    "group_id": group_id,
                    "indexes": member_indexes,
                }
            )

            seen_group_ids.add(
                group_id
            )

        return units

    def create_group_preview_pixmap_from_source(
        self,
        valid_members,
    ):
        if not valid_members:
            return QPixmap()

        if (
            self.current_pixmap is None
            or self.current_pixmap.isNull()
        ):
            return QPixmap()

        # ---------------------------------
        # グループ構成枠が
        # それぞれ異なる回転角度を持つか判定する
        # ---------------------------------
        reference_angle = float(
            valid_members[0]["angle"]
        )

        has_mixed_angles = False

        for member in valid_members[1:]:
            member_angle = float(
                member["angle"]
            )

            angle_difference = (
                (
                    member_angle
                    - reference_angle
                    + 180.0
                )
                % 360.0
            ) - 180.0

            if abs(
                angle_difference
            ) > 0.001:
                has_mixed_angles = True
                break

        # ---------------------------------
        # 構成枠ごとに角度が違う場合
        #
        # 各構成枠を独立して回転補正し、
        # 元画像上の位置関係を維持したまま
        # 1枚のグループ画像へ合成する。
        #
        # 同じ角度の場合はこの処理を使わず、
        # 下にある従来の和集合処理を使用する。
        # ---------------------------------
        if has_mixed_angles:
            left = int(
                math.floor(
                    min(
                        member["x"]
                        for member
                        in valid_members
                    )
                )
            )

            top = int(
                math.floor(
                    min(
                        member["y"]
                        for member
                        in valid_members
                    )
                )
            )

            right = int(
                math.ceil(
                    max(
                        member["x"]
                        + member["w"]
                        for member
                        in valid_members
                    )
                )
            )

            bottom = int(
                math.ceil(
                    max(
                        member["y"]
                        + member["h"]
                        for member
                        in valid_members
                    )
                )
            )

            if (
                right <= left
                or bottom <= top
            ):
                return QPixmap()

            result = QPixmap(
                right - left,
                bottom - top,
            )

            result.fill(
                Qt.GlobalColor.white
            )

            # モザイクは元画像座標で
            # 一度だけ適用してから、
            # 各構成枠を切り抜く。
            source_pixmap = (
                self.apply_mosaic_to_preview_pixmap(
                    self.current_pixmap,
                    self.preview_area.mosaic_rects,
                    self.preview_area.mosaic_rect_angles,
                )
            )

            painter = QPainter(
                result
            )

            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform,
                True,
            )

            for member in valid_members:
                member_pixmap = (
                    self.create_rotated_crop_pixmap(
                        member["x"],
                        member["y"],
                        member["w"],
                        member["h"],
                        member["angle"],
                        source_pixmap,
                    )
                )

                if member_pixmap.isNull():
                    continue

                destination_x = int(
                    round(
                        member["x"] - left
                    )
                )

                destination_y = int(
                    round(
                        member["y"] - top
                    )
                )

                painter.drawPixmap(
                    destination_x,
                    destination_y,
                    member_pixmap,
                )

            painter.end()

            return result

        # ---------------------------------
        # 全構成枠が同じ角度の場合
        #
        # 従来どおりグループ全体を
        # 1回だけ変換する。
        #
        # これにより重なり領域の
        # 継ぎ目を発生させない。
        # ---------------------------------
        group_angle = reference_angle

        # ---------------------------------
        # グループ全体を共通座標系へ変換する
        #
        # 各構成枠を個別回転するのではなく、
        # 全枠に同じ逆回転を適用したときの
        # 位置を計算する。
        # ---------------------------------
        angle_rad = math.radians(
            -group_angle
        )

        cos_a = math.cos(
            angle_rad
        )

        sin_a = math.sin(
            angle_rad
        )

        transformed_members = []

        for member in valid_members:
            center_x = (
                member["x"]
                + member["w"] / 2
            )

            center_y = (
                member["y"]
                + member["h"] / 2
            )

            transformed_center_x = (
                center_x * cos_a
                - center_y * sin_a
            )

            transformed_center_y = (
                center_x * sin_a
                + center_y * cos_a
            )

            transformed_members.append(
                {
                    "left": (
                        transformed_center_x
                        - member["w"] / 2
                    ),
                    "top": (
                        transformed_center_y
                        - member["h"] / 2
                    ),
                    "right": (
                        transformed_center_x
                        + member["w"] / 2
                    ),
                    "bottom": (
                        transformed_center_y
                        + member["h"] / 2
                    ),
                }
            )

        min_x = min(
            member["left"]
            for member in transformed_members
        )

        min_y = min(
            member["top"]
            for member in transformed_members
        )

        max_x = max(
            member["right"]
            for member in transformed_members
        )

        max_y = max(
            member["bottom"]
            for member in transformed_members
        )

        left = int(
            math.floor(min_x)
        )

        top = int(
            math.floor(min_y)
        )

        right = int(
            math.ceil(max_x)
        )

        bottom = int(
            math.ceil(max_y)
        )

        if (
            right <= left
            or bottom <= top
        ):
            return QPixmap()

        result = QPixmap(
            right - left,
            bottom - top,
        )

        result.fill(
            Qt.GlobalColor.white
        )

        # ---------------------------------
        # グループ構成領域を
        # 1つの和集合マスクへまとめる
        # ---------------------------------
        group_region = QRegion()

        for member in transformed_members:
            member_left = int(
                math.floor(
                    member["left"] - left
                )
            )

            member_top = int(
                math.floor(
                    member["top"] - top
                )
            )

            member_right = int(
                math.ceil(
                    member["right"] - left
                )
            )

            member_bottom = int(
                math.ceil(
                    member["bottom"] - top
                )
            )

            member_region = QRegion(
                member_left,
                member_top,
                member_right - member_left,
                member_bottom - member_top,
            )

            group_region = (
                group_region.united(
                    member_region
                )
            )

        # モザイクは元画像座標で一度だけ適用する
        source_pixmap = (
            self.apply_mosaic_to_preview_pixmap(
                self.current_pixmap,
                self.preview_area.mosaic_rects,
                self.preview_area.mosaic_rect_angles,
            )
        )

        painter = QPainter(
            result
        )

        painter.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform,
            True,
        )

        painter.setClipRegion(
            group_region
        )

        # ---------------------------------
        # 元画像全体を共通中心ではなく、
        # 同一の座標変換で1回だけ回転する。
        #
        # 構成枠ごとの回転処理は行わない。
        # ---------------------------------
        painter.translate(
            -left,
            -top,
        )

        painter.rotate(
            -group_angle
        )

        painter.drawPixmap(
            0,
            0,
            source_pixmap,
        )

        painter.end()

        return result

    def create_composite_crop_preview_pixmap(
        self,
        member_indexes,
        margin_px=0,
    ):
        if not member_indexes:
            return QPixmap()

        if (
            self.current_pixmap is None
            or self.current_pixmap.isNull()
        ):
            return QPixmap()

        valid_members = []

        for index in member_indexes:
            if (
                index < 0
                or index >= len(
                    self.preview_area.rects
                )
            ):
                continue

            x, y, w, h = (
                self.preview_area.rects[index]
            )

            if w <= 0 or h <= 0:
                continue

            angle = 0.0

            if index < len(
                self.preview_area.rect_angles
            ):
                angle = float(
                    self.preview_area.rect_angles[
                        index
                    ]
                )

            # 書き出し処理と同様に、
            # 各構成枠を余白分だけ拡張する
            crop_x = x - margin_px
            crop_y = y - margin_px
            crop_w = w + margin_px * 2
            crop_h = h + margin_px * 2

            # 元画像の範囲内に制限する
            left = max(
                0,
                int(round(crop_x)),
            )

            top = max(
                0,
                int(round(crop_y)),
            )

            right = min(
                self.current_pixmap.width(),
                int(round(crop_x + crop_w)),
            )

            bottom = min(
                self.current_pixmap.height(),
                int(round(crop_y + crop_h)),
            )

            if right <= left or bottom <= top:
                continue

            valid_members.append(
                {
                    "x": float(left),
                    "y": float(top),
                    "w": float(right - left),
                    "h": float(bottom - top),
                    "angle": angle,
                }
            )

        if not valid_members:
            return QPixmap()

        return (
            self.create_group_preview_pixmap_from_source(
                valid_members
            )
        )

    def clear_crop_preview(self):
        while self.crop_preview_list_layout.count():
            item = self.crop_preview_list_layout.takeAt(0)

            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        empty_label = QLabel(
            self.tr(
                "切り抜き結果が\nここに表示されます"
            )
        )
        empty_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.crop_preview_list_layout.addStretch()

        self.crop_preview_list_layout.addWidget(
            empty_label
        )

        self.crop_preview_list_layout.addStretch()

    def open_crop_preview_viewer(
        self,
        pixmap,
        title,
        preview_index=None,
    ):
        if pixmap.isNull():
            return

        preview_items = getattr(
            self,
            "crop_preview_items",
            [],
        )

        if (
            preview_index is None
            or not preview_items
            or preview_index < 0
            or preview_index >= len(preview_items)
        ):
            preview_items = [
                {
                    "pixmap": pixmap,
                    "title": title,
                }
            ]

            preview_index = 0

        dialog = CropPreviewDialog(
            preview_items,
            preview_index,
            self,
        )

        dialog.exec()

    def sync_crop_preview_to_selected_rect(
        self,
        rect_index,
    ):
        preview_rows = getattr(
            self,
            "crop_preview_rows",
            [],
        )

        if not preview_rows:
            return

        selected_widget = None

        for row_info in preview_rows:
            row_widget = row_info[
                "widget"
            ]

            member_indexes = row_info[
                "indexes"
            ]

            if rect_index in member_indexes:
                row_widget.setStyleSheet(
                    """
                    QWidget#cropPreviewRow {
                        border: 2px solid #2f80ed;
                        border-radius: 4px;
                        background-color: rgba(
                            47,
                            128,
                            237,
                            35
                        );
                    }
                    """
                )

                selected_widget = row_widget

            else:
                row_widget.setStyleSheet(
                    """
                    QWidget#cropPreviewRow {
                        border: 1px solid transparent;
                        border-radius: 4px;
                        background-color: transparent;
                    }
                    """
                )

        if selected_widget is not None:
            QTimer.singleShot(
                0,
                lambda widget=selected_widget:
                self.crop_preview_scroll.ensureWidgetVisible(
                    widget,
                    8,
                    8,
                ),
            )

    def update_crop_preview(self):
        if self.current_pixmap is None:
            return

        # 拡大プレビュー用の一覧を作り直す
        self.crop_preview_items = []

        # 中央キャンバスとの選択同期用に、
        # 各プレビュー行と元枠番号の対応も作り直す
        self.crop_preview_rows = []

        # 既存のプレビュー表示を全部削除
        while self.crop_preview_list_layout.count():
            item = (
                self.crop_preview_list_layout.takeAt(
                    0
                )
            )

            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        # 枠がない場合
        if not self.preview_area.rects:
            empty_label = QLabel(
                self.tr(
                    "切り抜き結果が\nここに表示されます"
                )
            )

            empty_label.setAlignment(
                Qt.AlignmentFlag.AlignCenter
            )

            self.crop_preview_list_layout.addStretch()

            self.crop_preview_list_layout.addWidget(
                empty_label
            )

            self.crop_preview_list_layout.addStretch()
            return

        crop_units = (
            self.build_preview_crop_units()
        )

        preview_margin_px = int(
            (
                self.margin_spin.value()
                / 25.4
            )
            * self.dpi_spin.value()
        )

        mosaic_rects = (
            self.preview_area.mosaic_rects
        )

        for unit_number, unit in enumerate(
            crop_units,
            start=1,
        ):
            member_indexes = unit[
                "indexes"
            ]

            group_id = unit[
                "group_id"
            ]

            if group_id is None:
                rect_index = (
                    member_indexes[0]
                )

                x, y, w, h = (
                    self.preview_area.rects[
                        rect_index
                    ]
                )

                angle = 0.0

                if rect_index < len(
                    self.preview_area.rect_angles
                ):
                    angle = (
                        self.preview_area.rect_angles[
                            rect_index
                        ]
                    )

                source_pixmap = (
                    self.apply_mosaic_to_preview_pixmap(
                        self.current_pixmap,
                        mosaic_rects,
                        self.preview_area.mosaic_rect_angles,
                    )
                )

                # 書き出しと同様に、
                # 切り抜き範囲を余白分だけ拡張する
                crop_x = x - preview_margin_px
                crop_y = y - preview_margin_px
                crop_w = w + preview_margin_px * 2
                crop_h = h + preview_margin_px * 2

                # 元画像の範囲内に収める
                left = max(
                    0,
                    int(round(crop_x)),
                )

                top = max(
                    0,
                    int(round(crop_y)),
                )

                right = min(
                    source_pixmap.width(),
                    int(round(crop_x + crop_w)),
                )

                bottom = min(
                    source_pixmap.height(),
                    int(round(crop_y + crop_h)),
                )

                if right <= left or bottom <= top:
                    continue

                crop_pixmap = (
                    self.create_rotated_crop_pixmap(
                        left,
                        top,
                        right - left,
                        bottom - top,
                        angle,
                        source_pixmap,
                    )
                )

                title_text = (
                    self.tr(
                        "写真 {number}"
                    ).format(
                        number=unit_number
                    )
                )

            else:
                crop_pixmap = (
                    self.create_composite_crop_preview_pixmap(
                        member_indexes,
                        preview_margin_px,
                    )
                )

                title_text = (
                    self.tr("グループ")
                    + f" G{group_id}"
                )

            if crop_pixmap.isNull():
                continue

            preview_index = len(
                self.crop_preview_items
            )

            self.crop_preview_items.append(
                {
                    "pixmap": crop_pixmap,
                    "title": title_text,
                }
            )

            # ---------------------------------
            # コンパクトなプレビュー行
            #
            # 左：サムネイル
            # 右：タイトル
            # ---------------------------------
            preview_row_widget = QWidget()

            preview_row_widget.setObjectName(
                "cropPreviewRow"
            )

            preview_row_widget.setStyleSheet(
                """
                QWidget#cropPreviewRow {
                    border: 1px solid transparent;
                    border-radius: 4px;
                    background-color: transparent;
                }
                """
            )

            available_preview_width = (
                self.crop_preview_scroll
                .viewport()
                .width()
            )

            narrow_preview = (
                available_preview_width < 175
            )

            if narrow_preview:
                preview_row_layout = QVBoxLayout(
                    preview_row_widget
                )
            else:
                preview_row_layout = QHBoxLayout(
                    preview_row_widget
                )

            preview_row_layout.setContentsMargins(
                4,
                3,
                4,
                3,
            )

            preview_row_layout.setSpacing(
                6
            )

            title_label = QLabel(
                title_text
            )

            title_font = title_label.font()
            title_font.setBold(True)

            title_label.setFont(
                title_font
            )

            if narrow_preview:
                title_label.setAlignment(
                    Qt.AlignmentFlag.AlignCenter
                )
            else:
                title_label.setAlignment(
                    Qt.AlignmentFlag.AlignVCenter
                    | Qt.AlignmentFlag.AlignLeft
                )

            preview_label = (
                ClickablePreviewLabel(
                    crop_pixmap,
                    title_text,
                    (
                        lambda clicked_pixmap,
                        clicked_title,
                        index=preview_index:
                        self.open_crop_preview_viewer(
                            clicked_pixmap,
                            clicked_title,
                            index,
                        )
                    ),
                )
            )

            preview_label.setAlignment(
                Qt.AlignmentFlag.AlignCenter
            )

            if narrow_preview:
                thumbnail_width = 88
                thumbnail_height = 66

                preview_box_width = 96
                preview_box_height = 72
            else:
                thumbnail_width = 96
                thumbnail_height = 72

                preview_box_width = 104
                preview_box_height = 80

            preview_pixmap = crop_pixmap.scaled(
                thumbnail_width,
                thumbnail_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

            preview_label.setPixmap(
                preview_pixmap
            )

            preview_label.setFixedSize(
                preview_box_width,
                preview_box_height,
            )

            preview_row_layout.addWidget(
                preview_label,
                0,
                Qt.AlignmentFlag.AlignCenter,
            )

            if narrow_preview:
                preview_row_layout.addWidget(
                    title_label,
                    0,
                    Qt.AlignmentFlag.AlignCenter,
                )
            else:
                preview_row_layout.addWidget(
                    title_label,
                    1,
                )

            self.crop_preview_rows.append(
                {
                    "widget": preview_row_widget,
                    "indexes": list(
                        member_indexes
                    ),
                }
            )

            self.crop_preview_list_layout.addWidget(
                preview_row_widget
            )

            self.crop_preview_list_layout.addSpacing(
                4
            )

        self.crop_preview_list_layout.addStretch()

        selected_rect = getattr(
            self.preview_area,
            "selected_rect",
            -1,
        )

        if selected_rect >= 0:
            self.sync_crop_preview_to_selected_rect(
                selected_rect
            )