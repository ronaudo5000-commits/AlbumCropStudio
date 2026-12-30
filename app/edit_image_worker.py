from PySide6.QtCore import (
    QObject,
    QThread,
    Signal,
    Slot,
    Qt,
)

from app.edit_image_loader import (
    load_edit_rgb_data,
)


class EditImageWorker(QObject):
    """編集用画像1枚をバックグラウンドで読み込む。"""

    image_ready = Signal(
        str,
        int,
        int,
        object,
    )

    failed = Signal(
        str,
        str,
    )

    finished = Signal()

    def __init__(self, file_path):
        super().__init__()

        self.file_path = str(
            file_path
        )

    @Slot()
    def run(self):

        try:
            # 処理開始前の中断確認
            if (
                QThread.currentThread()
                .isInterruptionRequested()
            ):
                return

            width, height, data = (
                load_edit_rgb_data(
                    self.file_path
                )
            )

            # 読み込み中に中断が要求された場合は
            # 結果を画面側へ渡さない
            if (
                QThread.currentThread()
                .isInterruptionRequested()
            ):
                return

            self.image_ready.emit(
                self.file_path,
                width,
                height,
                data,
            )

        except Exception as e:

            if not (
                QThread.currentThread()
                .isInterruptionRequested()
            ):
                self.failed.emit(
                    self.file_path,
                    str(e),
                )

        finally:
            self.finished.emit()



class EditImageLoadController(QObject):
    """編集用画像のバックグラウンド読み込みを管理する。"""

    image_ready = Signal(
        str,
        int,
        int,
        object,
    )

    failed = Signal(
        str,
        str,
    )

    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self._thread = None
        self._worker = None
        self._cancel_requested = False

    def is_busy(self):
        """読み込み処理が存在するか確認する。"""

        return self._thread is not None

    def start(self, file_path):
        """画像1枚の読み込みを開始する。"""

        if self.is_busy():
            return False

        self._cancel_requested = False

        thread = QThread(self)

        worker = EditImageWorker(
            file_path
        )

        self._thread = thread
        self._worker = worker

        worker.moveToThread(thread)

        thread.started.connect(
            worker.run
        )

        worker.image_ready.connect(
            self._on_image_ready,
            Qt.ConnectionType.QueuedConnection,
        )

        worker.failed.connect(
            self._on_failed,
            Qt.ConnectionType.QueuedConnection,
        )

        # メインスレッドの待機中でも終了できるようにする
        worker.finished.connect(
            thread.quit,
            Qt.ConnectionType.DirectConnection,
        )

        thread.finished.connect(
            worker.deleteLater
        )

        thread.finished.connect(
            self._on_thread_finished,
            Qt.ConnectionType.QueuedConnection,
        )

        thread.start()

        return True

    @Slot(str, int, int, object)
    def _on_image_ready(
        self,
        file_path,
        width,
        height,
        data,
    ):
        # 中断後に届いた古い結果は破棄する
        if self._cancel_requested:
            return

        self.image_ready.emit(
            file_path,
            width,
            height,
            data,
        )

    @Slot(str, str)
    def _on_failed(
        self,
        file_path,
        message,
    ):
        if self._cancel_requested:
            return

        self.failed.emit(
            file_path,
            message,
        )

    @Slot()
    def _on_thread_finished(self):

        thread = self._thread

        self._thread = None
        self._worker = None

        if thread is not None:
            thread.deleteLater()

        self.finished.emit()

    def cancel(self):
        """実行中の読み込みに中断を要求する。"""

        if self._thread is None:
            return False

        self._cancel_requested = True

        self._thread.requestInterruption()

        return True

    def shutdown(self, timeout_ms=5000):
        """読み込み処理の安全な終了を待つ。"""

        thread = self._thread

        if thread is None:
            return True

        self.cancel()

        thread.quit()

        return thread.wait(timeout_ms)