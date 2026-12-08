from pt_miniscreen.components.mixins import HasGutterIcons
from pt_miniscreen.components.progress_bar import ProgressBar
from pt_miniscreen.core.component import Component
from pt_miniscreen.core.components.text import Text
from pt_miniscreen.core.utils import apply_layers, layer
from pt_miniscreen.update_status import (
    COMPLETE,
    DOWNLOADING,
    INSTALLING,
    PLANNING,
    UpdateStatus,
)
from pt_miniscreen.utils import get_image_file_path

FONT_SIZE = 10
LINE_HEIGHT = 14
BAR_HEIGHT = 9
BAR_MARGIN = 4

TITLES = {
    DOWNLOADING: "Downloading updates",
    PLANNING: "Planning update",
    INSTALLING: "Installing updates",
    COMPLETE: "Update complete",
}


def get_lines(status: UpdateStatus):
    title = TITLES.get(status.phase, "Updating")
    if status.phase == COMPLETE:
        return title, "Restart to finish" if status.restart_required else ""
    if status.percent is None:
        return title, "Please wait..."
    return title, f"{status.percent}%"


class UpdatePopup(Component, HasGutterIcons):
    def __init__(self, **kwargs):
        super().__init__(**kwargs, initial_state={"status": UpdateStatus()})
        title, detail = get_lines(self.state["status"])
        self.title = self._line(title)
        self.detail = self._line(detail)
        self.bar = self.create_child(ProgressBar, progress=0)

    def _line(self, text):
        return self.create_child(
            Text,
            text=text,
            font_size=FONT_SIZE,
            align="center",
            vertical_align="center",
            wrap=False,
        )

    def show(self, status: UpdateStatus):
        self.state.update({"status": status})

    @property
    def status(self) -> UpdateStatus:
        return self.state["status"]

    def on_state_change(self, previous_state):
        title, detail = get_lines(self.status)
        self.title.state.update({"text": title})
        self.detail.state.update({"text": detail})
        self.bar.state.update({"progress": self.status.percent or 0})

    def top_gutter_icon(self):
        return get_image_file_path("gutter/cancel.png")

    def bottom_gutter_icon(self):
        return None

    def render(self, image):
        status = self.status
        with_bar = status.phase != COMPLETE and status.percent is not None
        rows = LINE_HEIGHT * 2 + (BAR_HEIGHT + 4 if with_bar else 0)
        top = (image.height - rows) // 2

        layers = [
            layer(self.title.render, size=(image.width, LINE_HEIGHT), pos=(0, top))
        ]
        y = top + LINE_HEIGHT
        if with_bar:
            layers.append(
                layer(
                    self.bar.render,
                    size=(image.width - 2 * BAR_MARGIN, BAR_HEIGHT),
                    pos=(BAR_MARGIN, y + 2),
                )
            )
            y += BAR_HEIGHT + 4
        layers.append(
            layer(self.detail.render, size=(image.width, LINE_HEIGHT), pos=(0, y))
        )
        return apply_layers(image, layers)
