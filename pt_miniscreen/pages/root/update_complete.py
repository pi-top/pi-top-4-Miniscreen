import logging
from subprocess import run
from threading import Thread
from time import monotonic

from pt_miniscreen.components.mixins import Actionable, HasGutterIcons
from pt_miniscreen.core.component import Component
from pt_miniscreen.core.components.text import BUTTON_O, Text
from pt_miniscreen.core.utils import apply_layers, layer
from pt_miniscreen.utils import get_image_file_path

logger = logging.getLogger(__name__)

FONT_SIZE = 10
LINE_HEIGHT = 13
# a press that began before the popup appeared isn't an answer to it
IGNORE_PRESSES_SECONDS = 2


def restart():
    """True if systemd accepted the reboot."""
    try:
        return run(["systemctl", "reboot"], timeout=30).returncode == 0
    except Exception as e:
        logger.error(f"Couldn't restart: {e}")
        return False


class UpdateCompletePopup(Component, Actionable, HasGutterIcons):
    def __init__(
        self,
        restart_required=False,
        on_continue=None,
        on_restart_refused=None,
        **kwargs,
    ):
        super().__init__(**kwargs, initial_state={"restarting": False})
        self.restart_required = restart_required
        self.on_continue = on_continue
        self.on_restart_refused = on_restart_refused
        texts = ["Your pi-top has", "been updated.", f"Press {BUTTON_O} to"]
        texts.append("restart now." if restart_required else "continue.")
        self.lines = [self._line(text) for text in texts]
        self.restarting_line = self._line("Restarting...")
        self.shown_at = monotonic()

    def _line(self, text):
        return self.create_child(
            Text,
            text=text,
            font_size=FONT_SIZE,
            align="center",
            vertical_align="center",
            wrap=False,
        )

    def perform_action(self):
        if self.state["restarting"]:
            return
        if monotonic() - self.shown_at < IGNORE_PRESSES_SECONDS:
            return
        if not self.restart_required:
            if self.on_continue:
                self.on_continue()
            return
        logger.info("Restarting to finish the update")
        self.state.update({"restarting": True})
        Thread(target=self._restart, daemon=True).start()

    def _restart(self):
        if not restart():
            logger.error("The restart was refused")
            self.state.update({"restarting": False})
            if self.on_restart_refused:
                self.on_restart_refused()

    def top_gutter_icon(self):
        return get_image_file_path("gutter/cancel.png")

    def bottom_gutter_icon(self):
        if self.state["restarting"]:
            return None
        return get_image_file_path("gutter/tick.png")

    def render(self, image):
        lines = [self.restarting_line] if self.state["restarting"] else self.lines
        top = (image.height - LINE_HEIGHT * len(lines)) // 2
        return apply_layers(
            image,
            [
                layer(
                    line.render,
                    size=(image.width, LINE_HEIGHT),
                    pos=(0, top + i * LINE_HEIGHT),
                )
                for i, line in enumerate(lines)
            ],
        )
