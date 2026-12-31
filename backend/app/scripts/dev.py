"""Supervise the optional loopback Codex Proxy for host development."""

import os
import select
import signal
import subprocess
from contextlib import ExitStack
from pathlib import Path
from time import sleep
from urllib.parse import urlsplit

from pydantic_settings import SettingsConfigDict

from app.core.config import Settings

ROOT = Path(__file__).resolve().parents[3]
PROXY = Path.home() / ".local/share/workagentive/codex-proxy/e95c070"


class DevSettings(Settings):
    # Match backend-dev/worker-dev precedence without exporting .env to Next.js.
    model_config = SettingsConfigDict(env_file=(".env", "../.env"))
    codex_proxy_autostart: bool = False


def proxy_port(settings: DevSettings) -> int | None:
    if settings.ai_provider != "codex_proxy" or not settings.codex_proxy_autostart:
        return None
    url = urlsplit(settings.codex_proxy_url)
    if url.hostname not in {"127.0.0.1", "localhost"} or not url.port:
        raise ValueError("Managed Codex Proxy requires a loopback URL")
    return url.port


def start_proxy(settings: DevSettings, port: int) -> subprocess.Popen[bytes]:
    if not (PROXY / "dist/routes/chat.js").is_file():
        raise SystemExit("Run make codex-proxy-install before enabling Codex Proxy autostart.")
    assert settings.codex_proxy_api_key is not None
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
    return subprocess.Popen(
        ["node", ROOT / "scripts/codex-proxy.mjs", str(port)],
        cwd=PROXY,
        env={
            "PATH": os.environ["PATH"],
            "CODEX_AUTH_FILE": str(codex_home / "auth.json"),
            "APP_CODEX_PROXY_API_KEY": settings.codex_proxy_api_key.get_secret_value(),
        },
        stdout=subprocess.PIPE,
        start_new_session=True,
    )


def stop_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def main() -> int:
    settings = DevSettings()
    port = proxy_port(settings)
    os.chdir(ROOT)
    make = ["make", "--no-print-directory"]
    targets = ("backend-dev", "frontend-dev", "worker-dev")
    if port is None:
        os.execvp(make[0], [*make, "-j3", *targets])

    if settings.redis_url:
        redis = urlsplit(settings.redis_url.get_secret_value())
        if redis.hostname in {"localhost", "127.0.0.1"}:
            subprocess.run([*make, "redis-up", f"REDIS_PORT={redis.port or 6379}"], check=True)

    def terminate(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    with ExitStack() as stack:
        proxy = start_proxy(settings, port)
        stack.callback(stop_group, proxy)
        assert proxy.stdout is not None
        if (
            not select.select([proxy.stdout], [], [], 10)[0]
            or proxy.stdout.readline() != b"ready\n"
        ):
            raise SystemExit("Codex Proxy failed to start. Check the installation, port and login.")
        print(f"Codex Proxy ready on 127.0.0.1:{port} ({settings.ai_model})", flush=True)
        services = {"Codex Proxy": proxy}
        for target in targets:
            process = subprocess.Popen([*make, target], start_new_session=True)
            stack.callback(stop_group, process)
            services[target] = process
        while True:
            for name, service in services.items():
                if service.poll() is not None:
                    raise SystemExit(f"{name} stopped unexpectedly (exit {service.returncode}).")
            sleep(0.25)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
