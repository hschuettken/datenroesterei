"""Minimal stand-in for pytest.raises."""


def raises(exc, contains, fn):
    try:
        fn()
    except exc as e:
        assert contains in str(e), f"{contains!r} not in {e}"
        return
    raise AssertionError(f"{exc.__name__} expected")
