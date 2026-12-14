from functools import partial
import logging
from math import ceil
from threading import Thread
from time import monotonic

from pitop.battery import Battery
from pitop.common.sys_info import get_pi_top_ip

from pt_miniscreen.core import Component
from pt_miniscreen.core.components.image import Image
from pt_miniscreen.core.components.text import BUTTON_O, Text
from pt_miniscreen.core.utils import apply_layers, layer, rectangle
from pt_miniscreen.utils import get_image_file_path
from pt_miniscreen.components.mixins import Enterable, HasGutterIcons
from pt_miniscreen.core.components.marquee_text import MarqueeText
from pt_miniscreen.network_status import is_behind_portal
from pt_miniscreen import update_status
from pt_miniscreen.pages.root.wifi_sign_in import WifiSignInPopup
from pt_miniscreen.pages.root.bluetooth_pairing import BluetoothPairingPage

logger = logging.getLogger(__name__)

BATTERY_SIZE = (48, 22)  # must match image size
MAX_CAPACITY_SIZE = (37, 14)  # must match size of inner rectangle of charging image
BATTERY_LEFT = 9
CAPACITY_LEFT_MARGIN = 4  # must match left margin for capacity in charging image
CAPACITY_LEFT = BATTERY_LEFT + CAPACITY_LEFT_MARGIN

CAPACITY_FONT_SIZE = 16
CAPACITY_TEXT_SIZE = (40, BATTERY_SIZE[1])
CAPACITY_TEXT_LEFT_MARGIN = 5
CAPACITY_TEXT_LEFT = BATTERY_LEFT + BATTERY_SIZE[0] + CAPACITY_TEXT_LEFT_MARGIN

IP_FONT_SIZE = 10
IP_TEXT_LEFT = BATTERY_LEFT

ROW_SPACING = 10

UPDATING_HEADER = "pi-top updating:"
IP_REFRESH_SECONDS = 3
# header and progress rows sit closer together to fit under the battery
UPDATING_HEADER_SPACING = 3
UPDATING_ROW_SPACING = 2

# battery lives to the end of the process so we must create it globally to avoid
# memory leaks
battery = Battery()


def cable_connected():
    return battery.is_charging or battery.is_full


def get_capacity_text():
    return "Unknown" if battery.capacity is None else f"{battery.capacity}%"


def get_capacity_size():
    if cable_connected():
        return (0, 0)

    capacity_width = ceil(MAX_CAPACITY_SIZE[0] * battery.capacity / 100)
    return (capacity_width, MAX_CAPACITY_SIZE[1])


def get_battery_image_path():
    return get_image_file_path(
        "sys_info/battery_shell_charging.png"
        if cable_connected()
        else "sys_info/battery_shell_empty.png"
    )


SIGN_IN_HINT = f"Press {BUTTON_O} to\nset up Wi-Fi"
SIGN_IN_HINT_MARGIN_TOP = 4


def get_ip():
    ip_address = get_pi_top_ip()
    if len(ip_address) > 0:
        return ip_address
    return "No IP address"


def offset_pos_for_vertical_center(page_height, height: int) -> int:
    return int((page_height - height) / 2)


def package_is_installed(package_name: str) -> bool:
    try:
        import apt

        cache = apt.Cache()
        package = cache.get(package_name)
        return package.is_installed
    except Exception:
        return False


