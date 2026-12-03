"""Entry point of the loopback-only ARM64 Termux UI test package."""

import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import runpy
import sys
from threading import Thread
import time

from sitecustomize import check_namespace


class OfflineResponse(BaseHTTPRequestHandler):
    def reject(self):
        self.send_error(503, "Offline test")

    do_CONNECT = do_GET = do_POST = do_HEAD = reject


def wait_for_local_ui(url):
    """Gradio's three-second HEAD timeout can expire during QEMU's first render."""
    import httpx

    if url.rstrip("/") != "http://127.0.0.1:7860":
        return False
    with httpx.Client(trust_env=False, timeout=60) as client:
        for _ in range(3):
            try:
                response = client.head(url)
                if response.status_code == 200:
                    Path("/app/.ui-ready").touch()
                    return True
                print(
                    f"Offline UI readiness: HTTP {response.status_code}",
                    file=sys.stderr,
                )
            except httpx.RequestError as error:
                print(f"Offline UI readiness: {error!r}", file=sys.stderr)
            time.sleep(0.5)
    return False


def main():
    check_namespace()
    directory = Path(__file__).resolve().parent
    os.chdir(directory)
    sys.path.insert(0, str(directory))
    os.environ.update(
        GRADIO_ANALYTICS_ENABLED="False",
        HF_HUB_OFFLINE="1",
        BTB_CONFIG_PATH="/app/config.json",
        BROWSER="/bin/false",
    )
    sys.argv = [
        str(directory / "main.py"),
        "ui",
        "--server-name",
        "127.0.0.1",
        "--port",
        "7860",
    ]
    with ThreadingHTTPServer(("127.0.0.1", 0), OfflineResponse) as responder:
        proxy = f"http://127.0.0.1:{responder.server_port}"
        for key in ("http_proxy", "https_proxy", "all_proxy"):
            os.environ[key] = os.environ[key.upper()] = proxy
        os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"
        Thread(target=responder.serve_forever, daemon=True).start()
        from gradio import networking

        networking.url_ok = wait_for_local_ui
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
