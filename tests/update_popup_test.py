from time import sleep

import pytest

from conftest import setup_app


@pytest.fixture
def miniscreen(mocker):
    setup_app(mocker)
    mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )

    from pt_miniscreen.app import App

    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    app = App()
    app.start()
    yield app.miniscreen
    app.stop()


def test_update_screens(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import (
        COMPLETE,
        DOWNLOADING,
        INSTALLING,
        UpdateStatus,
    )

    update_tracker.status = UpdateStatus(DOWNLOADING, 42)
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "downloading.png")

    update_tracker.status = UpdateStatus(INSTALLING, 87)
    sleep(1)
    snapshot.assert_match(miniscreen.device.display_image, "installing.png")

    # dismissed, it stays away and the overview carries the progress
    miniscreen.cancel_button.release()
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "dismissed.png")

    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=1.0)
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "complete-restart.png")

    miniscreen.cancel_button.release()
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")

    # the same completion is shown once
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")


def test_update_without_progress_does_not_pop_up(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import PLANNING, UpdateStatus

    update_tracker.status = UpdateStatus(PLANNING)
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "planning-overview.png")


def test_update_complete_without_restart(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    update_tracker.status = UpdateStatus(COMPLETE, run_id=2.0)
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "complete.png")
