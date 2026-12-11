import io
from itertools import repeat
from os import path, environ
from pathlib import Path
from sys import modules
from unittest.mock import MagicMock, Mock

import pytest
from PIL import Image, ImageFont

from pt_miniscreen.utils import get_image_file_path

pytest_plugins = ("pytest_snapshot", "tests.plugins.snapshot_reporter")


@pytest.fixture(autouse=True)
def set_environment():
    environ["TESTING"] = "1"


@pytest.fixture(autouse=True)
def patch_packages(mocker):
    modules_to_patch = [
        "pitop",
        "pitop.common.command_runner",
        "pitop.common.common_ids",
        "pitop.common.common_names",
        "pitop.common.current_session_info",
        "pitop.common.configuration_file",
        "pitop.common.firmware_device",
        "pitop.common.formatting",
        "pitop.common.pt_os",
        "pitop.common.ptdm",
        "pitop.common.switch_user",
        "further_link",
        "further_link.util",
        "further_link.util.bluetooth",
        "further_link.util.bluetooth.utils",
        "pt_fw_updater",
        "pt_fw_updater.utils",
    ]
    for module in modules_to_patch:
        modules[module] = MagicMock()

    # packages that need to be patched in tests
    from tests.mocks import battery, pitop, sys_info

    modules["pitop.common.sys_info"] = sys_info
    modules["pitop.battery"] = battery
    modules["pitop.system.pitop"] = pitop

    mocker.patch(
        "pt_miniscreen.pages.root.overview.package_is_installed", lambda _: True
    )


def use_test_font(mocker, module):
    font_dir = f"{path.dirname(path.realpath(__file__))}/tests/fonts"
    vera_dir = f"{font_dir}/ttf-bitstream-vera"
    roboto_dir = f"{font_dir}/roboto"

    def get_mono_font(size, bold=False, italics=False):
        if bold and not italics:
            return ImageFont.truetype(f"{vera_dir}/VeraMoBd.ttf", size=size)

        if not bold and italics:
            return ImageFont.truetype(f"{vera_dir}/VeraMoIt.ttf", size=size)

        if bold and italics:
            return ImageFont.truetype(f"{vera_dir}/VeraMoBI.ttf", size=size)

        return ImageFont.truetype(f"{vera_dir}/VeraMono.ttf", size=size)

    def get_font(size, bold=False, italics=False):
        if size >= 12:
            if bold and not italics:
                return ImageFont.truetype(f"{roboto_dir}/Roboto-Bold.ttf", size=size)

            if not bold and italics:
                return ImageFont.truetype(f"{roboto_dir}/Roboto-Italic.ttf", size=size)

            if bold and italics:
                return ImageFont.truetype(
                    f"{roboto_dir}/Roboto-BoldItalic.ttf", size=size
                )

            return ImageFont.truetype(
                font=f"{roboto_dir}/Roboto-Regular.ttf", size=size
            )

        return get_mono_font(size, bold, italics)

    mocker.patch(f"{module}.get_font", get_font)


def use_test_images(mocker):
    def get_path(relative_path):
        real_image = get_image_file_path(relative_path)
        test_image = real_image.replace("pt_miniscreen", "tests")
        return test_image if path.exists(test_image) else real_image

    mocker.patch("pt_miniscreen.utils.get_image_file_path", get_path)


def freeze_marquee_text(mocker):
    def carousel(end, start=0, step=1):
        return repeat(start)

    mocker.patch("pt_miniscreen.core.components.marquee_text.carousel", carousel)


def turn_off_bootsplash():
    bootsplash_breadcrumb = Path("/tmp/.com.pi-top.pt_miniscreen.boot-played")
    if not bootsplash_breadcrumb.is_file():
        bootsplash_breadcrumb.touch()


def mock_timeouts(timeout):
    from pt_miniscreen.app import App

    App.DIMMING_TIMEOUT = timeout
    App.SCREENSAVER_TIMEOUT = timeout


def global_setup(mocker):
    use_test_images(mocker)
    use_test_font(mocker, "pt_miniscreen.utils")
    use_test_font(mocker, "pt_miniscreen.core.components.text")


@pytest.fixture(autouse=True)
def setup(mocker):
    global_setup(mocker)


class FakeUpdateTracker:
    """Like the real tracker, a status set by a test shows once it's polled."""

    def __init__(self):
        from pt_miniscreen.update_status import UpdateStatus

        self._next = self._polled = UpdateStatus()
        self.polls = []

    @property
    def status(self):
        return self._polled

    @status.setter
    def status(self, value):
        # shown by the next poll
        self._next = value

    def poll(self, now=None, quick=False):
        self.polls.append(quick)
        self._polled = self._next
        return self._polled


