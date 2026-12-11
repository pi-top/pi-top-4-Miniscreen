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
    wifi_sign_in._stop_failed_at["value"] -= wifi_sign_in.RETRY_STOP_AFTER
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
    # daemon threads with joins that time out: a deadlock fails, not hangs
    start = Thread(target=wifi_sign_in.start_hotspot, daemon=True)
    start.start()
    assert starting.wait(5)
    stop = Thread(target=wifi_sign_in.stop_hotspot_if_started, daemon=True)
    stop.start()
    stop.join(0.5)
    assert calls == ["/usr/bin/wifi-ap-sta start"]

    finish_start.set()
    start.join(5)
    stop.join(5)
    assert not start.is_alive() and not stop.is_alive()
    assert calls == [
        "/usr/bin/wifi-ap-sta start",
        "/usr/bin/wifi-ap-sta stop",
        "/usr/bin/wifi-ap-sta disable",
    ]
    assert not wifi_sign_in.hotspot_started()


@pytest.fixture
def hotspot(mocker):
    """The popup's hotspot record, the NetworkManager drop-in and AP status."""
    from pt_miniscreen.pages.root import wifi_sign_in

    state = {"status": {"state": "inactive"}}
    mocker.patch.object(
        wifi_sign_in, "get_ap_mode_status", side_effect=lambda: state["status"]
    )
    run = mocker.patch.object(wifi_sign_in, "run_command")
    wifi_sign_in.start_hotspot()

    def restored_at_boot(restored):
        if restored:
            open(wifi_sign_in.HOTSPOT_RESTORED_FILE, "w").close()
        elif os.path.exists(wifi_sign_in.HOTSPOT_RESTORED_FILE):
            os.remove(wifi_sign_in.HOTSPOT_RESTORED_FILE)

    state["restored_at_boot"] = restored_at_boot
    return state, run


def test_a_hotspot_turned_off_elsewhere_is_forgotten(hotspot):
    from pt_miniscreen.pages.root import wifi_sign_in

    # e.g. the desktop warning's DISABLE: `wifi-ap-sta disable && stop`
    wifi_sign_in.forget_hotspot_if_gone()
    assert not wifi_sign_in.hotspot_started()


@pytest.mark.parametrize(
    "status",
    [
        # NetworkManager not up yet at boot, or a stop that failed part way
        {"state": "inactive"},
        # `wifi-ap-sta status` failed or timed out
        {},
    ],
)
def test_a_hotspot_set_to_come_back_is_kept(hotspot, status):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, _ = hotspot
    state["restored_at_boot"](True)
    state["status"] = status
    for _ in range(20):
        wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()


@pytest.mark.parametrize(
    "status",
    [
        # still up after the web portal's `wifi-ap-sta disable` alone
        {"state": "active", "ssid": "pi-top-7FF2"},
        # `wifi-ap-sta status` failed or timed out
        {},
    ],
)
def test_a_hotspot_not_known_to_be_off_is_kept(hotspot, status):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, _ = hotspot
    state["status"] = status
    wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()


def test_a_start_that_failed_part_way_is_kept(hotspot):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, _ = hotspot
    # `configure` wrote the interface rule, then failed before the drop-in
    open(wifi_sign_in.HOTSPOT_INTERFACE_RULE_FILE, "w").close()
    for _ in range(20):
        wifi_sign_in.forget_hotspot_if_gone()
    assert wifi_sign_in.hotspot_started()


def test_an_old_failed_stop_does_not_hold_back_a_new_hotspot(hotspot, mocker):
    from pt_miniscreen import actions
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = hotspot
    state["restored_at_boot"](True)
    run.side_effect = Exception("exit 1")
    wifi_sign_in.stop_hotspot_if_started()
    assert wifi_sign_in.hotspot_started()

    # the settings toggle takes it over, then the popup starts a new one
    mocker.patch.object(actions, "run_command")
    mocker.patch.object(actions, "get_ap_mode_status", return_value={})
    actions.change_wifi_mode()
    run.side_effect = None
    wifi_sign_in.start_hotspot()
    run.reset_mock()
    wifi_sign_in.stop_hotspot_if_started()
    assert [c.args[0] for c in run.call_args_list] == [
        "/usr/bin/wifi-ap-sta stop",
        "/usr/bin/wifi-ap-sta disable",
    ]


