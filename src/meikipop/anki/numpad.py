# meikipop/anki/numpad.py
import logging
import os
import selectors
import threading

from meikipop.config.config import IS_LINUX

logger = logging.getLogger(__name__)

RESCAN_INTERVAL_SECONDS = 5


class NumpadListener(threading.Thread):
    """
    Reports numpad digit presses (1-9, 0 as 10) from evdev devices while Num Lock is on, regardless of the focused window.
    Doesn't grab the devices, so the keys still reach the focused app. Requires read access to /dev/input.
    """

    def __init__(self, on_digit):
        super().__init__(daemon=True, name="NumpadListener")
        self.on_digit = on_digit

    def run(self):
        if not IS_LINUX:
            logger.warning("Anki: Numpad shortcuts are only supported on Linux.")
            return
        try:
            import evdev
            from evdev import ecodes
        except ImportError:
            logger.warning("Anki: python-evdev is not installed, numpad shortcuts are disabled.")
            return

        digit_codes = {getattr(ecodes, f'KEY_KP{n}'): (n or 10) for n in range(10)}
        selector = selectors.DefaultSelector()
        ignored_nodes = set()  # readable devices without a numpad, e.g. mice

        def node_of(path):
            # a reconnected device can get the path of another one, but its node is new
            stat = os.stat(path)
            return path, stat.st_ino, stat.st_ctime_ns

        def is_num_lock_off():
            # the desktop keeps the LEDs of all keyboards in sync; without any such LED the state is unknown
            states = []
            for key in list(selector.get_map().values()):
                try:
                    if ecodes.LED_NUML in key.fileobj.capabilities().get(ecodes.EV_LED, []):
                        states.append(ecodes.LED_NUML in key.fileobj.leds())
                except OSError:  # unplugged meanwhile
                    pass
            return bool(states) and not any(states)

        def rescan():
            # picks up keyboards plugged in or re-enumerated (e.g. after suspend) since the last scan
            try:
                nodes = {}
                for path in evdev.list_devices():
                    try:
                        nodes[path] = node_of(path)
                    except OSError:  # unplugged meanwhile
                        pass
                ignored_nodes.intersection_update(nodes.values())
                registered = {key.fileobj.path for key in selector.get_map().values()}
                for path, node in nodes.items():
                    if path in registered or node in ignored_nodes:
                        continue
                    try:
                        device = evdev.InputDevice(path)
                    except OSError:
                        continue
                    try:
                        if ecodes.KEY_KP1 in device.capabilities().get(ecodes.EV_KEY, []):
                            selector.register(device, selectors.EVENT_READ)
                            logger.debug(f"Anki: Listening for numpad keys on '{device.name}'.")
                            continue
                        ignored_nodes.add(node)
                    except (OSError, ValueError, KeyError):  # unplugged meanwhile, retried on the next rescan
                        pass
                    device.close()
            except Exception:
                logger.exception("Anki: Error while looking for keyboards with a numpad.")

        rescan()
        if not selector.get_map():
            logger.warning("Anki: No readable keyboard with a numpad found in /dev/input "
                           "(is your user in the 'input' group?). Will keep looking.")

        while True:
            ready = selector.select(timeout=RESCAN_INTERVAL_SECONDS)
            if not ready:
                rescan()
                continue
            for key, _ in ready:
                device = key.fileobj
                try:
                    for event in device.read():
                        if event.type == ecodes.EV_KEY and event.value == 1 and event.code in digit_codes:
                            if not is_num_lock_off():  # the keys act as arrows, Home, End, etc. otherwise
                                self.on_digit(digit_codes[event.code])
                except BlockingIOError:
                    continue
                except OSError:  # device unplugged
                    selector.unregister(device)
                    try:
                        device.close()
                    except OSError:
                        pass
                except Exception:
                    logger.exception("Anki: Error while handling a numpad key.")
