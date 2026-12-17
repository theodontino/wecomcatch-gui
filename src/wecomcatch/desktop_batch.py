"""Shared desktop sync lifecycle. Platform adapters own UI access and storage."""

from enum import Enum, auto


class Fault(Enum):
    STALE = auto()
    NAVIGATION = auto()
    ITEM = auto()
    FATAL = auto()


def run_batch(rows, adapter, *, failure_limit=5):
    consecutive = 0
    try:
        for row in rows:
            if not adapter.begin(row):
                continue
            try:
                for attempt in range(2):
                    try:
                        adapter.capture(row, refresh=attempt > 0)
                        consecutive = 0
                        break
                    except Exception as error:
                        fault = adapter.classify(error)
                        if fault is Fault.FATAL:
                            raise
                        if fault is Fault.STALE and attempt == 0:
                            continue
                        if not adapter.failed(row, error):
                            return "failure_checkpoint_unavailable"
                        if fault in (Fault.STALE, Fault.NAVIGATION):
                            consecutive += 1
                            if consecutive >= max(1, failure_limit):
                                return "consecutive_navigation_failures"
                        else:
                            consecutive = 0
                        break
            except KeyboardInterrupt:
                adapter.interrupted()
                raise
            finally:
                adapter.finish(row)
        return None
    finally:
        adapter.restore()
