import logging
import queue
import threading

from .naming import credential_name
from .openbao_client import OpenBaoClient, OpenBaoError
from .request_store import RequestStore, TokenResult

logger = logging.getLogger(__name__)


class TokenWorker:
    def __init__(
        self,
        job_queue: queue.Queue[str | None],
        request_store: RequestStore,
        openbao_client: OpenBaoClient,
    ) -> None:
        self._queue = job_queue
        self._store = request_store
        self._openbao = openbao_client
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="token-worker", daemon=True
        )

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def process_one(self, request_id: str) -> None:
        record = self._store.claim(request_id)
        if record is None:
            return
        cred = credential_name(record.provider, record.user_id)
        try:
            token_data = self._openbao.read_access_token(
                cred_name=cred,
                minimum_seconds=record.minimum_seconds,
            )
        except OpenBaoError as exc:
            logger.warning(
                "token request failed provider=%s status=%s",
                record.provider,
                exc.status_code,
            )
            self._store.fail(record.request_id, str(exc), exc.status_code)
            return
        except Exception:
            logger.exception("unexpected error fulfilling token request")
            self._store.fail(record.request_id, "internal token retrieval error", 500)
            return

        self._store.fulfill(
            record.request_id,
            TokenResult(
                access_token=token_data["access_token"],
                token_type=token_data["token_type"],
                expire_time=token_data["expire_time"],
            ),
        )

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                request_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if request_id is None:
                    return
                self.process_one(request_id)
            finally:
                self._queue.task_done()
