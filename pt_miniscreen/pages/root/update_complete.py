from pt_miniscreen.components.mixins import HasGutterIcons
from pt_miniscreen.core.component import Component
from pt_miniscreen.core.components.text import Text
from pt_miniscreen.core.utils import apply_layers, layer
from pt_miniscreen.utils import get_image_file_path

FONT_SIZE = 10
LINE_HEIGHT = 14


class UpdateCompletePopup(Component, HasGutterIcons):
    def __init__(self, restart_required=False, **kwargs):
        super().__init__(**kwargs)
        self.lines = [self._line("Update complete")]
        if restart_required:
            self.lines.append(self._line("Restart to finish"))

    def _line(self, text):
        return self.create_child(
            Text,
            text=text,
            font_size=FONT_SIZE,
            align="center",
            vertical_align="center",
            wrap=False,
        )

    def top_gutter_icon(self):
        return get_image_file_path("gutter/cancel.png")

    def bottom_gutter_icon(self):
        return None

    def render(self, image):
        top = (image.height - LINE_HEIGHT * len(self.lines)) // 2
        return apply_layers(
            image,
            [
                layer(
                    line.render,
                    size=(image.width, LINE_HEIGHT),
                    pos=(0, top + i * LINE_HEIGHT),
                )
                for i, line in enumerate(self.lines)
            ],
        )
