"""Works through the app's waiting list: starts the next folder when nothing is running.

Started by engine.queue_add() as its own background program, so the list keeps moving
while the app's window is closed. It ends by itself when the list is empty.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine  # noqa: E402


def log(msg: str) -> None:
    try:
        with open(engine.install_dir() / "app_queue_log.txt", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except OSError:
        pass


def main() -> int:
    while True:
        if engine.active_runs():
            time.sleep(10)
            continue
        item = engine.queue_next()
        if item is None:
            return 0
        try:
            engine.start(item["folder"], item["sensor"], item["profile"], item.get("force", False),
                         item.get("delete_bin", True), item.get("fps"), item.get("skip_start"))
            log(f"started {item['folder']}")
        except Exception as exc:        # a folder that is gone must not stop the rest of the list
            log(f"skipped {item.get('folder')}: {exc}")
        time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
