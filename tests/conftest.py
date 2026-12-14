import pytest

from lecturesum import events


@pytest.fixture(autouse=True)
def _reset_closing():
    events.closing.clear()
    yield
    events.closing.clear()