@pytest.fixture(autouse=True)
def update_tracker(mocker, tmp_path):
    tracker = FakeUpdateTracker()
    mocker.patch("pt_miniscreen.update_status.tracker", tracker)
    mocker.patch(
        "pt_miniscreen.update_status.COMPLETIONS_FILE", str(tmp_path / "completions")
    )
    return tracker


@pytest.fixture(autouse=True)
def https_check(patch_packages, mocker, tmp_path):
    """No test reaches the network: the check fails, as behind a real portal."""
    from pt_miniscreen import network_status

    connection = mocker.patch.object(network_status, "HTTPSConnection")
    connection.return_value.request.side_effect = OSError("no network in tests")
    mocker.patch(
        "pt_miniscreen.pages.root.wifi_sign_in.HOTSPOT_STARTED_FILE",
        str(tmp_path / "hotspot-started"),
    )
    mocker.patch(
        "pt_miniscreen.pages.root.wifi_sign_in.HOTSPOT_RESTORED_FILE",
        str(tmp_path / "10-wifi-ap-sta.conf"),
    )
    mocker.patch(
        "pt_miniscreen.pages.root.wifi_sign_in.HOTSPOT_INTERFACE_RULE_FILE",
        str(tmp_path / "70-persistent-net.rules"),
    )
    yield connection

    network_status._last.update({"portal": False, "online": False})
    network_status._confirmed.update({"until": None, "online": False})
    network_status._check.update({"thread": None, "result": {}})
    from pt_miniscreen.pages.root import wifi_sign_in

    wifi_sign_in._stop_failed_at["value"] = None


@pytest.fixture
def portal(mocker):
    # https: whether the HTTPS check gets through while NetworkManager says portal
    state = {"portal": False, "hotspot": {}, "https": False}
    mocker.patch(
        "pt_miniscreen.network_status.get_connectivity",
        side_effect=lambda check_now=False: "portal" if state["portal"] else "full",
    )
    mocker.patch(
        "pt_miniscreen.network_status.reaches_pi_top",
        side_effect=lambda: state["https"],
    )
    mocker.patch(
        "pt_miniscreen.pages.root.wifi_sign_in.get_ap_mode_status",
        side_effect=lambda: state["hotspot"],
    )
    run = mocker.patch("pt_miniscreen.pages.root.wifi_sign_in.run_command")
    yield state, run


def setup_app(mocker, screensaver_timeout=3600):
    global_setup(mocker)
    turn_off_bootsplash()
    mock_timeouts(timeout=screensaver_timeout)
    freeze_marquee_text(mocker)


def start_app(mocker, screensaver_timeout=3600, ip=None):
    setup_app(mocker, screensaver_timeout=screensaver_timeout)
    if ip:
        mocker.patch("pt_miniscreen.pages.root.overview.get_pi_top_ip", return_value=ip)

    from pt_miniscreen.app import App

    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    app = App()
    app.start()
    return app


@pytest.fixture
def app(mocker):
    app = start_app(mocker)

    yield app

    app.stop()


@pytest.fixture
def miniscreen(app):
    yield app.miniscreen


# Core test fixtures
@pytest.fixture
def parent():
    from pt_miniscreen.core import Component

    class Parent(Component):
        def __init__(self):
            self.on_rerender_spy = Mock()
            super().__init__(self.dummy)

        def _reconcile(self):
            self.on_rerender_spy()

        # dummy method to use as on_rerender or interval method
        def dummy(self):
            pass

        def render(self, image):
            for child in self._children:
                image = child.render(image)

            return image

    parent = Parent()
    parent._set_active(True)
    return parent


@pytest.fixture
def create_component(parent):
    def create(Component, **kwargs):
        component = Component(on_rerender=parent.dummy, **kwargs)
        component._set_active(True)
        return component

    return create


@pytest.fixture
def render():
    def render(component, image=None):
        if image is None:
            image = Image.new("1", (128, 64))
        image = component.render(image)
        img_byte_arr = io.BytesIO()
        image.save(img_byte_arr, format="PNG")
        return img_byte_arr.getvalue()

    return render


@pytest.fixture
def get_test_image_path():
    def get_test_image_path(image_name):
        return path.abspath(
            path.join(Path(__file__).parent, "tests/images", image_name)
        )

    return get_test_image_path
