"""Background worker: python -m bb.worker. Restart-safe because all state lives in the database."""
from __future__ import annotations
import logging
import signal
import time
from .config import get_settings
from .db import get_factory
from .interpreter import build_interpreter
from .mail import build_adapter
from .services.core import Core
from .services.runner import run_cycle

log = logging.getLogger("bb.worker")
_stop = False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    interp = build_interpreter(s)
    adapter = build_adapter(s)
    signal.signal(signal.SIGTERM, lambda *_: globals().__setitem__("_stop", True))
    signal.signal(signal.SIGINT, lambda *_: globals().__setitem__("_stop", True))
    log.info("worker started (email=%s live=%s interpreter=%s poll=%ss)", s.email_provider, s.live_available, interp.name, s.worker_poll_seconds)
    while not _stop:
        sess = get_factory()()
        try:
            out = run_cycle(Core(sess, adapter, interp, s))
            if out.get("finalized") or out.get("jobs") or out.get("reminders_queued"):
                log.info("cycle: %s", out)
        except Exception:   # noqa: BLE001
            sess.rollback()
            log.exception("cycle failed; will retry")
        finally:
            sess.close()
        for _ in range(s.worker_poll_seconds):
            if _stop:
                break
            time.sleep(1)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