def test_the_check_skips_while_a_start_or_stop_runs(hotspot):
    from threading import Thread

    from pt_miniscreen.pages.root import wifi_sign_in

    with wifi_sign_in._hotspot_lock:
        # in a thread, so waiting on the lock fails the test instead of hanging it
        check = Thread(target=wifi_sign_in.forget_hotspot_if_gone, daemon=True)
        check.start()
        check.join(2)
        assert not check.is_alive()
        assert wifi_sign_in.hotspot_started()
    assert not wifi_sign_in._hotspot_lock.locked()


def test_a_stop_that_keeps_failing_is_tried_until_it_works(hotspot, mocker):
    from pt_miniscreen.pages.root import wifi_sign_in

    state, run = hotspot
    state["restored_at_boot"](True)

    def run_command(command, timeout):
        # fails after deleting the AP connection, before removing the drop-in
        if command.endswith(" stop") and run.fail:
            raise Exception("exit 1")

    run.side_effect = run_command
    run.fail = True
    run.reset_mock()
    clock = {"now": 1000.0}
    mocker.patch.object(wifi_sign_in, "monotonic", side_effect=lambda: clock["now"])
    # every 5 s check while online, for over 10 minutes: tried once a minute
    for _ in range(130):
        wifi_sign_in.stop_hotspot_if_started()
        wifi_sign_in.forget_hotspot_if_gone()
        clock["now"] += 5
    assert wifi_sign_in.hotspot_started()
    assert run.call_count == 11

    run.fail = False
    clock["now"] += wifi_sign_in.RETRY_STOP_AFTER
    wifi_sign_in.stop_hotspot_if_started()
    assert not wifi_sign_in.hotspot_started()


def test_the_real_wifi_ap_sta_paths(mocker):
    from pt_miniscreen.pages.root import wifi_sign_in

    # tests use temporary paths; these are wifi-ap-sta 0.12-0.13's own
    mocker.stopall()
    assert wifi_sign_in.HOTSPOT_RESTORED_FILE == (
        "/lib/systemd/system/NetworkManager.service.d/10-wifi-ap-sta.conf"
    )
    assert wifi_sign_in.HOTSPOT_INTERFACE_RULE_FILE == (
        "/etc/udev/rules.d/70-persistent-net.rules"
    )
    assert wifi_sign_in.HOTSPOT_STARTED_FILE == (
        "/var/lib/pt-miniscreen/hotspot-started"
    )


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


def test_a_check_past_its_deadline_counts_as_failed(run_command, mocker):
    from threading import Event
    from time import monotonic

    from pt_miniscreen import network_status

    release = Event()
    mocker.patch.object(network_status, "CONFIRM_DEADLINE", 0.3)
    reaches = mocker.patch.object(
        network_status, "reaches_pi_top", side_effect=lambda: release.wait(10)
    )
    run_command.return_value = "portal"

    started = monotonic()
    assert network_status.needs_sign_in() is True
    assert monotonic() - started < 1
    release.set()
    reaches.assert_called_once_with()


def test_only_one_https_check_runs_at_a_time(run_command, mocker):
    from threading import Event

    from pt_miniscreen import network_status

    now = {"value": 1000.0}
    mocker.patch.object(network_status, "monotonic", side_effect=lambda: now["value"])
    mocker.patch.object(network_status, "CONFIRM_DEADLINE", 0.2)
    release = Event()
    reaches = mocker.patch.object(
        network_status, "reaches_pi_top", side_effect=lambda: release.wait(10)
    )
    run_command.return_value = "portal"

    network_status.needs_sign_in()
    # the retry comes while the first check still hangs
    now["value"] += network_status.RETRY_FAILED_AFTER
    assert network_status.needs_sign_in() is True
    assert reaches.call_count == 1

    release.set()
    network_status._check["thread"].join(5)
    now["value"] += network_status.RETRY_FAILED_AFTER
    network_status.needs_sign_in()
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
