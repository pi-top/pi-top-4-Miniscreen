import logging
import os
from threading import Lock, Thread
from time import monotonic

from pitop.common.command_runner import run_command
from pitop.common.sys_info import get_ap_mode_status

from pt_miniscreen.components.mixins import Actionable, HasGutterIcons
from pt_miniscreen.core.component import Component
from pt_miniscreen.core.components.text import BUTTON_O, Text
from pt_miniscreen.utils import get_image_file_path

logger = logging.getLogger(__name__)

FONT_SIZE = 10

# there while the hotspot the popup turned on is still to be turned off; on disk,
# as the hotspot survives restarts and reboots
HOTSPOT_STARTED_FILE = "/var/lib/pt-miniscreen/hotspot-started"
# a stop waits for a start still running
_hotspot_lock = Lock()
# a stop that failed is retried, but not on every check
RETRY_STOP_AFTER = 60
_stop_failed_at = {"value": None}
# `wifi-ap-sta start` writes this so NetworkManager brings the hotspot back each
# time it starts; only `stop` and `disable` remove it
HOTSPOT_RESTORED_FILE = (
    "/lib/systemd/system/NetworkManager.service.d/10-wifi-ap-sta.conf"
)
# its udev rule adds the hotspot's interface at every boot; written early in
# `start`, so it outlives a start that fails part way, and only `stop` and
# `disable` remove it
HOTSPOT_INTERFACE_RULE_FILE = "/etc/udev/rules.d/70-persistent-net.rules"


def get_hotspot():
    status = get_ap_mode_status()
    if status.get("state", "").lower() == "active" and status.get("ssid"):
        return status
    return None


def hotspot_started() -> bool:
    return os.path.exists(HOTSPOT_STARTED_FILE)


def forget_hotspot_started():
    try:
        os.remove(HOTSPOT_STARTED_FILE)
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.error(f"Couldn't forget the hotspot was started: {e}")


def start_hotspot():
    with _hotspot_lock:
        # the back-off is the old record's; this is the only place one is written
        _stop_failed_at["value"] = None
        try:
            os.makedirs(os.path.dirname(HOTSPOT_STARTED_FILE), exist_ok=True)
            open(HOTSPOT_STARTED_FILE, "w").close()
        except Exception as e:
            logger.error(f"Couldn't note the hotspot was started: {e}")
        try:
            run_command("/usr/bin/wifi-ap-sta start", timeout=30)
        except Exception as e:
            logger.error(f"Couldn't start the hotspot: {e}")


def stop_hotspot_if_started():
    with _hotspot_lock:
        if not hotspot_started():
            return
        failed_at = _stop_failed_at["value"]
        if failed_at is not None and monotonic() - failed_at < RETRY_STOP_AFTER:
            return
        try:
            run_command("/usr/bin/wifi-ap-sta stop", timeout=30)
            run_command("/usr/bin/wifi-ap-sta disable", timeout=30)
        except Exception as e:
            # kept, so a later check tries again
            logger.error(f"Couldn't stop the hotspot: {e}")
            _stop_failed_at["value"] = monotonic()
            return
        forget_hotspot_started()


def forget_hotspot_if_gone():
    """Forgets the popup's hotspot once it was turned off elsewhere."""
    # a start or stop is running: look next time rather than wait
    if not _hotspot_lock.acquire(blocking=False):
        return
    try:
        if (
            not hotspot_started()
            or os.path.exists(HOTSPOT_RESTORED_FILE)
            or os.path.exists(HOTSPOT_INTERFACE_RULE_FILE)
        ):
            return
        # still up after a `disable` alone, so still the popup's to stop; an empty
        # status is a failed check, not a hotspot that's off
        if get_ap_mode_status().get("state", "").lower() == "inactive":
            logger.info("Hotspot turned off elsewhere; no longer the sign-in's")
            forget_hotspot_started()
    finally:
        _hotspot_lock.release()


def get_popup_text(hotspot, signed_in, starting=False):
    if signed_in:
        return "Wi-Fi signed in"
    if hotspot:
        return "\n".join(
            [
                "2. On your device",
                f"join {hotspot['ssid']}",
                f"pw {hotspot.get('passphrase', '')}",
                "and sign in",
            ]
        )
    if starting:
        return "Starting hotspot"
    return f"Wi-Fi sign-in:\n1. Press {BUTTON_O} to\nturn on hotspot"


class WifiSignInPopup(Component, Actionable, HasGutterIcons):
    def __init__(self, **kwargs):
        super().__init__(
            **kwargs,
            initial_state={
                "hotspot": get_hotspot(),
                "signed_in": False,
                "starting": False,
            },
        )
        self.text = self.create_child(
            Text,
            text=get_popup_text(self.state["hotspot"], False),
            font_size=FONT_SIZE,
            align="center",
            vertical_align="center",
            spacing=2,
            wrap=False,
        )
        # the hotspot's name and password appear a few seconds after starting it
        self.create_interval(self.refresh_hotspot, 2)

    def refresh_hotspot(self):
        self.state.update({"hotspot": get_hotspot()})

    def on_state_change(self, previous_state):
        self.text.state.update(
            {
                "text": get_popup_text(
                    self.state["hotspot"],
                    self.state["signed_in"],
                    self.state["starting"],
                )
            }
        )

    def show_signed_in(self):
        self.state.update({"signed_in": True})

    def perform_action(self):
        if self.state["hotspot"] or self.state["signed_in"] or self.state["starting"]:
            return
        self.state.update({"starting": True})
        Thread(target=self._start_hotspot, daemon=True).start()

    def _start_hotspot(self):
        start_hotspot()
        self.state.update({"starting": False, "hotspot": get_hotspot()})

    def top_gutter_icon(self):
        return None

    def bottom_gutter_icon(self):
        if self.state["hotspot"] or self.state["signed_in"] or self.state["starting"]:
            return None
        return get_image_file_path("gutter/tick.png")

    def render(self, image):
        return self.text.render(image)
