import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = ROOT / "service"
SCRIPTS_DIR = ROOT / "scripts"
for p in (str(SERVICE_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest

from fake_openbao import FakeOpenBaoServer
from local_oidc_server import LocalOIDCServer


@pytest.fixture()
def oidc_server():
    server = LocalOIDCServer()
    server.register_client("client-1", "super-secret-1")
    server.start()
    yield server
    server.stop()


@pytest.fixture()
def fake_openbao():
    server = FakeOpenBaoServer(expected_token="scoped-service-token", mount="oauth2")
    server.start()
    yield server
    server.stop()
