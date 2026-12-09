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


def test_progress_stays_on_the_overview(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import INSTALLING, UpdateStatus

    update_tracker.status = UpdateStatus(INSTALLING, 87)
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "installing.png")


def test_update_complete_needing_a_restart(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=1.0)
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "complete-restart.png")

    miniscreen.cancel_button.release()
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")

    # the same completion is shown once
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")


def test_update_complete(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    update_tracker.status = UpdateStatus(COMPLETE, run_id=2.0)
    sleep(1.5)
    snapshot.assert_match(miniscreen.device.display_image, "complete.png")


def test_a_new_update_closes_the_last_completion(miniscreen, update_tracker, snapshot):
    from pt_miniscreen.update_status import COMPLETE, DOWNLOADING, UpdateStatus

    update_tracker.status = UpdateStatus(COMPLETE, run_id=3.0)
    sleep(1.5)
    update_tracker.status = UpdateStatus(DOWNLOADING, 42)
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "downloading.png")


def test_o_restarts_to_finish(miniscreen, update_tracker, snapshot, mocker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    restart = mocker.patch("pt_miniscreen.pages.root.update_complete.restart")
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=4.0)
    sleep(3)
    miniscreen.select_button.release()
    sleep(1)
    snapshot.assert_match(miniscreen.device.display_image, "restarting.png")
    miniscreen.select_button.release()
    sleep(1)
    restart.assert_called_once()


def test_o_continues_without_a_restart(miniscreen, update_tracker, snapshot, mocker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    restart = mocker.patch("pt_miniscreen.pages.root.update_complete.restart")
    update_tracker.status = UpdateStatus(COMPLETE, run_id=5.0)
    sleep(3)
    miniscreen.select_button.release()
    sleep(4.5)
    snapshot.assert_match(miniscreen.device.display_image, "closed.png")
    restart.assert_not_called()


@pytest.fixture
def app_with_short_timeouts(mocker):
    setup_app(mocker, screensaver_timeout=1)
    mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )

    from pt_miniscreen.app import App

    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    app = App()
    app.start()
    yield app
    app.stop()


def test_progress_stays_on_screen_instead_of_the_screensaver(
    app_with_short_timeouts, update_tracker, mocker
):
    from pt_miniscreen.update_status import INSTALLING, UpdateStatus

    app = app_with_short_timeouts
    update_tracker.status = UpdateStatus(INSTALLING, 40)
    sleep(4)
    assert app.dimmed
    assert not app.root.is_screensaver_running

    # only for a while
    mocker.patch.object(app, "UPDATE_KEEP_VISIBLE", 0)
    sleep(2.5)
    assert app.root.is_screensaver_running


def test_an_update_wakes_the_screen(app_with_short_timeouts, update_tracker):
    from pt_miniscreen.update_status import DOWNLOADING, PLANNING, UpdateStatus

    app = app_with_short_timeouts
    sleep(3)
    assert app.root.is_screensaver_running

    # a pass that only checks may find nothing to install
    update_tracker.status = UpdateStatus(PLANNING, 10)
    sleep(1.5)
    assert app.root.is_screensaver_running

    update_tracker.status = UpdateStatus(DOWNLOADING, 5)
    sleep(1.5)
    assert not app.root.is_screensaver_running


@pytest.fixture
def app(mocker):
    setup_app(mocker)
    mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )

    from pt_miniscreen.app import App

    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    app = App()
    app.start()
    yield app
    app.stop()


def test_o_just_after_the_popup_appears_is_not_an_answer(app, update_tracker, mocker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    restart = mocker.patch("pt_miniscreen.pages.root.update_complete.restart")
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=6.0)
    sleep(1)
    assert app.root.showing_update_complete
    app.miniscreen.select_button.release()
    sleep(0.5)
    restart.assert_not_called()
    assert app.root.showing_update_complete
    assert not app.root.active_component.state["restarting"]


def test_completion_waits_until_the_buttons_are_left_alone(app, update_tracker, mocker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    mocker.patch.object(app, "UPDATE_COMPLETE_AFTER_BUTTONS", 2.5)
    app.miniscreen.cancel_button.release()
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=7.0)
    sleep(1.5)
    assert not app.root.showing_update_complete
    sleep(2)
    assert app.root.showing_update_complete


def test_a_refused_restart_asks_again(app, update_tracker, snapshot, mocker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    restart = mocker.patch(
        "pt_miniscreen.pages.root.update_complete.restart", return_value=False
    )
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=8.0)
    sleep(3)
    app.miniscreen.select_button.release()
    sleep(1)
    restart.assert_called_once()
    assert app.root.showing_update_complete
    assert not app.root.active_component.state["restarting"]
    snapshot.assert_match(app.miniscreen.device.display_image, "asks-again.png")
