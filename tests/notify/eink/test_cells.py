from __future__ import annotations

import pytest

pytest.importorskip("PIL")

from PIL import Image

from now_spinning.notify.eink.draw.cells import draw_cell


@pytest.mark.parametrize("shade", [1, 2, 3, 4])
@pytest.mark.parametrize("bilevel", [False, True])
def test_cells_of_one_shade_are_drawn_alike_wherever_they_are(
    shade: int, bilevel: bool
) -> None:
    frame = Image.new("L", (40, 20), 255)

    draw_cell(frame, (0, 0), 10, shade, bilevel=bilevel, grayscale=True)
    draw_cell(frame, (21, 7), 10, shade, bilevel=bilevel, grayscale=True)

    first = frame.crop((0, 0, 10, 10))
    second = frame.crop((21, 7, 31, 17))
    assert first.tobytes() == second.tobytes()


@pytest.mark.parametrize("shade", [1, 2, 3, 4])
def test_a_bilevel_fill_is_black_and_white_in_a_gray_frame(shade: int) -> None:
    frame = Image.new("L", (10, 10), 255)

    draw_cell(frame, (0, 0), 10, shade, bilevel=True, grayscale=True)

    assert set(frame.tobytes()) <= {0, 255}


@pytest.mark.parametrize(("grayscale", "outline"), [(True, 170), (False, 0)])
def test_an_empty_cells_outline_is_unbroken(grayscale: bool, outline: int) -> None:
    frame = Image.new("L", (10, 10), 255)

    draw_cell(frame, (0, 0), 10, 0, bilevel=True, grayscale=grayscale)

    edges = [(0, 0, 10, 1), (0, 9, 10, 10), (0, 0, 1, 10), (9, 0, 10, 10)]
    assert {frame.crop(edge).getextrema() for edge in edges} == {(outline, outline)}
