from rvw_tools.validate import allowed_to_fall


def test_fall_allowed_after_replacement():
    assert allowed_to_fall(meter_replaced=True)


def test_fall_refused_otherwise():
    assert not allowed_to_fall(meter_replaced=False)
