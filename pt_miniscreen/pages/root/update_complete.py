import logging
from subprocess import Popen

import PIL.ImageDraw

from pt_miniscreen.components.mixins import Actionable, HasGutterIcons
from pt_miniscreen.core.component import Component
from pt_miniscreen.core.components import text as text_module
from pt_miniscreen.core.utils import apply_layers, layer
from pt_miniscreen.utils import get_image_file_path

logger = logging.getLogger(__name__)

FONT_SIZE = 10
LINE_HEIGHT = 13
BUTTON = "{O}"  # drawn as a circle, like the button
BUTTON_SIZE = 8
BUTTON_MARGIN = 1


def restart():
    Popen(["systemctl", "reboot"])


class Line(Component):
    """Centred text, with BUTTON drawn as a circle."""

    def __init__(self, text, **kwargs):
        super().__init__(**kwargs, initial_state={"text": text})

    def render(self, image):
        font = text_module.get_font(FONT_SIZE)
        parts = self.state["text"].split(BUTTON)
        widths = [text_module.get_text_size(p, font)[0] for p in parts]
        button = BUTTON_SIZE + 2 * BUTTON_MARGIN
        x = (image.width - sum(widths) - button * (len(parts) - 1)) // 2
        top = (image.height - BUTTON_SIZE) // 2
        draw = PIL.ImageDraw.Draw(image)
        for i, (part, width) in enumerate(zip(parts, widths)):
            if i:
                left = x + BUTTON_MARGIN
                draw.ellipse(
                    (left, top, left + BUTTON_SIZE - 1, top + BUTTON_SIZE - 1),
                    outline=1,
                )
                x += button
            draw.text((x, image.height // 2), part, font=font, fill=1, anchor="lm")
            x += width
        return image


class UpdateCompletePopup(Component, Actionable, HasGutterIcons):
    def __init__(self, restart_required=False, **kwargs):
        super().__init__(**kwargs, initial_state={"restarting": False})
        self.restart_required = restart_required
        texts = ["Your pi-top has", "been updated"]
        if restart_required:
            texts += ["Press " + BUTTON + " to", "restart now"]
        self.lines = [self.create_child(Line, text=t) for t in texts]
        self.restarting_line = self.create_child(Line, text="Restarting...")

    def perform_action(self):
        if not self.restart_required or self.state["restarting"]:
            return
        logger.info("Restarting to finish the update")
        self.state.update({"restarting": True})
        restart()

    def top_gutter_icon(self):
        return get_image_file_path("gutter/cancel.png")

    def bottom_gutter_icon(self):
        if self.restart_required and not self.state["restarting"]:
            return get_image_file_path("gutter/tick.png")
        return None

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
