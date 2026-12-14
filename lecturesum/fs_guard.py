"""Run filesystem calls that may block on a macOS folder-permission (TCC) prompt without hanging a request."""
import threading


def run(fn, timeout: float = 3.0):
    """Run fn() in a daemon thread. Returns (True, result), or (False, None) on timeout/error."""
    box: list = []

    def work():
        try:
            box.append((True, fn()))
        except Exception:
            box.append((False, None))

    t = threading.Thread(target=work, daemon=True, name="fs-guard")
    t.start()
    t.join(timeout)
    return box[0] if box else (False, None)


def timed_out(fn, timeout: float = 3.0):
    """Like run() but distinguishes: returns (ok, result, pending). pending=True only on timeout."""
    box: list = []

    def work():
        try:
            box.append((True, fn()))
        except Exception:
            box.append((False, None))

    t = threading.Thread(target=work, daemon=True, name="fs-guard")
    t.start()
    t.join(timeout)
    return (*box[0], False) if box else (False, None, True)
