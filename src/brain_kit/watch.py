"""The background loop: inbox and waiting sessions in, filed pages out."""
from __future__ import annotations

import fcntl
import logging
import time

from .config import Brain, BrainError
from .ingest import Ingestor, Scanner, adopt_existing, being_written
from .sessions import file_pending
from .state import State

log = logging.getLogger("brain")


def watch(brain: Brain, once: bool = False, poll: float = 2.0) -> None:
    st = State(brain)
    with open(brain.state / "watch.lock", "a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BrainError("The watcher is already running for this brain.")
        adopt_existing(brain, st)
        scanner, ing, last_error = Scanner(brain), Ingestor(brain, st), ""
        log.info("watching %s", brain.inbox)
        while True:
            more = False
            try:
                brain.reload()
                (brain.state / "heartbeat").write_text(str(time.time()))
                file_pending(brain, st)
                ready, more = scanner.scan()
                resting = {i["path"] for i in st.find(status="waiting") if i["next_try"] > time.time()}
                for path in ready:
                    if str(path.relative_to(brain.inbox)) in resting:
                        continue
                    if being_written(path):
                        more = True
                        continue
                    if path.exists() or path.is_symlink():
                        ing.handle(path)
                        (brain.state / "heartbeat").write_text(str(time.time()))
                for item in [*st.find(status="waiting"), *st.find(status="queued")]:
                    p = brain.inbox / item["path"]
                    if not p.exists():
                        st.set(item["id"], status="gone", reason="removed from the inbox before it was filed")
                last_error = ""
            except Exception as e:  # keep the service alive; report each new problem once
                if str(e) != last_error:
                    log.exception("problem in the watcher")
                    last_error = str(e)
                if once:
                    raise
            if once and not more:
                return
            time.sleep(0.2 if once else poll)


def watcher_alive(brain: Brain) -> bool:
    """True if some process holds the watcher lock."""
    path = brain.state / "watch.lock"
    if not path.exists():
        return False
    try:
        with open(path) as fh:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
    except BlockingIOError:
        return True
    except OSError:
        return False
