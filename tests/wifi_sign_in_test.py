import os
from time import sleep

import pytest

from conftest import setup_app

HOTSPOT = {"state": "Active", "ssid": "pi-top-7FF2", "passphrase": "4u4szauo"}


def start_sign_in_app(mocker):
    setup_app(mocker)

    from pt_miniscreen.app import App

    mocker.patch.object(App, "WIFI_SIGN_IN_POLL", 0.5)
    mocker.patch.object(App, "WIFI_SIGNED_IN_SECONDS", 1)
    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    app = App()
    app.start()
    return app


@pytest.fixture
def sign_in_app(mocker, portal):
    app = start_sign_in_app(mocker)
    yield app
    app.stop()


@pytest.fixture
def miniscreen(sign_in_app):
    yield sign_in_app.miniscreen


def test_wifi_sign_in_popup(miniscreen, portal, snapshot):
    state, run = portal

    state["portal"] = True
    sleep(2)
    snapshot.assert_match(miniscreen.device.display_image, "step-1.png")

    miniscreen.select_button.release()
    state["hotspot"] = HOTSPOT
    sleep(3)
    snapshot.assert_match(miniscreen.device.display_image, "step-2.png")
    run.assert_any_call("/usr/bin/wifi-ap-sta start", timeout=30)

    state["portal"] = False
    sleep(1)
    snapshot.assert_match(miniscreen.device.display_image, "signed-in.png")
    run.assert_any_call("/usr/bin/wifi-ap-sta stop", timeout=30)

    sleep(4)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")


def test_no_step_1_while_the_hotspot_stops_after_signing_in(sign_in_app, portal):
    from pt_miniscreen.pages.root.wifi_sign_in import WifiSignInPopup

    state, run = portal
    seen = []

    # as on a device: the hotspot is gone at once, the stop takes seconds
    def run_command(command, timeout):
        if command == "/usr/bin/wifi-ap-sta stop":
            state["hotspot"] = {}
            for _ in range(12):
                popup = sign_in_app.root.active_component
                if isinstance(popup, WifiSignInPopup):
                    seen.append(popup.text.state["text"])
                sleep(0.25)

    state["portal"] = True
    sleep(2)
    sign_in_app.miniscreen.select_button.release()
    state["hotspot"] = HOTSPOT
    sleep(3)

    run.side_effect = run_command
    state["portal"] = False
    sleep(5)

    run.assert_any_call("/usr/bin/wifi-ap-sta stop", timeout=30)
    assert "Wi-Fi signed in" in seen
    assert not [text for text in seen if text.startswith("Wi-Fi sign-in:")]


def test_home_screen_shows_the_ip_as_soon_as_the_steps_close(
    miniscreen, portal, snapshot
):
    state, _ = portal

    state["portal"] = True
    sleep(2)
    # the home screen shows the hint, then O opens the steps over it
    miniscreen.cancel_button.release()
    sleep(4)
    snapshot.assert_match(miniscreen.device.display_image, "hint.png")
    miniscreen.select_button.release()
    sleep(1)

    state["portal"] = False
    # "Wi-Fi signed in" for 1 s, then closed for under a second
    sleep(2)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")


def test_wifi_sign_in_popup_closes_and_reopens_with_o(miniscreen, portal, snapshot):
    state, _ = portal

    state["portal"] = True
    sleep(2)
    miniscreen.cancel_button.release()
    sleep(4)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")

    miniscreen.select_button.release()
    sleep(2)
    snapshot.assert_match(miniscreen.device.display_image, "reopened.png")


def test_wifi_page_offers_the_sign_in(miniscreen, portal, snapshot):
    state, _ = portal

    state["portal"] = True
    sleep(2)
    miniscreen.cancel_button.release()
    sleep(2)

    # Network menu, then its first page: Wi-Fi
    miniscreen.down_button.release()
    sleep(1)
    miniscreen.down_button.release()
    sleep(1)
    miniscreen.select_button.release()
    sleep(2)
    snapshot.assert_match(miniscreen.device.display_image, "wifi-page.png")

    miniscreen.select_button.release()
    sleep(2)
    snapshot.assert_match(miniscreen.device.display_image, "opened-from-wifi-page.png")


@pytest.fixture
def app_with_short_timeouts(mocker, portal):
    setup_app(mocker, screensaver_timeout=1)

    from pt_miniscreen.app import App

    mocker.patch.object(App, "WIFI_SIGN_IN_POLL", 0.5)
    app = App()
    app.start()
    yield app
    app.stop()


def test_popup_keeps_the_screen_awake(app_with_short_timeouts, portal, mocker):
    app = app_with_short_timeouts
    state, _ = portal

    state["portal"] = True
    sleep(4)
    assert app.root.showing_wifi_sign_in
    assert not app.dimmed
    assert not app.root.is_screensaver_running

    # only for a while
    mocker.patch.object(app, "WIFI_SIGN_IN_KEEP_AWAKE", 0)
    sleep(3)
    assert app.dimmed or app.root.is_screensaver_running


