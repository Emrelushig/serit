"""test_ag_quota_windows_data.py - Unit test suite for Antigravity weekly and 5h quota summary data backend.

Tests cover:
1. Parsing synthetic weekly 12% / 5h 94% -> binding used 88%.
2. Parsing synthetic weekly 0% / 5h 100% (disabled=True) -> binding used 100%, raw 100 preserved.
3. Parsing synthetic Gemini 4 Argon missing 5h bucket -> 5h status='not_provided', remaining=None.
4. Missing remainingFraction -> remaining_percent=None (never assumed 0).
5. Malformed API responses -> graceful handling, no crashes.
6. Multi-account isolation: 1 failing account does not drop or fail the remaining 3 accounts.
7. work_sources.fetch_antigravity propagates limits losslessly to groups.
8. Cache persistence preserves limits on disk round-trip.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

# Will be imported from tools.ag_quota_windows
import sys
SERIT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = SERIT_DIR / "tools"
if str(SERIT_DIR) not in sys.path:
    sys.path.insert(0, str(SERIT_DIR))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import ag_quota_windows as aqw
import work_sources as ws


def test_parse_quota_summary_weekly12_fivehour94() -> None:
    """Verifies weekly=12% and 5h=94% limits parsing and legacy binding used_percent=88%."""
    raw_api = {
        "groups": [
            {
                "displayName": "Gemini Models",
                "buckets": [
                    {
                        "bucketId": "gemini-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "window": "weekly",
                        "resetTime": "2026-11-17T12:00:00Z",
                        "remainingFraction": 0.12,
                    },
                    {
                        "bucketId": "gemini-5h",
                        "displayName": "Five Hour Limit Remaining",
                        "window": "5h",
                        "resetTime": "2026-11-10T22:00:00Z",
                        "remainingFraction": 0.94,
                    },
                ],
            }
        ]
    }
    items = aqw.parse_quota_summary_response(raw_api, alias="Personalb")
    assert len(items) == 1
    item = items[0]
    assert item["account"] == "Personalb"
    assert item["name"] == "Gemini Models"
    assert item["label"] == "Personalb · Gemini Models"

    limits = item["limits"]
    assert limits["weekly"]["remaining_percent"] == 12.0
    assert limits["weekly"]["status"] == "known"
    assert limits["weekly"]["disabled"] is False
    assert limits["weekly"]["reset_at"] == "2026-11-17T12:00:00Z"

    assert limits["five_hour"]["remaining_percent"] == 94.0
    assert limits["five_hour"]["status"] == "known"
    assert limits["five_hour"]["disabled"] is False
    assert limits["five_hour"]["reset_at"] == "2026-11-10T22:00:00Z"

    # Binding used is 100 - 12 = 88.0% because weekly is the constraining window
    assert item["used_percent"] == 88.0
    assert item["reset_at"] == "2026-11-17T12:00:00Z"


def test_parse_quota_summary_weekly0_fivehour100_disabled() -> None:
    """Verifies weekly=0% and 5h=100% disabled=True keeps raw 100 while setting binding used=100%."""
    raw_api = {
        "groups": [
            {
                "displayName": "Claude and GPT models",
                "buckets": [
                    {
                        "bucketId": "3p-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "window": "weekly",
                        "resetTime": "2026-11-15T10:22:56Z",
                        "remainingFraction": 0.0,
                    },
                    {
                        "bucketId": "3p-5h",
                        "displayName": "Five Hour Limit Remaining",
                        "window": "5h",
                        "resetTime": "2026-11-10T22:17:02Z",
                        "disabled": True,
                        "remainingFraction": 1.0,
                    },
                ],
            }
        ]
    }
    items = aqw.parse_quota_summary_response(raw_api, alias="Personala")
    assert len(items) == 1
    item = items[0]
    limits = item["limits"]

    # Weekly exhausted
    assert limits["weekly"]["remaining_percent"] == 0.0
    assert limits["weekly"]["disabled"] is False
    assert limits["weekly"]["status"] == "known"

    # 5h raw remaining 100 is preserved, but marked disabled=True
    assert limits["five_hour"]["remaining_percent"] == 100.0
    assert limits["five_hour"]["disabled"] is True
    assert limits["five_hour"]["status"] == "known"

    # Binding legacy used is 100.0% (exhausted)
    assert item["used_percent"] == 100.0
    assert item["reset_at"] == "2026-11-15T10:22:56Z"


def test_parse_quota_summary_argon_missing_5h() -> None:
    """Verifies Argon or enterprise accounts without 5h window report not_provided."""
    raw_api = {
        "groups": [
            {
                "displayName": "Gemini 4 Argon",
                "buckets": [
                    {
                        "bucketId": "gemini-argon-wtu-weekly",
                        "displayName": "Gemini 4 Argon Weekly Limit",
                        "window": "weekly",
                        "resetTime": "2026-11-17T17:17:02Z",
                        "remainingFraction": 1.0,
                    }
                ],
            }
        ]
    }
    items = aqw.parse_quota_summary_response(raw_api, alias="Personala")
    assert len(items) == 1
    item = items[0]
    limits = item["limits"]

    assert limits["weekly"]["remaining_percent"] == 100.0
    assert limits["weekly"]["status"] == "known"

    # Missing 5h bucket must be explicit 'not_provided' and None remaining
    assert limits["five_hour"]["status"] == "not_provided"
    assert limits["five_hour"]["remaining_percent"] is None
    assert limits["five_hour"]["reset_at"] is None
    assert limits["five_hour"]["disabled"] is False

    assert item["used_percent"] == 0.0


def test_parse_quota_summary_missing_remaining_none() -> None:
    """Verifies that absent remainingFraction yields None, never invented 0.0 or 100.0."""
    raw_api = {
        "groups": [
            {
                "displayName": "Claude and GPT models",
                "buckets": [
                    {
                        "bucketId": "3p-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "window": "weekly",
                        "resetTime": "2026-11-15T10:22:56Z",
                        # remainingFraction intentionally omitted
                    }
                ],
            }
        ]
    }
    items = aqw.parse_quota_summary_response(raw_api, alias="Studio")
    assert len(items) == 1
    item = items[0]
    limits = item["limits"]

    assert limits["weekly"]["remaining_percent"] is None
    assert limits["weekly"]["status"] == "known"
    # Never invent pct when source fraction is missing
    assert item["used_percent"] is None


def test_parse_quota_summary_malformed() -> None:
    """Verifies robust parsing against non-dict, non-list, or missing structure."""
    assert aqw.parse_quota_summary_response({}, alias="TEAM") == []
    assert aqw.parse_quota_summary_response({"groups": "not_a_list"}, alias="TEAM") == []
    assert aqw.parse_quota_summary_response({"groups": [{"buckets": None}]}, alias="TEAM") == []
    assert aqw.parse_quota_summary_response({"groups": [{"displayName": "Foo", "buckets": "bad"}]}, alias="TEAM") == []
    assert aqw.parse_quota_summary_response(None, alias="TEAM") == []
    assert aqw.parse_quota_summary_response("raw_string", alias="TEAM") == []


def test_multi_account_isolation() -> None:
    """Verifies that an error in one account does not drop or fail the other accounts."""
    fake_files = [
        Path("auth/antigravity-personala@example.com.json"),
        Path("auth/antigravity-team@exampleteam.example.com.json"),
        Path("auth/antigravity-studio@studio.example.org.json"),
        Path("auth/antigravity-personalb@example.com.json"),
    ]

    mock_mod = MagicMock()
    mock_mod._ag_dir.return_value = Path("dummy")

    def fake_post(url, body, headers, timeout=4.0):
        return {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {
                            "window": "weekly",
                            "remainingFraction": 1.0,
                            "resetTime": "2026-11-17T10:00:00Z",
                        }
                    ],
                }
            ]
        }

    def fake_token(auth):
        if "exampleteam" in str(auth.get("email", "")):
            raise RuntimeError("TEAM token failure")
        return "fake-token"

    mock_mod._ag_post = fake_post
    mock_mod._ag_token = fake_token

    def fake_read_text(self, *args, **kwargs):
        email = self.stem.replace("antigravity-", "")
        return json.dumps({"email": email, "project_id": "proj"})

    with patch.object(Path, "read_text", fake_read_text):
        res = aqw.fetch_antigravity_windows(mock_mod, auth_files=fake_files)

    assert res["available"] is True
    # Personala, Studio, Personalb succeed (TEAM failed)
    accounts = res["accounts"]
    assert "Personala" in accounts
    assert "Studio" in accounts
    assert "Personalb" in accounts
    assert "TEAM" not in accounts
    assert len(res["windows"]) == 3


def test_work_sources_fetch_antigravity_lossless_limits(tmp_path: Path) -> None:
    """Verifies work_sources.fetch_antigravity receives and passes through limits."""
    py = tmp_path / "python.exe"
    py.touch()
    script = tmp_path / "ag_quota.py"
    script.touch()
    cache_file = tmp_path / "ag_last_cache.json"

    fake_output = {
        "available": True,
        "reason": None,
        "source": "retrieveUserQuotaSummary",
        "fetched_at": "2026-11-10T20:25:00+03:00",
        "windows": [
            {
                "label": "Personalb · Gemini Models",
                "account": "Personalb",
                "name": "Gemini Models",
                "used_percent": 88.0,
                "reset_at": "2026-11-17T12:00:00Z",
                "limits": {
                    "weekly": {
                        "remaining_percent": 12.0,
                        "reset_at": "2026-11-17T12:00:00Z",
                        "disabled": False,
                        "status": "known",
                    },
                    "five_hour": {
                        "remaining_percent": 94.0,
                        "reset_at": "2026-11-10T22:00:00Z",
                        "disabled": False,
                        "status": "known",
                    },
                },
            }
        ],
    }
    mock_proc = MagicMock(returncode=0, stdout=json.dumps(fake_output), stderr="")

    with patch("subprocess.run", return_value=mock_proc):
        res = ws.fetch_antigravity(hermes_py=py, tool_script=script, cache_path=cache_file)

    assert res.get("is_cached") is False
    assert res.get("source") == "retrieveUserQuotaSummary"
    assert res.get("fetched_at") == "2026-11-10T20:25:00+03:00"
    assert len(res["groups"]) == 1

    grp = res["groups"][0]
    assert grp["used"] == 88.0
    assert grp["account"] == "Personalb"
    assert "limits" in grp
    assert grp["limits"]["weekly"]["remaining_percent"] == 12.0
    assert grp["limits"]["five_hour"]["remaining_percent"] == 94.0

    # Cache persistence verification
    assert cache_file.is_file()
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cached["groups"][0]["limits"]["weekly"]["remaining_percent"] == 12.0
    assert cached["groups"][0]["limits"]["five_hour"]["remaining_percent"] == 94.0


def test_endpoint_routing_strictly_daily_no_prod_fallback() -> None:
    """Regression test: primary sole endpoint MUST be daily-cloudcode-pa.

    Prod cloudcode-pa.googleapis.com returns fake 100% quotas.
    1. Even if mod._AG_HOSTS has prod first, helper MUST query daily only.
    2. Prod host must NEVER be called (strictly forbidden).
    3. If daily fails, silent fallback to prod is forbidden; returns unavailable.
    4. The returned source must carry the real daily host.
    """
    called_urls = []

    def mock_post(url, body, headers, timeout=4.0):
        called_urls.append(url)
        if "daily-cloudcode-pa" in url:
            return {
                "groups": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "window": "weekly",
                                "remainingFraction": 0.1132,
                                "resetTime": "2026-11-14T20:18:09Z",
                            },
                            {
                                "window": "5h",
                                "remainingFraction": 0.8539,
                                "resetTime": "2026-11-10T21:28:51Z",
                            },
                        ],
                    }
                ]
            }
        # Prod returns fake 1.0 (100%)
        return {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {
                            "window": "weekly",
                            "remainingFraction": 1.0,
                            "resetTime": "2026-11-17T20:18:09Z",
                        }
                    ],
                }
            ]
        }

    mock_mod = MagicMock()
    # Simulate plugin_api having reverse order (prod first)
    mock_mod._AG_HOSTS = ("https://cloudcode-pa.googleapis.com", "https://daily-cloudcode-pa.googleapis.com")
    mock_mod._ag_post = mock_post
    mock_mod._ag_token.return_value = "fake-token"

    fake_file = Path("auth/antigravity-personalb@example.com.json")
    with patch.object(Path, "read_text", return_value=json.dumps({"email": "personalb@example.com"})):
        res = aqw.fetch_antigravity_windows(mock_mod, auth_files=[fake_file])

    # Assertions
    assert any("daily-cloudcode-pa" in u for u in called_urls), "Must call daily-cloudcode-pa"
    assert not any("https://cloudcode-pa.googleapis.com" in u and "daily" not in u for u in called_urls), (
        f"Prod endpoint was called! Forbidden: {called_urls}"
    )
    assert res.get("source") == "https://daily-cloudcode-pa.googleapis.com"
    gemini_w = res["windows"][0]
    assert gemini_w["limits"]["weekly"]["remaining_percent"] == 11.3
    assert gemini_w["limits"]["five_hour"]["remaining_percent"] == 85.4


def test_endpoint_daily_failure_no_silent_fallback_to_prod() -> None:
    """When daily fails, prod fallback is strictly forbidden."""
    called_urls = []

    def failing_post(url, body, headers, timeout=4.0):
        called_urls.append(url)
        raise RuntimeError("Daily unreachable")

    mock_mod = MagicMock()
    mock_mod._AG_HOSTS = ("https://cloudcode-pa.googleapis.com", "https://daily-cloudcode-pa.googleapis.com")
    mock_mod._ag_post = failing_post
    mock_mod._ag_token.return_value = "fake-token"

    fake_file = Path("auth/antigravity-personalb@example.com.json")
    with patch.object(Path, "read_text", return_value=json.dumps({"email": "personalb@example.com"})):
        res = aqw.fetch_antigravity_windows(mock_mod, auth_files=[fake_file])

    assert res.get("available") is False
    assert not any("https://cloudcode-pa.googleapis.com" in u and "daily" not in u for u in called_urls), (
        "Prod fallback was attempted on daily failure! Forbidden."
    )


def test_cache_invalidation_filters_prod_source_without_file_deletion(tmp_path: Path) -> None:
    """Cache with prod endpoint source must be invalidated (return None) without deleting cache file."""
    cache_file = tmp_path / "ag_last_cache.json"
    prod_payload = {
        "groups": [{"label": "Personala · Gemini", "used": 0.0, "pct": 0.0}],
        "source": "https://cloudcode-pa.googleapis.com",
        "fetched_at": "2026-11-10T20:00:00Z",
    }
    cache_file.write_text(json.dumps(prod_payload), encoding="utf-8")

    # Loading prod source must return None (invalidated)
    cached = ws._load_ag_cache(cache_file)
    assert cached is None, "Prod cache source must be invalidated!"
    # File must NOT be deleted
    assert cache_file.is_file(), "Cache file must not be deleted from disk!"

    # Valid daily source must load successfully
    daily_payload = {
        "groups": [{"label": "Personala · Gemini", "used": 14.2, "pct": 14.2}],
        "source": "https://daily-cloudcode-pa.googleapis.com",
        "fetched_at": "2026-11-10T20:00:00Z",
    }
    cache_file.write_text(json.dumps(daily_payload), encoding="utf-8")
    cached_daily = ws._load_ag_cache(cache_file)
    assert cached_daily is not None
    assert cached_daily["groups"][0]["used"] == 14.2
