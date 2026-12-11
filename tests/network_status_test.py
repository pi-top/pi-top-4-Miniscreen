import os

import pytest


@pytest.fixture
def run_command(mocker):
    return mocker.patch("pt_miniscreen.network_status.run_command")


def test_reads_the_last_result(run_command):
    from pt_miniscreen.network_status import get_connectivity, needs_sign_in

    run_command.return_value = "portal\n"

    assert get_connectivity() == "portal"
    assert needs_sign_in() is True
    run_command.assert_called_with(
        "nmcli -t -f CONNECTIVITY general", timeout=15, log_errors=False
    )


def test_check_now_asks_for_a_new_check(run_command):
    from pt_miniscreen.network_status import needs_sign_in

    run_command.return_value = "full\n"

    assert needs_sign_in(check_now=True) is False
    run_command.assert_called_with(
        "nmcli networking connectivity check", timeout=15, log_errors=False
    )


def test_remembers_the_last_result_for_pages(run_command):
    from pt_miniscreen.network_status import is_behind_portal, needs_sign_in

    run_command.return_value = "portal\n"
    needs_sign_in()
    assert is_behind_portal() is True

    run_command.return_value = "full\n"
    needs_sign_in()
    assert is_behind_portal() is False


def test_unknown_when_nmcli_fails(run_command):
    from pt_miniscreen.network_status import get_connectivity, needs_sign_in

    run_command.side_effect = Exception("no nmcli")

    assert get_connectivity() == "unknown"
    assert needs_sign_in() is False


HOTSPOT = {"state": "Active", "ssid": "pi-top-7FF2", "passphrase": "4u4szauo"}


def test_popup_text():
    from pt_miniscreen.core.components.text import BUTTON_O
    from pt_miniscreen.pages.root.wifi_sign_in import get_popup_text

    assert get_popup_text(None, False).splitlines() == [
        "Wi-Fi sign-in:",
        f"1. Press {BUTTON_O} to",
        "turn on hotspot",
    ]
    assert get_popup_text(None, False, starting=True) == "Starting hotspot"
    assert get_popup_text(HOTSPOT, False).splitlines() == [
        "2. On your device",
        "join pi-top-7FF2",
        "pw 4u4szauo",
        "and sign in",
    ]
    assert get_popup_text(HOTSPOT, True) == "Wi-Fi signed in"


def test_hotspot_is_stopped_only_if_the_popup_started_it(mocker):
    from pt_miniscreen.pages.root import wifi_sign_in

    run = mocker.patch.object(wifi_sign_in, "run_command")

    wifi_sign_in.stop_hotspot_if_started()
    run.assert_not_called()

    wifi_sign_in.start_hotspot()
    wifi_sign_in.stop_hotspot_if_started()
    wifi_sign_in.stop_hotspot_if_started()
    assert [c.args[0] for c in run.call_args_list] == [
        "/usr/bin/wifi-ap-sta start",
        "/usr/bin/wifi-ap-sta stop",
        "/usr/bin/wifi-ap-sta disable",
    ]


@pytest.mark.parametrize("failing", ["stop", "disable"])
def test_a_failed_stop_is_tried_again(mocker, failing):
    from pt_miniscreen.pages.root import wifi_sign_in

    def run_command(command, timeout):
        if command == f"/usr/bin/wifi-ap-sta {failing}" and run.fail:
            raise Exception("exit 1")

    run = mocker.patch.object(wifi_sign_in, "run_command", side_effect=run_command)
    run.fail = True
    wifi_sign_in.start_hotspot()

    wifi_sign_in.stop_hotspot_if_started()
    assert wifi_sign_in.hotspot_started()

    run.fail = False
    run.reset_mock()
    wifi_sign_in.stop_hotspot_if_started()
    assert [c.args[0] for c in run.call_args_list] == [
        "/usr/bin/wifi-ap-sta stop",
        "/usr/bin/wifi-ap-sta disable",
    ]
    assert not wifi_sign_in.hotspot_started()


