import os

import pytest
import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Testler gerçek sitelere istek atmasın, yalnızca bu bilgisayardaki sahte sunucular kullanılsın."""
    send = requests.Session.send

    def guarded(self, request, **kw):
        assert request.url.startswith(("http://127.0.0.1", "http://localhost")), f"gerçek ağ isteği: {request.url}"
        return send(self, request, **kw)
    monkeypatch.setattr(requests.Session, "send", guarded)


@pytest.fixture(autouse=True)
def own_settings_folder(tmp_path_factory, monkeypatch):
    """Testler kullanıcının ayarlarını okumasın ve değiştirmesin."""
    monkeypatch.setenv("APPDATA", str(tmp_path_factory.mktemp("ayar")))
