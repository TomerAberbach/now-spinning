from now_spinning.notify.eink.land import land


def test_the_land_is_read_from_the_copied_outlines() -> None:
    world = land()

    assert len(world.outlines) > 1000
    assert all(-180 <= lon <= 180 and -90 <= lat <= 90 for lon, lat in world.borders[0])