def test_a_stop_waits_for_a_start_still_running(mocker):
    from threading import Event, Thread

    from pt_miniscreen.pages.root import wifi_sign_in

    starting, finish_start = Event(), Event()
    calls = []

    def run_command(command, timeout):
        calls.append(command)
        if command.endswith(" start"):
            starting.set()
            finish_start.wait(5)

    mocker.patch.object(wifi_sign_in, "run_command", side_effect=run_command)
    start = Thread(target=wifi_sign_in.start_hotspot)
    start.start()
    assert starting.wait(5)
    stop = Thread(target=wifi_sign_in.stop_hotspot_if_started)
    stop.start()
    stop.join(0.5)
    assert calls == ["/usr/bin/wifi-ap-sta start"]

    finish_start.set()
    start.join(5)
    stop.join(5)
    assert calls == [
        "/usr/bin/wifi-ap-sta start",
        "/usr/bin/wifi-ap-sta stop",
        "/usr/bin/wifi-ap-sta disable",
    ]
    assert not wifi_sign_in.hotspot_started()


@pytest.fixture
def hotspot_clock(mocker):
    from pt_miniscreen.pages.root import wifi_sign_in

    clock = {"now": 10000.0, "state": "Inactive"}
    mocker.patch.object(wifi_sign_in, "monotonic", side_effect=lambda: clock["now"])
    mocker.patch.object(wifi_sign_in, "time", side_effect=lambda: clock["now"])
    mocker.patch.object(
        wifi_sign_in,
        "get_ap_mode_status",
        side_effect=lambda: {"state": clock["state"]},
    )
    mocker.patch.object(wifi_sign_in, "run_command")

    def record(age):
        wifi_sign_in.start_hotspot()
        os.utime(wifi_sign_in.HOTSPOT_STARTED_FILE, (0, clock["now"] - age))

    return clock, record


def test_a_hotspot_turned_off_elsewhere_is_forgotten(hotspot_clock):
    from pt_miniscreen.pages.root import wifi_sign_in

    clock, record = hotspot_clock
    # e.g. the desktop warning's DISABLE, after a reboot
    record(age=3600)

    wifi_sign_in.forget_hotspot_if_gone()
    clock["now"] += 59
    wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()

    clock["now"] += 1
    wifi_sign_in.forget_hotspot_if_gone()
    assert not wifi_sign_in.hotspot_started()


def test_a_hotspot_still_starting_is_kept(hotspot_clock):
    from pt_miniscreen.pages.root import wifi_sign_in

    clock, record = hotspot_clock
    # seen off for a minute already, then O starts it again
    record(age=3600)
    wifi_sign_in.forget_hotspot_if_gone()
    clock["now"] += 50
    record(age=0)
    clock["now"] += 30
    wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()

    clock["state"] = "Active"
    clock["now"] += 300
    wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()


def test_a_hotspot_coming_back_after_a_reboot_is_kept(hotspot_clock):
    from pt_miniscreen.pages.root import wifi_sign_in

    clock, record = hotspot_clock
    record(age=3600)
    # NetworkManager brings it back a little after the miniscreen starts
    wifi_sign_in.forget_hotspot_if_gone()
    clock["now"] += 30
    clock["state"] = "Active"
    wifi_sign_in.forget_hotspot_if_gone()
    clock["now"] += 300
    wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()


def test_a_portal_that_https_gets_through_is_not_one(run_command, mocker):
    from pt_miniscreen import network_status

    reaches = mocker.patch.object(network_status, "reaches_pi_top", return_value=True)
    run_command.return_value = "portal\n"

    assert network_status.needs_sign_in() is False
    assert network_status.is_behind_portal() is False
    assert network_status.is_online() is True
    reaches.assert_called_once_with()


def test_a_portal_that_https_cannot_get_through_is_one(run_command, mocker):
    from pt_miniscreen import network_status

    mocker.patch.object(network_status, "reaches_pi_top", return_value=False)
    run_command.return_value = "portal\n"

    assert network_status.needs_sign_in() is True
    assert network_status.is_behind_portal() is True
    assert network_status.is_online() is False


