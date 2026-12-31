"""Host development launcher checks. No real login, Docker or model traffic."""

from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import SecretStr, ValidationError

from app.scripts import dev


@pytest.fixture
def local_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    backend = tmp_path / "backend"
    backend.mkdir()
    monkeypatch.chdir(backend)
    (backend / ".env").write_text("APP_AI_PROVIDER=disabled\n")
    (tmp_path / ".env").write_text(
        "APP_AI_PROVIDER=codex_proxy\nAPP_CODEX_PROXY_API_KEY=local-only\n"
        "APP_CODEX_PROXY_URL=http://127.0.0.1:18080/v1\nAPP_CODEX_PROXY_AUTOSTART=true\n"
    )
    return tmp_path


def test_dev_provider_precedence(local_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = dev.DevSettings()
    assert dev.proxy_port(settings) == 18080
    assert settings.ai_model == settings.ai_smaller_llm_model == "gpt-6-luna"
    monkeypatch.setenv("APP_AI_MODEL", "gpt-6.1-terra")
    assert dev.DevSettings().ai_model == "gpt-6.1-terra"
    monkeypatch.setenv("APP_AI_PROVIDER", "mock")
    assert dev.proxy_port(dev.DevSettings()) is None


def test_local_proxy_is_opt_in(local_config: Path) -> None:
    (local_config / ".env").unlink()
    settings = dev.DevSettings(ai_provider="codex_proxy", codex_proxy_api_key=SecretStr("test"))
    assert dev.proxy_port(settings) is None


def test_no_production_or_docker_host_listener(local_config: Path) -> None:
    with pytest.raises(ValidationError, match="development only"):
        dev.DevSettings(environment="production", session_secure_cookie=True)
    with pytest.raises(ValueError, match="loopback"):
        dev.proxy_port(dev.DevSettings(codex_proxy_url="http://host.docker.internal:8080/v1"))


def test_isolated_proxy_environment(local_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dev, "PROXY", local_config)
    monkeypatch.setenv("CODEX_HOME", str(local_config / "cli"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "unrelated")
    settings = dev.DevSettings()
    with pytest.raises(SystemExit, match="codex-proxy-install"):
        dev.start_proxy(settings, 18080)
    route = local_config / "dist/routes/chat.js"
    route.parent.mkdir(parents=True)
    route.touch()
    with patch.object(dev.subprocess, "Popen") as launch:
        dev.start_proxy(settings, 18080)
    env = launch.call_args.kwargs["env"]
    assert set(env) == {"APP_CODEX_PROXY_API_KEY", "CODEX_AUTH_FILE", "PATH"}
    assert env["APP_CODEX_PROXY_API_KEY"] == "local-only"
    assert env["CODEX_AUTH_FILE"] == str(local_config / "cli/auth.json")
    assert "local-only" not in str(launch.call_args.args)


@pytest.mark.parametrize("ready", [True, False])
def test_dev_services_start_after_proxy_and_stop_together(local_config: Path, ready: bool) -> None:
    with (
        patch.object(dev, "start_proxy") as start,
        patch.object(dev.subprocess, "Popen") as launch,
        patch.object(dev, "stop_group") as stop,
        patch.object(dev.select, "select", return_value=([1], [], [])),
        patch.object(dev.signal, "signal"),
        patch.object(dev.os, "chdir"),
    ):
        proxy = start.return_value
        proxy.stdout.readline.return_value = b"ready\n" if ready else b""
        proxy.poll.return_value = None
        launch.return_value.poll.return_value = 1
        error = "backend-dev stopped unexpectedly" if ready else "failed to start"
        with pytest.raises(SystemExit, match=error):
            dev.main()
        assert launch.call_count == (3 if ready else 0)
        assert stop.call_count == launch.call_count + 1
        stop.assert_called_with(proxy)
