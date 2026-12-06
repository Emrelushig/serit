import datetime as dt
from unittest.mock import patch

import pytest
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

import grok_quota
import grok_usage
import opencode_panel
import top_strip


NOW = dt.datetime(2026, 12, 6, 12, tzinfo=dt.timezone.utc)
RESET = "2026-12-07T12:00:00Z"


def billing(period="WEEKLY", **fields):
    return {"config": {"currentPeriod": {
        "type": f"USAGE_PERIOD_TYPE_{period}", "end": RESET,
    }, **fields}}


@pytest.mark.parametrize(("period", "label"), [("weekly", "haftalık"), ("monthly", "aylık")])
def test_active_period_without_percentage_keeps_its_reset(period, label):
    data = grok_quota.normalize_billing(billing(period.upper()), NOW)
    key, window = grok_quota.window(data)

    assert key == period
    assert window["status"] == "percentage_not_reported"
    assert window["remaining_percent"] is None
    assert window["reset_at"] == RESET
    assert "—" in grok_usage.quota_summary(data)
    assert window["reset_display"] in grok_usage.quota_summary(data)

    extracted = top_strip.extract_grok_windows({**data, "brand": "grok"})
    assert extracted.weekly is None
    assert extracted.weekly_label == label
    assert extracted.weekly_reset == window["reset_display"]


@pytest.mark.parametrize("used, remaining", [(0, 100), (100, 0)])
def test_explicit_percentage_is_preserved(used, remaining):
    data = grok_quota.normalize_billing(billing(creditUsagePercent=used), NOW)
    assert grok_quota.window(data)[1]["remaining_percent"] == remaining


def test_window_prefers_reported_percentage_over_unknown_percentage():
    weekly = grok_quota.normalize_billing(billing(), NOW)
    monthly = grok_quota.normalize_billing(billing("MONTHLY", creditUsagePercent=35), NOW)
    weekly["quota_windows"].update(monthly["quota_windows"])
    assert grok_quota.window(weekly)[0] == "monthly"


@pytest.mark.parametrize("invalid", [True, "0", -1, 101, float("nan")])
def test_invalid_percentage_does_not_count_as_a_report(invalid):
    data = grok_quota.normalize_billing(billing(creditUsagePercent=invalid), NOW)
    assert grok_quota.window(data) is None


def test_expired_period_without_percentage_is_unavailable():
    data = grok_quota.normalize_billing(billing(), NOW + dt.timedelta(days=2))
    assert grok_quota.window(data) is None


def test_panel_draws_reset_with_unknown_percentage():
    app = QApplication.instance() or QApplication([])
    panel = opencode_panel.OpencodePanel()
    data = grok_quota.normalize_billing(billing(), NOW)
    panel.set_data({**data, "brand": "grok"})
    canvas = QPixmap(panel.size())
    draw_metric = opencode_panel.pl.draw_metric

    with patch.object(opencode_panel.pl, "draw_metric", wraps=draw_metric) as draw:
        panel.render(canvas)

    draw.assert_called_once()
    assert draw.call_args.args[2] == "Haftalık kalan"
    assert draw.call_args.args[3] is None
    reset = data["quota_windows"]["weekly"]["reset_display"]
    assert draw.call_args.args[4] == reset
    assert reset in draw.call_args.kwargs["unknown_text"]
    panel.close()
    app.processEvents()
