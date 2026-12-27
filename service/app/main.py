import atexit
import queue

from flask import Flask, Response, jsonify

from .config import Settings, load_settings
from .logging_setup import configure_logging
from .openbao_client import OpenBaoClient
from .request_store import RequestStore
from .routes import api
from .state_store import StateStore
from .worker import TokenWorker


def create_app(
    settings: Settings | None = None,
    openbao_client: OpenBaoClient | None = None,
    start_worker: bool = True,
) -> Flask:
    cfg = settings or load_settings()
    configure_logging(cfg.log_level)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = cfg.max_content_bytes

    bao = openbao_client or OpenBaoClient(
        addr=cfg.openbao_addr,
        token=cfg.openbao_token,
        mount=cfg.openbao_mount,
        connect_timeout=cfg.openbao_connect_timeout,
        read_timeout=cfg.openbao_read_timeout,
    )
    state_store = StateStore(ttl_seconds=cfg.state_ttl_seconds)
    request_store = RequestStore(ttl_seconds=cfg.request_ttl_seconds)
    job_queue: queue.Queue[str | None] = queue.Queue(maxsize=cfg.max_queue_size)
    worker = TokenWorker(job_queue, request_store, bao)

    app.extensions["settings"] = cfg
    app.extensions["openbao_client"] = bao
    app.extensions["state_store"] = state_store
    app.extensions["request_store"] = request_store
    app.extensions["job_queue"] = job_queue
    app.extensions["token_worker"] = worker

    app.register_blueprint(api)

    @app.errorhandler(413)
    def _handle_too_large(_exc: Exception) -> tuple[Response, int]:
        return jsonify({"error": "request body too large"}), 413

    if start_worker:
        worker.start()
        atexit.register(worker.stop)

    return app
