import logging
import traceback
from dataclasses import replace
from os import environ
from threading import Event, RLock, Thread, Timer, current_thread
from time import monotonic
from pt_miniscreen.utils import ButtonEvents

from pitop.system.pitop import Pitop


from .core import App as BaseApp
from .network_status import is_online, needs_sign_in
from .pages.root.wifi_sign_in import forget_hotspot_if_gone, stop_hotspot_if_started
from .root import RootComponent
from . import update_status
from .update_status import COMPLETE, DOWNLOADING, INSTALLING, STEPS

logger = logging.getLogger(__name__)


class App(BaseApp):
    DIMMING_TIMEOUT = 20
    SCREENSAVER_TIMEOUT = 20
    WIFI_SIGN_IN_POLL = 5
    WIFI_SIGNED_IN_SECONDS = 3
    # the steps stay lit while someone follows them, but not for hours (OLED wear)
    WIFI_SIGN_IN_KEEP_AWAKE = 300
    UPDATE_POLL = 2
    # progress stays on screen, dimmed, instead of the screensaver; not for hours
    UPDATE_KEEP_VISIBLE = 1800
    UPDATE_COMPLETE_SECONDS = 600
    # an O press meant for another page must not land on "restart now"
    UPDATE_COMPLETE_AFTER_BUTTONS = 5

    def __init__(self, miniscreen=None):
        self.miniscreen = miniscreen
        self._timer_lock = RLock()
        if miniscreen is None:
            logger.debug("Setting ENV VAR to use miniscreen as system...")
            environ["PT_MINISCREEN_SYSTEM"] = "1"
            logger.debug("Initializing miniscreen...")
            self.miniscreen = Pitop().miniscreen
        assert self.miniscreen is not None

        logger.debug("Initialising app...")

        # display should be `miniscreen.display_image` but that method attempts to
        # import opencv when it's called. We can catch the raised error but cannot
        # prevent the module search. This produces overhead when display is called
        # frequently, which is expected. It's worth noting the import is not cached
        # since the module was not found so the search happens every import attempt
        super().__init__(
            display=self.miniscreen.device.display,
            size=self.miniscreen.size,
            Root=RootComponent,
        )

    def start(self):
        # so a restart mid-update draws the update, not the IP, first
        update_status.tracker.poll(quick=True)
        super().start()

        def set_is_user_controlled(user_has_control) -> None:
            if user_has_control:
                self.stop_timers()
                if self.root.is_project_page:
                    self.root.project_uses_miniscreen(True)
            else:
                self.restore_miniscreen()

            logger.info(
                f"User has {'taken' if user_has_control else 'given back'} control of the miniscreen"
            )

        self.miniscreen.when_user_controlled = lambda: set_is_user_controlled(True)
        self.miniscreen.when_system_controlled = lambda: set_is_user_controlled(False)
        self.miniscreen.select_button.when_released = self.create_button_handler(
            lambda: self.root.handle_button(ButtonEvents.SELECT_RELEASE)
        )
        self.miniscreen.cancel_button.when_released = self.create_button_handler(
            lambda: self.root.handle_button(ButtonEvents.CANCEL_RELEASE)
        )
        self.miniscreen.up_button.when_released = self.create_button_handler(
            lambda: self.root.handle_button(ButtonEvents.UP_RELEASE)
        )
        self.miniscreen.down_button.when_released = self.create_button_handler(
            lambda: self.root.handle_button(ButtonEvents.DOWN_RELEASE)
        )
        self.miniscreen.up_button.when_pressed = self.create_button_handler(
            lambda: self.root.handle_button(ButtonEvents.UP_PRESS)
        )
        self.miniscreen.down_button.when_pressed = self.create_button_handler(
            lambda: self.root.handle_button(ButtonEvents.DOWN_PRESS)
        )

        self.dimmed = False
        self.screensaver_timer = None
        self.dimming_timer = None
        self.start_dimming_timer()

        self.behind_portal = False
        self._sign_in_shown = False
        self._sign_in_awake_since = None
        self._stop_watchers = Event()
        Thread(target=self._watch_wifi_sign_in, daemon=True).start()

        self._last_button_at = None
        self._completed_run, self._pending_complete = update_status.read_completions()
        self._complete_since = None
        self._update_visible_since = None
        self._update_woken = False
        Thread(target=self._watch_update, daemon=True).start()

    def brighten(self):
        self.miniscreen.contrast(255)
        self.dimmed = False

    def dim(self):
        self.miniscreen.contrast(0)
        self.dimmed = True

    def create_button_handler(self, func):
        def handler():
            if self.user_has_control:
                logger.debug("User has control of miniscreen, omitting button press...")
                return

            self._last_button_at = monotonic()
            self.restart_dimming_timer()
            self._sign_in_awake_since = None
            self._update_visible_since = None

            try:
                if self.root.is_screensaver_running:
                    self.root.stop_screensaver()
                    self.brighten()
                    return

                if callable(func):
                    func()

            except Exception as e:
                logger.error("Error in button handler: " + str(e))
                traceback.print_exc()
                self.stop(e)

            if self.dimmed:
                self.brighten()

        return handler

    def wake(self):
        # timers first, so one firing now can't undo the wake
        self.restart_dimming_timer()
        if self.root.is_screensaver_running:
            self.root.stop_screensaver()
        self.brighten()

    def _watch_wifi_sign_in(self):
        while not self._stop_watchers.wait(self.WIFI_SIGN_IN_POLL):
            try:
                self._check_wifi_sign_in()
            except Exception as e:
                logger.error(f"Wi-Fi sign-in check failed: {e}")

    def _check_wifi_sign_in(self):
        if self.root is None:
            return
        # behind a portal NetworkManager rechecks every 5 minutes; while the steps
        # are on screen, check now so they clear soon after signing in
        portal = needs_sign_in(check_now=self.root.showing_wifi_sign_in)
        was_behind_portal = self.behind_portal
        self.behind_portal = portal

        self._keep_sign_in_awake()
        forget_hotspot_if_gone()

        # pop up once per portal, retrying while the miniscreen is busy
        if portal and not self._sign_in_shown and not self.user_has_control:
            if self.root.show_wifi_sign_in():
                self._sign_in_shown = True
                self.wake()
        elif not portal and was_behind_portal:
            self._sign_in_shown = False
            # before the stop: it takes seconds, and the steps would show step 1 meanwhile
            if self.root.showing_wifi_sign_in:
                self.root.wifi_signed_in()
                Timer(self.WIFI_SIGNED_IN_SECONDS, self.root.close_wifi_sign_in).start()
            stop_hotspot_if_started()
        elif is_online():
            # started before a restart or reboot
            stop_hotspot_if_started()

    def _watch_update(self):
        while not self._stop_watchers.wait(self.UPDATE_POLL):
            try:
                self._check_update(update_status.tracker.poll())
            except Exception as e:
                logger.error(f"Update check failed: {e}")

    def _check_update(self, status):
        if self.root is None:
            return
        # wake once per update; preparing alone can be a pass with nothing to do
        if not status.busy:
            self._update_woken = False
        elif status.phase in (DOWNLOADING, INSTALLING) and not self._update_woken:
            if not self.user_has_control:
                self.wake()
            self._update_woken = True

        # the overview shows progress; only the end gets a screen of its own
        # kept past the tracker's window, so a busy miniscreen can't lose it
        pending = self._pending_complete
        if status.phase == COMPLETE and status.run_id != self._completed_run:
            restart = status.restart_required or bool(
                pending and pending.restart_required
            )
            pending = replace(status, restart_required=restart)
            if pending != self._pending_complete:
                self._pending_complete = pending
                update_status.save_completions(self._completed_run, pending)
        if pending is not None and not status.busy:
            if self._buttons_in_use() or self.user_has_control:
                return
            if self.root.show_update_complete(pending.restart_required):
                self._completed_run = pending.run_id
                self._pending_complete = None
                update_status.save_completions(pending.run_id, None)
                self._complete_since = monotonic()
                self.wake()
            return

        if self._complete_since is not None and (
            status.busy
            or monotonic() - self._complete_since > self.UPDATE_COMPLETE_SECONDS
        ):
            self.root.close_update_complete()
            self._complete_since = None

    def _buttons_in_use(self):
        return (
            self._last_button_at is not None
            and monotonic() - self._last_button_at < self.UPDATE_COMPLETE_AFTER_BUTTONS
        )

    def _keep_sign_in_awake(self):
        if not self.root.showing_wifi_sign_in or self.user_has_control:
            self._sign_in_awake_since = None
            return
        if self._sign_in_awake_since is None:
            self._sign_in_awake_since = monotonic()
        if monotonic() - self._sign_in_awake_since < self.WIFI_SIGN_IN_KEEP_AWAKE:
            if not self.dimmed and not self.root.is_screensaver_running:
                self.restart_dimming_timer()

    def restore_miniscreen(self):
        try:
            self.miniscreen.reset()
        except RuntimeError as e:
            logger.error(f"Error resetting miniscreen: {e}")

        self.restart_dimming_timer()
        if self.root.is_screensaver_running:
            self.root.stop_screensaver()

        self.brighten()
        self.display()

    def display(self):
        if self.user_has_control:
            return

        try:
            super().display()

        # When performing actions sometimes the spi addresses can change; this
        # causes a BrokenPipeError because the miniscreen instance tries to send
        # commands to an old SPI address.
        except BrokenPipeError as e:
            logger.error(e)

            # stop the app so that systemd can restart the service
            self.stop(e)

    def stop(self, error=None):
        if hasattr(self, "_stop_watchers"):
            self._stop_watchers.set()
        super().stop(error)
        self.stop_timers()

    @property
    def user_has_control(self) -> bool:
        return self.miniscreen is not None and self.miniscreen.is_active

    def start_screensaver_timer(self):
        with self._timer_lock:
            self.screensaver_timer = Timer(
                self.SCREENSAVER_TIMEOUT, self._screensaver_due
            )
            self.screensaver_timer.start()

    def _screensaver_due(self):
        # drawing stays outside the lock: a failed draw stops the app, which takes it
        with self._timer_lock:
            # a press can cancel the timer just as it fires
            if self.screensaver_timer is not current_thread():
                return
            if self._keep_update_visible():
                self.start_screensaver_timer()  # look again later
                return
        root = self.root
        if root is None:
            return
        root.start_screensaver()
        # a press that came meanwhile may have checked before the start
        if self._timer_replaced(self.screensaver_timer):
            root.stop_screensaver()

    def _timer_replaced(self, timer):
        return timer is not current_thread() and not self.user_has_control

    def _keep_update_visible(self):
        if (
            self.root is None
            or self.user_has_control
            or update_status.tracker.status.phase not in STEPS
        ):
            self._update_visible_since = None
            return False
        if self._update_visible_since is None:
            self._update_visible_since = monotonic()
        return monotonic() - self._update_visible_since < self.UPDATE_KEEP_VISIBLE

    def start_dimming_timer(self):
        def dim_and_start_screensaver_timer():
            with self._timer_lock:
                if self.dimming_timer is not current_thread():
                    return
                self.start_screensaver_timer()
            self.dim()
            if self._timer_replaced(self.dimming_timer):
                self.brighten()

        with self._timer_lock:
            self.dimming_timer = Timer(
                self.DIMMING_TIMEOUT, dim_and_start_screensaver_timer
            )
            self.dimming_timer.start()

    def restart_dimming_timer(self):
        with self._timer_lock:
            self.stop_timers()
            self.start_dimming_timer()

    def stop_timers(self):
        with self._timer_lock:
            if isinstance(self.dimming_timer, Timer):
                self.dimming_timer.cancel()
                self.dimming_timer = None

            if isinstance(self.screensaver_timer, Timer):
                self.screensaver_timer.cancel()
                self.screensaver_timer = None