class OverviewPageBase(Component, Enterable, HasGutterIcons):
    def __init__(self, **kwargs):
        super().__init__(
            **kwargs,
            initial_state={
                "capacity_size": get_capacity_size(),
                "behind_portal": is_behind_portal(),
                "updating": update_status.tracker.status.busy,
            },
        )

        self.battery_image = self.create_child(
            Image,
            image_path=get_battery_image_path(),
        )

        self.capacity_text = self.create_child(
            Text,
            text=get_capacity_text(),
            font_size=CAPACITY_FONT_SIZE,
            vertical_align="center",
        )

        self.ip_text = self.create_child(
            MarqueeText,
            text=get_ip(),
            font_size=IP_FONT_SIZE,
            align="center",
            vertical_align="bottom",
        )
        self._ip_read_at = monotonic()
        # in the IP's place while updating
        self.progress_text = self.create_child(
            MarqueeText,
            text=update_status.tracker.status.short_text,
            font_size=IP_FONT_SIZE,
            align="center",
            vertical_align="bottom",
        )

        # replaces the IP address while the Wi-Fi needs a sign-in
        self.sign_in_hint = self.create_child(
            Text,
            text=SIGN_IN_HINT,
            font_size=IP_FONT_SIZE,
            align="center",
            spacing=1,
            wrap=False,
        )
        self.updating_header = self.create_child(
            Text,
            text=UPDATING_HEADER,
            font_size=IP_FONT_SIZE,
            wrap=False,
        )
        self.create_interval(self.update_behind_portal, 3)
        self.create_interval(self.update_updating, 1)

        # setup battery callbacks
        self._on_capacity_change = lambda _: self.update_battery_properties()
        battery.on_capacity_change = self._on_capacity_change
        battery.when_charging = self.update_battery_properties
        battery.when_full = self.update_battery_properties
        battery.when_discharging = self.update_battery_properties

    @property
    def enterable_component(self):
        # O opens the Wi-Fi sign-in steps again after they were closed
        return WifiSignInPopup if is_behind_portal() else None

    def top_gutter_icon(self):
        return None

    def bottom_gutter_icon(self):
        return get_image_file_path("gutter/tick.png") if is_behind_portal() else None

    def cleanup(self):
        # battery is shared, so only clear callbacks a newer page hasn't replaced
        if battery.on_capacity_change is self._on_capacity_change:
            battery.on_capacity_change = None
        for event in ("when_charging", "when_full", "when_discharging"):
            if getattr(battery, event) == self.update_battery_properties:
                setattr(battery, event, None)

    def update_behind_portal(self):
        self.state.update({"behind_portal": is_behind_portal()})

    def _set_active(self, active):
        # intervals sleep while a popup covers this page: catch up once it shows
        # again, not after a full interval; in a thread, as an interval would
        if active and not self.active_event.is_set():
            Thread(target=self.update_behind_portal, daemon=True).start()
        super()._set_active(active)

    def update_updating(self):
        # change the hidden line, then swap lines and header in one update
        status = update_status.tracker.status
        if status.busy:
            self.progress_text.state.update({"text": status.short_text})
        elif (
            self.state["updating"]
            or monotonic() - self._ip_read_at >= IP_REFRESH_SECONDS
        ):
            self.ip_text.state.update({"text": get_ip()})
            self._ip_read_at = monotonic()
        self.state.update({"updating": status.busy})

    def update_battery_properties(self):
        self.capacity_text.state.update({"text": get_capacity_text()})
        self.battery_image.state.update({"image_path": get_battery_image_path()})
        self.state.update({"capacity_size": get_capacity_size()})

    def render(self, image):
        BATTERY_OFFSET = -15  # offset from the vertical center of the page
        # the text rows below sit as they did with the battery 5px lower
        BATTERY_BOTTOM = (
            offset_pos_for_vertical_center(image.height, BATTERY_SIZE[1])
            + BATTERY_OFFSET
            + 5
            + BATTERY_SIZE[1]
        )
        BATTERY_TOP = (
            offset_pos_for_vertical_center(image.height, BATTERY_SIZE[1])
            + BATTERY_OFFSET
        )
        CAPACITY_TOP = (
            offset_pos_for_vertical_center(image.height, MAX_CAPACITY_SIZE[1])
            + BATTERY_OFFSET
        )
        IP_TEXT_TOP = BATTERY_BOTTOM + ROW_SPACING
        HEADER_TOP = BATTERY_BOTTOM + UPDATING_HEADER_SPACING
        if self.state["updating"]:
            IP_TEXT_TOP = HEADER_TOP + IP_FONT_SIZE + UPDATING_ROW_SPACING
        HINT_TOP = BATTERY_BOTTOM + SIGN_IN_HINT_MARGIN_TOP

        BATTERY_POS = (BATTERY_LEFT, BATTERY_TOP)
        CAPACITY_POS = (CAPACITY_LEFT, CAPACITY_TOP)
        CAPACITY_TEXT_POS = (CAPACITY_TEXT_LEFT, BATTERY_TOP)
        IP_TEXT_POS = (IP_TEXT_LEFT, IP_TEXT_TOP)

        # an update matters more than the sign-in hint
        updating = self.state["updating"]
        header = (
            [
                layer(
                    self.updating_header.render,
                    size=(image.width, IP_FONT_SIZE),
                    pos=(IP_TEXT_LEFT, HEADER_TOP),
                )
            ]
            if updating
            else []
        )

        return apply_layers(
            image,
            header
            + [
                layer(self.battery_image.render, size=BATTERY_SIZE, pos=BATTERY_POS),
                layer(rectangle, size=self.state["capacity_size"], pos=CAPACITY_POS),
                layer(
                    self.capacity_text.render,
                    size=CAPACITY_TEXT_SIZE,
                    pos=CAPACITY_TEXT_POS,
                ),
                (
                    layer(
                        self.sign_in_hint.render,
                        size=(image.width, image.height - HINT_TOP),
                        pos=(0, HINT_TOP),
                    )
                    if self.state["behind_portal"] and not updating
                    else layer(
                        (
                            self.progress_text.render
                            if updating
                            else self.ip_text.render
                        ),
                        size=(image.width, IP_FONT_SIZE),
                        pos=IP_TEXT_POS,
                    )
                ),
            ],
        )


class OverviewPageWithBluetooth(OverviewPageBase):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    @property
    def enterable_component(self):
        if is_behind_portal():
            return WifiSignInPopup
        return partial(BluetoothPairingPage)

    def bottom_gutter_icon(self):
        if is_behind_portal():
            return get_image_file_path("gutter/tick.png")
        return get_image_file_path("gutter/bluetooth.png")


def getOverviewPage():
    return (
        OverviewPageWithBluetooth
        if package_is_installed("further-link")
        else OverviewPageBase
    )
