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

    # refused only after the press is handled, as systemctl takes a moment
    restart = mocker.patch(
        "pt_miniscreen.pages.root.update_complete.restart",
        side_effect=lambda: sleep(0.3) or False,
    )
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=8.0)
    sleep(3)
    app.miniscreen.select_button.release()
    sleep(1)
    restart.assert_called_once()
    assert app.root.showing_update_complete
    assert not app.root.active_component.state["restarting"]
    snapshot.assert_match(app.miniscreen.device.display_image, "asks-again.png")
    assert app.root.right_gutter.state["lower_icon_path"].endswith("tick.png")


def _set_user_has_control(mocker, value):
    from pt_miniscreen.app import App

    mocker.patch.object(App, "user_has_control", new=value)


def test_a_completion_missed_while_a_project_ran_shows_after(
    app, update_tracker, mocker
):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    _set_user_has_control(mocker, True)
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=9.0)
    sleep(1)
    # the tracker's window has passed by the time the project ends
    update_tracker.status = UpdateStatus()
    sleep(1)
    assert not app.root.showing_update_complete
    _set_user_has_control(mocker, False)
    sleep(1)
    assert app.root.showing_update_complete
    assert app.root.active_component.restart_required


def test_a_missed_restart_prompt_waits_out_a_later_pass(app, update_tracker, mocker):
    from pt_miniscreen.update_status import COMPLETE, PLANNING, UpdateStatus

    _set_user_has_control(mocker, True)
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=10.0)
    sleep(1)
    update_tracker.status = UpdateStatus(PLANNING, 10)
    _set_user_has_control(mocker, False)
    sleep(1)
    assert not app.root.showing_update_complete
    # a later pass with nothing needing a restart still asks for one
    update_tracker.status = UpdateStatus(COMPLETE, run_id=11.0)
    sleep(1)
    assert app.root.showing_update_complete
    assert app.root.active_component.restart_required


def test_a_completion_already_shown_isnt_shown_after_a_service_restart(
    mocker, update_tracker
):
    from pt_miniscreen import update_status
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    setup_app(mocker)
    from pt_miniscreen.app import App

    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=12.0)
    first = App()
    first.start()
    sleep(1)
    assert first.root.showing_update_complete
    first.stop()

    again = App()
    again.start()
    sleep(1)
    assert not again.root.showing_update_complete
    again.stop()
    assert update_status.read_completions() == (12.0, None)


def test_a_cancelled_timer_that_still_fires_does_nothing(app):
    app.stop_timers()
    # as if the press came just as the timers fired
    app._screensaver_due()
    app.start_dimming_timer()
    dim = app.dimming_timer.function
    app.stop_timers()
    dim()
    assert not app.root.is_screensaver_running
    assert not app.dimmed
    assert app.screensaver_timer is None


def test_a_missed_restart_prompt_survives_a_service_restart(mocker, update_tracker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    setup_app(mocker)
    from pt_miniscreen.app import App

    mocker.patch.object(App, "UPDATE_POLL", 0.5)
    mocker.patch.object(App, "user_has_control", new=True)
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=14.0)
    first = App()
    first.start()
    sleep(1)
    first.stop()

    # back after the tracker's window, and the project has finished
    update_tracker.status = UpdateStatus()
    mocker.patch.object(App, "user_has_control", new=False)
    again = App()
    again.start()
    sleep(1)
    assert again.root.showing_update_complete
    assert again.root.active_component.restart_required
    again.stop()


def test_a_restart_needed_later_replaces_a_continue_popup(app, update_tracker):
    from pt_miniscreen.update_status import COMPLETE, UpdateStatus

    update_tracker.status = UpdateStatus(COMPLETE, run_id=15.0)
    sleep(1)
    assert not app.root.active_component.restart_required
    update_tracker.status = UpdateStatus(COMPLETE, restart_required=True, run_id=16.0)
    sleep(2.5)
    assert app.root.showing_update_complete
    assert app.root.active_component.restart_required


def test_updating_without_progress_lets_the_screensaver_start(
    app_with_short_timeouts, update_tracker
):
    from pt_miniscreen.update_status import UPDATING, UpdateStatus

    # as when the update monitor's shutdown hold is left behind
    update_tracker.status = UpdateStatus(UPDATING)
    sleep(3.5)
    assert app_with_short_timeouts.root.is_screensaver_running


def test_timers_draw_without_holding_their_lock(app, mocker):
    from threading import Thread

    free = []

    def lock_is_free():
        # a failed draw stops the app, and stopping takes the lock
        def try_lock():
            got = app._timer_lock.acquire(timeout=1)
            free.append(got)
            if got:
                app._timer_lock.release()

        t = Thread(target=try_lock)
        t.start()
        t.join()

    mocker.patch.object(app.root, "start_screensaver", side_effect=lock_is_free)
    mocker.patch.object(app, "dim", side_effect=lock_is_free)
    app.restart_dimming_timer()
    dimming = app.dimming_timer
    mocker.patch("pt_miniscreen.app.current_thread", return_value=dimming)
    dimming.function()
    saver = app.screensaver_timer
    mocker.patch("pt_miniscreen.app.current_thread", return_value=saver)
    saver.function()
    app.stop_timers()
    assert free == [True, True]


def test_a_press_while_the_timer_dims_leaves_the_screen_bright(app, mocker):
    def pressed_meanwhile():
        app.miniscreen.contrast(0)
        app.dimmed = True
        app.restart_dimming_timer()

    mocker.patch.object(app, "dim", side_effect=pressed_meanwhile)
    app.restart_dimming_timer()
    timer = app.dimming_timer
    mocker.patch("pt_miniscreen.app.current_thread", return_value=timer)
    timer.function()
    assert not app.dimmed
