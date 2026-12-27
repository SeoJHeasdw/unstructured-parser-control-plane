"""업무 자료 색인 작업의 진행 상태와 합류."""
import threading


class Syncer:
    """기준 폴더와 색인을 맞추는 작업. 저장소마다 한 번에 하나만 돌고, 여러 화면이 같은 작업의 진행을 본다."""

    def __init__(self):
        self.guard = threading.Lock()
        self.finished = None
        self.retry = self.asked = False
        self.stage, self.done, self.total = "", 0, 0
        self.error = None
        self.unread, self.full = [], False

    def begin(self, work, retry_errors=False, *, fresh=False):
        """작업을 시작하거나 돌고 있는 작업에 합류한다. fresh면 지금 이후의 폴더를 반드시 다시 훑는다."""
        with self.guard:
            running = self.finished is not None and not self.finished.is_set()
            self.retry |= retry_errors
            if running:
                self.asked |= fresh or retry_errors
                return self.finished
            self.finished, self.asked, self.error = threading.Event(), False, None
            self.stage, self.done, self.total = "폴더 확인", 0, 0
            threading.Thread(target=self._run, args=(work, self.finished), name="standards-sync", daemon=True).start()
            return self.finished

    def _run(self, work, finished):
        while True:
            with self.guard:
                retry, self.retry, self.asked = self.retry, False, False
            try:
                work(retry, self)
            except Exception as exc:  # noqa: BLE001 — 기다리는 요청이 다시 올린다
                self.error = exc
            with self.guard:
                if self.asked and self.error is None:
                    self.stage, self.done, self.total = "폴더 확인", 0, 0
                    continue
                finished.set()
                return

    def state(self):
        with self.guard:
            running = self.finished is not None and not self.finished.is_set()
            return {"running": running, "stage": self.stage, "done": self.done, "total": self.total,
                    **({"unread": self.unread[:20], "unread_count": len(self.unread)} if self.unread else {}),
                    **({"full": True} if self.full else {})}
