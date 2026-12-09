from time import sleep

import pytest


@pytest.fixture
def battery():
    from pt_miniscreen.pages.root.overview import battery

    yield battery

    battery.reset()


@pytest.fixture
def internal_ip(mocker):
    def patch(ip=""):
        mocker.patch(
            "pt_miniscreen.pages.root.overview.get_pi_top_ip",
            return_value=ip,
        )

    return patch


def test_overview_battery(battery, miniscreen, snapshot):
    battery.is_charging = True
    battery.when_charging()
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "charging.png")

    battery.is_full = True
    battery.capacity = 100
    battery.when_full()
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "full.png")

    battery.is_charging = False
    battery.is_full = False
    battery.capacity = 99
    battery.when_discharging()
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "discharging.png")

    battery.capacity = 98
    battery.on_capacity_change(98)
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "capacity-change.png")


def test_overview_network(miniscreen, snapshot, internal_ip):
    internal_ip("192.168.192.168")
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "wifi.png")

    internal_ip("10.255.10.255")
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "ethernet.png")

    internal_ip("172.31.172.31")
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "usb.png")

    internal_ip("127.0.0.1")
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "localhost.png")


def test_overview_shows_an_update_in_place_of_the_ip(
    miniscreen, snapshot, internal_ip, update_tracker
):
    from pt_miniscreen.update_status import PLANNING, UPDATING, UpdateStatus

    internal_ip("192.168.192.168")
    update_tracker.status = UpdateStatus(UPDATING)
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "updating.png")

    update_tracker.status = UpdateStatus(PLANNING)
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "planning.png")

    update_tracker.status = UpdateStatus()
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "update-finished.png")


def test_overview_reads_the_ip_every_3_seconds(miniscreen, mocker):
    ip = mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )
    sleep(1)
    ip.reset_mock()
    sleep(6.2)
    assert 1 <= ip.call_count <= 3