@pytest.fixture
def pairing(mocker):
    mocker.patch(
        "pt_miniscreen.pages.root.bluetooth_pairing.get_bluetooth_server_name",
        return_value="pi-top-1234",
    )
    mocker.patch("pt_miniscreen.pages.root.bluetooth_pairing.system")


def test_no_sign_in_when_https_gets_through_the_portal(
    sign_in_app, miniscreen, portal, pairing, mocker, snapshot
):
    state, _ = portal
    mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )

    # a school web filter answers NetworkManager's check
    state["https"] = True
    state["portal"] = True
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "overview.png")

    miniscreen.select_button.release()
    sleep(1)
    assert type(sign_in_app.root.active_component).__name__ == "BluetoothPairingPage"


def test_update_progress_shows_behind_a_portal(miniscreen, portal, snapshot, mocker):
    from pt_miniscreen import update_status
    from pt_miniscreen.update_status import UPDATING, UpdateStatus

    state, _ = portal
    mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )
    state["portal"] = True
    sleep(2)
    miniscreen.cancel_button.release()
    sleep(2)
    snapshot.assert_match(miniscreen.device.display_image, "sign-in-hint.png")

    update_status.tracker.status = UpdateStatus(UPDATING)
    sleep(3)
    snapshot.assert_match(miniscreen.device.display_image, "updating.png")


def stop_calls(run):
    return [
        c
        for c in run.call_args_list
        if c.args[0] in ("/usr/bin/wifi-ap-sta stop", "/usr/bin/wifi-ap-sta disable")
    ]


@pytest.mark.parametrize("cleared_by", ["networkmanager", "https"])
def test_a_hotspot_the_popup_started_is_turned_off_after_a_restart(
    mocker, portal, cleared_by
):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = portal
    state["portal"] = True
    app = start_sign_in_app(mocker)
    sleep(2)
    assert app.root.showing_wifi_sign_in
    app.miniscreen.select_button.release()
    sleep(1)
    run.assert_any_call("/usr/bin/wifi-ap-sta start", timeout=30)
    state["hotspot"] = HOTSPOT
    app.stop()

    # the hotspot survives a reboot; the miniscreen starts with the portal gone
    if cleared_by == "networkmanager":
        state["portal"] = False
    else:
        state["https"] = True
    from pt_miniscreen import network_status

    network_status._last.update({"portal": False, "online": False})
    network_status._confirmed.update({"until": None, "online": False})
    assert os.path.exists(wifi_sign_in.HOTSPOT_STARTED_FILE)
    app = start_sign_in_app(mocker)
    try:
        sleep(2)
        assert not app.root.showing_wifi_sign_in
        assert [c.args[0] for c in stop_calls(run)] == [
            "/usr/bin/wifi-ap-sta stop",
            "/usr/bin/wifi-ap-sta disable",
        ]
        assert not wifi_sign_in.hotspot_started()
    finally:
        app.stop()


def test_a_hotspot_started_by_an_earlier_run_is_turned_off(mocker, portal):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = portal
    state["hotspot"] = HOTSPOT
    open(wifi_sign_in.HOTSPOT_STARTED_FILE, "w").close()

    app = start_sign_in_app(mocker)
    try:
        sleep(2)
        assert [c.args[0] for c in stop_calls(run)] == [
            "/usr/bin/wifi-ap-sta stop",
            "/usr/bin/wifi-ap-sta disable",
        ]
        assert not os.path.exists(wifi_sign_in.HOTSPOT_STARTED_FILE)
    finally:
        app.stop()


def test_a_hotspot_the_user_turned_on_is_left_on(miniscreen, portal):
    state, run = portal

    state["hotspot"] = HOTSPOT
    state["portal"] = True
    sleep(2)
    # it's already on, so O does nothing
    miniscreen.select_button.release()
    sleep(1)
    state["portal"] = False
    sleep(2)

    run.assert_not_called()


def test_the_settings_toggle_takes_over_a_hotspot_the_popup_started(
    miniscreen, portal, mocker
):
    from pt_miniscreen import actions
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = portal
    mocker.patch.object(actions, "run_command")
    mocker.patch.object(
        actions, "get_ap_mode_status", side_effect=lambda: state["hotspot"]
    )

    state["portal"] = True
    sleep(2)
    miniscreen.select_button.release()
    sleep(1)
    assert wifi_sign_in.hotspot_started()

    # turned off and on again from settings
    actions.change_wifi_mode()
    actions.change_wifi_mode()
    assert not wifi_sign_in.hotspot_started()

    state["hotspot"] = HOTSPOT
    state["portal"] = False
    sleep(2)
    assert stop_calls(run) == []


