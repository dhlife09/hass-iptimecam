"""Run with the actual Home Assistant pytest fixtures on Linux CI."""
import importlib.util
import pytest

@pytest.fixture(autouse=True)
def enable_integration(request):
    if importlib.util.find_spec("homeassistant") is None:
        pytest.skip("Home Assistant integration tests run on Linux CI")
    request.getfixturevalue("enable_custom_integrations")
