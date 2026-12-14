"""Shared pytest setup: the fake Bluetooth link for every test that runs in Home Assistant, and the clock."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.bluetooth import async_register_scanner

from tests.simulator import Proxy
from tests.support import FakeLink


@pytest.fixture(autouse=True)
def _harness(request):
    """The fake Bluetooth link for each test that takes the hass fixture.

    The pure tests (test_pure.py) take no hass and get nothing: they load protocol.py and registers.py directly.
    The simulated_logger tests get nothing either: they run the real link over Home Assistant's Bluetooth stack.
    """
    if "hass" not in request.fixturenames or request.node.get_closest_marker("simulated_logger"):
        yield
        return
    request.getfixturevalue("enable_custom_integrations")
    with (
        patch("custom_components.deye_bluetooth.Link", new=FakeLink),
        patch("custom_components.deye_bluetooth.bluetooth.async_ble_device_from_address", return_value=MagicMock()),
        patch("homeassistant.setup.async_process_deps_reqs", new=AsyncMock()),
        patch("homeassistant.setup._async_process_dependencies", new=AsyncMock(return_value=[])),
    ):
        yield


@pytest.fixture
async def logger_proxy(hass, enable_custom_integrations, enable_bluetooth):
    """A Bluetooth proxy that hears the simulated loggers, for the tests marked simulated_logger."""
    proxy = Proxy()
    cancel = async_register_scanner(hass, proxy)
    unsetup = proxy.async_setup()
    yield proxy
    unsetup()
    cancel()


@pytest.fixture
def clock():
    """The coordinator's monotonic clock.  The test moves it: no poll waits for real time."""
    now = [1000.0]
    with patch("custom_components.deye_bluetooth.monotonic", side_effect=lambda: now[0]):
        yield now