def test_a_hotspot_turned_on_again_elsewhere_is_left_on(mocker, portal):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = portal
    # the popup's hotspot, since turned off by the desktop warning's DISABLE
    open(wifi_sign_in.HOTSPOT_STARTED_FILE, "w").close()
    state["hotspot"] = {"state": "inactive"}
    state["portal"] = True

    app = start_sign_in_app(mocker)
    try:
        sleep(2)
        assert not os.path.exists(wifi_sign_in.HOTSPOT_STARTED_FILE)

        # turned on again by the user, then the device gets online
        state["hotspot"] = HOTSPOT
        state["portal"] = False
        sleep(2)
        assert stop_calls(run) == []
    finally:
        app.stop()


def test_a_hotspot_restored_after_a_slow_boot_is_turned_off(mocker, portal):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = portal
    open(wifi_sign_in.HOTSPOT_STARTED_FILE, "w").close()
    open(wifi_sign_in.HOTSPOT_RESTORED_FILE, "w").close()
    # NetworkManager still bringing it back: `wifi-ap-sta status` says inactive
    state["hotspot"] = {"state": "inactive"}
    state["portal"] = True

    app = start_sign_in_app(mocker)
    try:
        sleep(3)
        assert os.path.exists(wifi_sign_in.HOTSPOT_STARTED_FILE)

        state["hotspot"] = HOTSPOT
        state["portal"] = False
        sleep(2)
        assert [c.args[0] for c in stop_calls(run)] == [
            "/usr/bin/wifi-ap-sta stop",
            "/usr/bin/wifi-ap-sta disable",
        ]
    finally:
        app.stop()


def test_a_hotspot_start_that_failed_is_stopped_once_online(mocker, portal):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = portal

    def run_command(command, timeout):
        if command.endswith(" start"):
            # `nmcli con up` failed after the interface rule and AP profile
            open(wifi_sign_in.HOTSPOT_INTERFACE_RULE_FILE, "w").close()
            raise Exception("exit 4")

    run.side_effect = run_command
    state["portal"] = True
    app = start_sign_in_app(mocker)
    try:
        sleep(2)
        assert app.root.showing_wifi_sign_in
        app.miniscreen.select_button.release()
        sleep(0.3)
        state["hotspot"] = {"state": "inactive"}
        sleep(1.5)
        assert wifi_sign_in.hotspot_started()

        state["portal"] = False
        sleep(2)
        assert [c.args[0] for c in stop_calls(run)] == [
            "/usr/bin/wifi-ap-sta stop",
            "/usr/bin/wifi-ap-sta disable",
        ]
        assert not wifi_sign_in.hotspot_started()
    finally:
        app.stop()


def start_app_dimming_after(mocker, seconds):
    setup_app(mocker, screensaver_timeout=seconds)

    from pt_miniscreen.app import App

    mocker.patch.object(App, "WIFI_SIGN_IN_POLL", 0.5)
    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    app = App()
    app.start()
    return app


def watch_for_dimming(app, seconds):
    dimmed = False
    for _ in range(int(seconds * 10)):
        sleep(0.1)
        dimmed = dimmed or app.dimmed
    return dimmed


def test_a_slow_failing_https_check_leaves_the_steps_lit(mocker, portal):
    from pt_miniscreen import network_status

    # 1:10 scale: 5 s poll, 20 s dimming, 30 s retry, 8 s deadline, and a check
    # taking ~20 s (2 A + 2 AAAA addresses dropped at 5 s each)
    mocker.patch.object(network_status, "RETRY_FAILED_AFTER", 3)
    mocker.patch.object(network_status, "CONFIRM_DEADLINE", 0.8)
    state, _ = portal
    checks = []

    def slow_fail():
        checks.append(1)
        sleep(1.6)
        return False

    mocker.patch("pt_miniscreen.network_status.reaches_pi_top", side_effect=slow_fail)
    app = start_app_dimming_after(mocker, 1.5)
    try:
        state["portal"] = True
        sleep(3)
        assert app.root.showing_wifi_sign_in
        assert not watch_for_dimming(app, 6)
        assert len(checks) >= 2
    finally:
        app.stop()


def test_a_slow_hotspot_start_leaves_the_steps_lit(mocker, portal):
    state, run = portal

    def run_command(command, timeout):
        if command.endswith(" start"):
            # stands for a start longer than the 20 s dimming timeout
            sleep(4)
            state["hotspot"] = HOTSPOT

    run.side_effect = run_command
    app = start_app_dimming_after(mocker, 1.5)
    try:
        state["portal"] = True
        sleep(2)
        assert app.root.showing_wifi_sign_in
        app.miniscreen.select_button.release()
        assert not watch_for_dimming(app, 3.5)
    finally:
        app.stop()
