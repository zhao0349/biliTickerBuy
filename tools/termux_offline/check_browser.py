"""Inspect the live Chrome accessibility tree through private DevTools pipes."""

import contextlib
import json
import os
import select
import signal
import sys
import time


class Chrome:
    def __init__(self, command):
        self.errors = {"javascript": [], "resources": []}
        self.buffer = bytearray()
        self.sequence = 0
        self.session = None
        read_commands, self.write = os.pipe()
        self.read, write_events = os.pipe()
        # Chrome reads NUL-delimited JSON from fd 3 and writes to fd 4.
        self.pid = os.posix_spawn(
            command[0],
            command,
            os.environ,
            file_actions=[
                (os.POSIX_SPAWN_DUP2, read_commands, 3),
                (os.POSIX_SPAWN_DUP2, write_events, 4),
                (os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0),
                (
                    os.POSIX_SPAWN_OPEN,
                    2,
                    "chrome.log",
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                    0o600,
                ),
            ],
        )
        os.close(read_commands)
        os.close(write_events)

    def close(self):
        os.close(self.write)
        os.close(self.read)
        with contextlib.suppress(ProcessLookupError):
            os.kill(self.pid, signal.SIGTERM)
        os.waitpid(self.pid, 0)

    def request(self, method, **params):
        self.sequence += 1
        command = {"id": self.sequence, "method": method, "params": params}
        if self.session:
            command["sessionId"] = self.session
        os.write(self.write, json.dumps(command).encode() + b"\0")
        deadline = time.monotonic() + 10
        while True:
            end = self.buffer.find(0)
            if end < 0:
                if not select.select(
                    [self.read], [], [], max(0, deadline - time.monotonic())
                )[0]:
                    raise TimeoutError(f"Chrome did not respond to {method}")
                packet = os.read(self.read, 65536)
                if not packet:
                    raise BrokenPipeError("Chrome closed the DevTools pipe")
                self.buffer.extend(packet)
                continue
            message = json.loads(self.buffer[:end])
            del self.buffer[: end + 1]
            if message.get("id") == self.sequence:
                if "error" in message:
                    raise RuntimeError(message["error"]["message"])
                return message["result"]
            self.record(message.get("method"), message.get("params", {}))

    def record(self, method, params):
        group = "javascript"
        if method == "Runtime.exceptionThrown":
            exc = params["exceptionDetails"]
            text = exc.get("exception", {}).get("description") or exc["text"]
        elif method == "Runtime.consoleAPICalled" and params["type"] == "error":
            text = " ".join(
                str(arg.get("value") or arg.get("description") or "")
                for arg in params["args"]
            )
        elif method == "Log.entryAdded" and params["entry"]["level"] == "error":
            group = "resources"
            entry = params["entry"]
            text = entry["text"] + " " + entry.get("url", "")
        else:
            return
        text = (text.strip().splitlines() or [""])[0][:240]
        if text and len(self.errors[group]) < 3 and text not in self.errors[group]:
            self.errors[group].append(text)


def check(address, command):
    title, labels, error = "", [], ""
    chrome = Chrome(
        [
            *command,
            "--headless",
            "--disable-gpu",
            "--remote-debugging-pipe",
            "about:blank",
        ]
    )
    try:
        target = chrome.request("Target.createTarget", url="about:blank")["targetId"]
        chrome.session = chrome.request(
            "Target.attachToTarget", targetId=target, flatten=True
        )["sessionId"]
        for domain in ("Runtime", "Page", "Log", "Accessibility"):
            chrome.request(domain + ".enable")
        chrome.request("Page.navigate", url=address)
        for _ in range(3):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                title = chrome.request(
                    "Runtime.evaluate", expression="document.title", returnByValue=True
                )["result"].get("value", "")
                tree = chrome.request("Accessibility.getFullAXTree")
                labels = [
                    node.get("name", {}).get("value", "").strip()
                    for node in tree["nodes"]
                    if not node["ignored"]
                    and node.get("role", {}).get("value") == "tab"
                ]
                if (
                    "bilitickerbuy" in title.casefold()
                    and len(labels) >= 2
                    and any(labels)
                ):
                    print(
                        json.dumps(
                            {
                                "title": title,
                                "rendered_tabs": len(labels),
                                "tabs": [label for label in labels if label][:8],
                            },
                            ensure_ascii=False,
                        )
                    )
                    return True
                time.sleep(0.5)
    except (OSError, RuntimeError) as exc:
        error = str(exc)
    finally:
        chrome.close()
    errors = chrome.errors["javascript"] + chrome.errors["resources"]
    if error:
        errors.append(error[:240])
    print(
        json.dumps(
            {
                "title": title,
                "rendered_tabs": len(labels),
                "tabs": labels[:8],
                "errors": errors,
            },
            ensure_ascii=False,
        ),
        file=sys.stderr,
    )
    return False


if __name__ == "__main__":
    sys.exit(0 if check(sys.argv[1], sys.argv[2:]) else 1)
