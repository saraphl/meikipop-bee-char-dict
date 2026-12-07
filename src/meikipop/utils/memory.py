# meikipop/utils/memory.py
import ctypes
import logging
import sys
import time

logger = logging.getLogger(__name__)


class MemoryTrimmer:
    """Returns memory freed by native libraries (onnxruntime, Screen AI, ...) to the OS, at most once per interval.
    glibc keeps it otherwise, and fragmentation across threads slowly grows the process. No-op without glibc."""

    def __init__(self, interval: float = 60.0):
        self.interval = interval
        self._last = time.monotonic()
        self._trim = None
        if sys.platform.startswith("linux"):
            try:
                self._trim = ctypes.CDLL("libc.so.6").malloc_trim
                self._trim.argtypes, self._trim.restype = [ctypes.c_size_t], ctypes.c_int
            except (OSError, AttributeError) as e:
                logger.debug(f"malloc_trim not available, memory won't be trimmed: {e}")

    def maybe_trim(self):
        if self._trim is None or time.monotonic() - self._last < self.interval:
            return
        self._last = time.monotonic()
        try:
            start = time.perf_counter()
            self._trim(0)
            logger.debug(f"malloc_trim took {(time.perf_counter() - start) * 1000:.1f} ms")
        except Exception as e:
            logger.warning(f"malloc_trim failed, not trying again: {e}")
            self._trim = None
