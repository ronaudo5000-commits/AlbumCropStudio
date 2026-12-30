
from pathlib import Path

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (
    QWidget,
    QGridLayout,
    QVBoxLayout,
    QLabel,
    QFrame,
    QSizePolicy,
)


class FitImageLabel(QLabel):
    """表示領域に合わせて画像全体を縮小・拡大する。"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.source_pixmap = None

        self.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.setMinimumSize(0, 0)

        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )

    def set_source_pixmap(self, pixmap):
        self.source_pixmap = pixmap
        self.update_scaled_pixmap()

    def update_scaled_pixmap(self):
        if (
            self.source_pixmap is None
            or self.source_pixmap.isNull()
        ):
            return

        available_size = self.contentsRect().size()

        if (
            available_size.width() <= 0
            or available_size.height() <= 0
        ):
            return

        scaled_pixmap = self.source_pixmap.scaled(
            available_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        self.setPixmap(scaled_pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)

        self.update_scaled_pixmap()


class MultiPageOverview(QWidget):
    """最大5ページを2列で表示する読み取り専用ビュー。"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.grid = QGridLayout(self)

        self.grid.setSpacing(12)

        self.grid.setContentsMargins(
            12, 12, 12, 12
        )

        # 中央エリアの幅を狭くできるようにする
        self.setMinimumSize(0, 0)

        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        # 2列を同じ比率で伸縮させる
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)

    def set_pages(
        self,
        image_paths,
        load_preview_images=True,
        show_loading_placeholders=False,
    ):
        # 既存の表示内容を破棄する
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        # 最大5枚まで表示
        for index, image_path in enumerate(
            list(image_paths)[:5]
        ):
            card = QFrame(self)

            card.setFrameShape(
                QFrame.Shape.StyledPanel
            )

            # 縦方向は高さを確保してスクロール
            card.setMinimumHeight(350)
            card.setMinimumWidth(0)

            layout = QVBoxLayout(card)

            image_label = FitImageLabel()

            # 閲覧用画像が必要な場合だけ縮小読み込みする
            if load_preview_images:
                reader = QImageReader(
                    str(image_path)
                )

                reader.setAutoTransform(True)

                source_size = reader.size()

                if source_size.isValid():
                    scaled_size = source_size.scaled(
                        QSize(900, 650),
                        Qt.AspectRatioMode.KeepAspectRatio,
                    )

                    reader.setScaledSize(scaled_size)

                image = reader.read()

                if not image.isNull():
                    pixmap = QPixmap.fromImage(image)

                    image_label.set_source_pixmap(
                        pixmap
                    )
                else:
                    image_label.setText(
                        "画像を表示できません"
                    )

            else:
                # 編集用キャンバスに置き換わるため、
                # ここでは画像ファイルを読み込まない
                if show_loading_placeholders:
                    image_label.setText(
                        self.tr("読み込み中...")
                    )
                else:
                    image_label.setText(
                        self.tr("画像を表示できません")
                    )

            title = QLabel(
                f"{index + 1:02d}  "
                f"{Path(image_path).name}"
            )

            title.setAlignment(
                Qt.AlignmentFlag.AlignCenter
            )

            title.setWordWrap(True)
            title.setMinimumWidth(0)

            layout.addWidget(
                image_label,
                1,
            )

            layout.addWidget(title)

            # 標準は2列表示
            row = index // 2
            column = index % 2


            self.grid.addWidget(
                card,
                row,
                column,
            )


    def set_page_load_failed(self, page_index):
        """指定ページの読み込み失敗を表示する。"""

        if (
            type(page_index) is not int
            or page_index < 0
        ):
            return False

        row = page_index // 2
        column = page_index % 2

        item = self.grid.itemAtPosition(
            row,
            column,
        )

        if item is None:
            return False

        card = item.widget()

        if card is None:
            return False

        layout = card.layout()

        if layout is None or layout.count() == 0:
            return False

        widget = layout.itemAt(0).widget()

        # 読み込み済みの編集用キャンバスは変更しない
        if not isinstance(widget, FitImageLabel):
            return False

        # すでに閲覧用画像がある場合も変更しない
        if widget.source_pixmap is not None:
            return False

        widget.setText(
            self.tr("画像を表示できません")
        )

        return True


    def enable_page_edit_canvas(
        self,
        page_index,
        pixmap,
    ):
        """指定ページを編集用キャンバスに置き換える。"""

        from app.photo_canvas import PhotoCanvas

        if (
            type(page_index) is not int
            or page_index < 0
        ):
            return None

        if (
            not isinstance(pixmap, QPixmap)
            or pixmap.isNull()
        ):
            return None

        # ページ番号から現在の2列表示上の位置を求める
        row = page_index // 2
        column = page_index % 2

        item = self.grid.itemAtPosition(
            row,
            column,
        )

        if item is None:
            return None

        card = item.widget()

        if card is None:
            return None

        layout = card.layout()

        if layout is None or layout.count() == 0:
            return None

        old_label = layout.itemAt(0).widget()

        if old_label is None:
            return None

        # すでに編集用キャンバスなら再生成しない
        if isinstance(old_label, PhotoCanvas):
            return old_label

        # MainWindow側で取得した元画像を使用する
        canvas = PhotoCanvas()
        canvas.setMinimumHeight(350)
        canvas.set_image(pixmap)

        layout.replaceWidget(old_label, canvas)

        old_label.hide()
        old_label.deleteLater()

        return canvas


    def enable_first_page_edit_trial(self, pixmap):
        """従来の1枚目の試験機能を共通処理へ接続する。"""

        return self.enable_page_edit_canvas(
            0,
            pixmap,
        )


    def get_page_canvas(self, page_index):
        """指定ページの現在有効な編集用キャンバスを取得する。"""
        from app.photo_canvas import PhotoCanvas

        if (
            type(page_index) is not int
            or page_index < 0
        ):
            return None

        row = page_index // 2
        column = page_index % 2

        item = self.grid.itemAtPosition(
            row,
            column,
        )

        if item is None:
            return None

        card = item.widget()

        if card is None:
            return None

        layout = card.layout()

        if layout is None or layout.count() == 0:
            return None

        widget = layout.itemAt(0).widget()

        if not isinstance(widget, PhotoCanvas):
            return None

        return widget

