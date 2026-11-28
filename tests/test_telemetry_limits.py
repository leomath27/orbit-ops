import pytest

from orbit.telemetry import check


def test_in_range_values_raise_nothing():
    assert check("battery_v", 7.4) is None


def test_unknown_metric_is_ignored():
    assert check("mystery", 1e9) is None


@pytest.mark.parametrize("metric,value,severity", [
    ("battery_v", 6.3, "warning"),   # just under the low limit
    ("battery_v", 4.0, "critical"),  # far under
    ("temp_c", 62.0, "warning"),
    ("temp_c", 95.0, "critical"),
])
def test_breach_severity(metric, value, severity):
    assert check(metric, value)[0] == severity
