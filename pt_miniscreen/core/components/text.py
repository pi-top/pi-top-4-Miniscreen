import logging
from functools import lru_cache
from math import ceil

import PIL.Image
import PIL.ImageDraw
import PIL.ImageFont

from pt_miniscreen.core.utils import get_font

from .. import Component

logger = logging.getLogger(__name__)

# put in text to draw the O button as a circle
BUTTON_O = "\ue000"


def _button(font):
    """The circle's diameter (an O's height) and its width, 1px clear a side."""
    draw = PIL.ImageDraw.Draw(PIL.Image.new("1", (0, 0)))
    box = draw.textbbox((0, 0), "O", font=font)
    diameter = box[3] - box[1]
    return diameter, max(draw.textlength("O", font=font), diameter) + 2


def get_text_size(text, font):
    buttons = text.count(BUTTON_O)
    # measured with an O for each circle, then widened to fit the circles
    text = text.replace(BUTTON_O, "O")
    draw = PIL.ImageDraw.Draw(PIL.Image.new("1", (0, 0), color="black"))
    bounding_box = draw.textbbox(
        (0, 0),
        text=text,
        font=font,
    )
    extra = 0
    if buttons:
        # whole pixels: scrolling text steps through the width with range()
        extra = ceil(buttons * (_button(font)[1] - draw.textlength("O", font=font)))
    return (
        bounding_box[2] - bounding_box[0] + extra,
        bounding_box[3] - bounding_box[1],
    )


def create_wrapped_text(text, font, max_width):
    words = text.split(" ")
    words.reverse()  # reverse words to avoid costly list operations later
    lines = [words.pop()]  # setup first line to equal first word

    while len(words) > 0:
        word = words.pop()

        # try adding word to the current line and move onto next word if it fits
        line = f"{lines[-1]} {word}"
        if get_text_size(line, font)[0] < max_width:
            lines[-1] = line
            continue

        # word doesn't fit on current line so use it to create next line
        lines.append(word)

    return "\n".join(lines)


class Text(Component):
    size = (0, 0)

    def __init__(
        self,
        text="",
        get_text=None,
        font=None,
        font_size=20,
        fill=1,
        align="left",
        vertical_align="top",
        bold=False,
        italics=False,
        spacing=0,
        wrap=True,
        get_text_interval=1,
        initial_state={},
        **kwargs,
    ):
        font = get_font(font_size, bold, italics) if font is None else font
        self._get_text = get_text

        super().__init__(
            **kwargs,
            initial_state={
                **initial_state,
                "text": text,
                "font": font,
                "fill": fill,
                "align": align,
                "vertical_align": vertical_align,
                "spacing": spacing,
                "wrap": wrap,
            },
        )

        # Memoize expensive methods
        self.get_text_size = lru_cache(get_text_size)
        self.create_wrapped_text = lru_cache(create_wrapped_text)

        # start polling text if get_text is callable
        if callable(self._get_text):
            self.create_interval(self._update_text, get_text_interval)

    def _update_text(self):
        self.state.update({"text": self._get_text()})

    def _calculate_text_x(self, text, font, width):
        text_size = self.get_text_size(text, font)

        if self.state["align"] == "center":
            return int((width - text_size[0]) / 2)

        if self.state["align"] == "right":
            return width - text_size[0]

        return 0

    def _calculate_text_y(self, text, font, height):
        text_size = self.get_text_size(text, font)

        if self.state["vertical_align"] == "center":
            return int((height - text_size[1]) / 2)

        if self.state["vertical_align"] == "bottom":
            return height - text_size[1]

        return 0

    @property
    def text(self):
        return self.state["text"]

    def render(self, image):
        font = self.state["font"]

        text = self.state["text"]
        if self.state["wrap"]:
            text = self.create_wrapped_text(text, font, image.width)

        xy = (
            self._calculate_text_x(text, font, image.width),
            self._calculate_text_y(text, font, image.height),
        )

        if BUTTON_O in text:
            return self._render_with_buttons(image, text, font, xy)

        # multiline doesn't support anchor so pass none if any newlines found
        anchor = "lt" if "\n" not in text else None

        PIL.ImageDraw.Draw(image).text(
            text=text,
            xy=xy,
            font=font,
            fill=self.state["fill"],
            spacing=self.state["spacing"],
            align=self.state["align"],
            anchor=anchor,
        )

        return image

    def _render_with_buttons(self, image, text, font, xy):
        draw = PIL.ImageDraw.Draw(image)
        fill = self.state["fill"]
        diameter, slot = _button(font)
        lines = text.split("\n")
        anchor = "lt" if len(lines) == 1 else "la"
        # line step as Pillow 9 multiline text
        step = draw.textbbox((0, 0), "A", font=font)[3] + self.state["spacing"]
        block_width = self.get_text_size(text, font)[0]

        for i, line in enumerate(lines):
            parts = line.split(BUTTON_O)
            width = sum(draw.textlength(part, font=font) for part in parts)
            width += slot * (len(parts) - 1)
            x = xy[0]
            if self.state["align"] == "center":
                x += (block_width - width) / 2
            elif self.state["align"] == "right":
                x += block_width - width
            y = xy[1] + i * step

            for j, part in enumerate(parts):
                draw.text((x, y), part, font=font, fill=fill, anchor=anchor)
                x += draw.textlength(part, font=font)
                if j < len(parts) - 1:
                    top = draw.textbbox((x, y), "O", font=font, anchor=anchor)[1]
                    left = int(x + (slot - diameter) / 2)
                    draw.ellipse(
                        (left, top, left + diameter - 1, top + diameter - 1),
                        outline=fill,
                    )
                    x += slot

        return image
