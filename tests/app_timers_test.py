from threading import Thread

import pytest

from conftest import setup_app


@pytest.fixture
def app(mocker):
    setup_app(mocker)
    mocker.patch(
        "pt_miniscreen.pages.root.overview.get_pi_top_ip",
        return_value="192.168.192.168",
    )

    from pt_miniscreen.app import App

    app = App()
    app.start()
    yield app
    app.stop()


def test_a_cancelled_timer_that_still_fires_does_nothing(app):
    app.stop_timers()
    # as if the press came just as the timers fired; a project holding the
    # screen stops the draw being undone, so only the guard can stop it
    app.miniscreen.is_active = True
    app._screensaver_due()
    app.miniscreen.is_active = False
    app.start_dimming_timer()
    dim = app.dimming_timer.function
    app.stop_timers()
    dim()
    assert not app.root.is_screensaver_running
    assert not app.dimmed
    assert app.screensaver_timer is None


def test_timers_draw_without_holding_their_lock(app, mocker):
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