def test_online_only_with_full_connectivity(run_command, mocker):
    from pt_miniscreen import network_status

    reaches = mocker.patch.object(network_status, "reaches_pi_top")
    for value, online in (("full", True), ("limited", False), ("none", False)):
        run_command.return_value = value
        assert network_status.needs_sign_in() is False
        assert network_status.is_online() is online
    reaches.assert_not_called()


def test_a_good_https_check_is_kept_for_5_minutes(run_command, mocker):
    from pt_miniscreen import network_status

    now = {"value": 1000.0}
    mocker.patch.object(network_status, "monotonic", side_effect=lambda: now["value"])
    reaches = mocker.patch.object(network_status, "reaches_pi_top", return_value=True)
    run_command.return_value = "portal"

    network_status.needs_sign_in()
    now["value"] += 299
    network_status.needs_sign_in()
    assert reaches.call_count == 1

    reaches.return_value = False
    now["value"] += 1
    assert network_status.needs_sign_in() is True
    assert reaches.call_count == 2


def test_a_failed_https_check_is_retried_after_30_seconds(run_command, mocker):
    from pt_miniscreen import network_status

    now = {"value": 1000.0}
    mocker.patch.object(network_status, "monotonic", side_effect=lambda: now["value"])
    # e.g. the clock before NTP: "certificate is not yet valid"
    reaches = mocker.patch.object(network_status, "reaches_pi_top", return_value=False)
    run_command.return_value = "portal"

    assert network_status.needs_sign_in() is True
    now["value"] += 29
    assert network_status.needs_sign_in() is True
    assert reaches.call_count == 1

    reaches.return_value = True
    now["value"] += 1
    assert network_status.needs_sign_in() is False
    assert reaches.call_count == 2


def test_check_now_keeps_the_https_check_cached(run_command, mocker):
    from pt_miniscreen import network_status

    now = {"value": 1000.0}
    mocker.patch.object(network_status, "monotonic", side_effect=lambda: now["value"])
    reaches = mocker.patch.object(network_status, "reaches_pi_top", return_value=False)
    run_command.return_value = "portal"

    assert network_status.needs_sign_in() is True
    # the sign-in steps are on screen: NetworkManager is asked every poll, HTTPS
    # only when the failure is 30 s old
    reaches.return_value = True
    now["value"] += 29
    assert network_status.needs_sign_in(check_now=True) is True
    assert reaches.call_count == 1

    now["value"] += 1
    assert network_status.needs_sign_in(check_now=True) is False
    assert reaches.call_count == 2


def test_the_https_check_is_redone_when_networkmanager_changes(run_command, mocker):
    from pt_miniscreen import network_status

    reaches = mocker.patch.object(network_status, "reaches_pi_top", return_value=True)
    run_command.return_value = "portal"
    network_status.needs_sign_in()

    run_command.return_value = "none"
    network_status.needs_sign_in()
    run_command.return_value = "portal"
    reaches.return_value = False
    assert network_status.needs_sign_in() is True
    assert reaches.call_count == 2


def test_https_check_verifies_the_certificate_and_takes_any_answer(https_check):
    import ssl

    import re

    from pt_miniscreen.network_status import USER_AGENT, reaches_pi_top

    https_check.return_value.request.side_effect = None
    https_check.return_value.getresponse.return_value.status = 302

    assert reaches_pi_top() is True
    host = https_check.call_args.args[0]
    context = https_check.call_args.kwargs["context"]
    assert host == "further.pi-top.com"
    assert https_check.call_args.kwargs["timeout"] == 5
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    https_check.return_value.request.assert_called_once_with(
        "HEAD", "/", headers={"User-Agent": USER_AGENT}
    )
    assert re.fullmatch(r"pt-miniscreen(/[^ ]+)? \(connectivity check\)", USER_AGENT)
    https_check.return_value.close.assert_called_once_with()


def test_https_check_fails_on_a_bad_certificate(https_check):
    import ssl

    from pt_miniscreen.network_status import reaches_pi_top

    https_check.return_value.request.side_effect = ssl.SSLCertVerificationError(
        "hostname mismatch"
    )

    assert reaches_pi_top() is False
    https_check.return_value.close.assert_called_once_with()
