from now_spinning.notify.eink.land import land


def test_the_land_is_read_from_the_copied_outlines() -> None:
    world = land()

    assert len(world.outlines) > 1000
    border = world.borders[0]
    assert all(-180 <= lon <= 180 and -90 <= lat <= 90 for lon, lat in border.points)
    assert border.west == min(lon for lon, _ in border.points)
    assert border.north == max(lat for _, lat in border.points)
