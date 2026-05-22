"""
Unit tests for fetchers.py transform / parsing logic.

All real HTTP is blocked by the _no_real_network autouse fixture in conftest.py.
Tests mock fetchers._session.get to exercise specific CSV / JSON parse paths.
"""
from __future__ import annotations
import json
import types
import datetime as dt
import pandas as pd
import pytest

import fetchers


# ── MockResponse ──────────────────────────────────────────────────────────────
class MockResponse:
    """Minimal requests.Response stand-in."""

    def __init__(self, text: str = "", status_code: int = 200, ok: bool = True):
        self.text = text
        self.status_code = status_code
        self.ok = ok

    def json(self):
        return json.loads(self.text)


def _mock_get(text="", status_code=200, ok=True):
    """Return a factory that always produces a MockResponse."""
    resp = MockResponse(text=text, status_code=status_code, ok=ok)
    return lambda *a, **kw: resp


# ── _fetch_stooq_jgb10y ───────────────────────────────────────────────────────
class TestFetchStooqJgb10y:
    def test_normal_csv_lowercase_cols(self, monkeypatch):
        csv = "Date,Open,High,Low,Close,Volume\n2026-05-01,1.0,1.1,0.9,1.05,0\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        s = fetchers._fetch_stooq_jgb10y(days_back=10)
        assert s is not None
        assert abs(float(s.iloc[-1]) - 1.05) < 1e-6

    def test_uppercase_cols_normalised(self, monkeypatch):
        csv = "DATE,OPEN,HIGH,LOW,CLOSE,VOLUME\n2026-05-01,1.0,1.1,0.9,0.95,0\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        s = fetchers._fetch_stooq_jgb10y(days_back=10)
        assert s is not None
        assert abs(float(s.iloc[-1]) - 0.95) < 1e-6

    def test_brak_danych_returns_none(self, monkeypatch):
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text="Brak danych"))
        assert fetchers._fetch_stooq_jgb10y() is None

    def test_html_response_returns_none(self, monkeypatch):
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text="<html><body>Error</body></html>"))
        assert fetchers._fetch_stooq_jgb10y() is None

    def test_missing_close_col_returns_none(self, monkeypatch):
        csv = "Date,Open,High,Low,Volume\n2026-05-01,1.0,1.1,0.9,0\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        assert fetchers._fetch_stooq_jgb10y() is None

    def test_non_ok_response_returns_none(self, monkeypatch):
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text="", status_code=404, ok=False))
        assert fetchers._fetch_stooq_jgb10y() is None

    def test_multiple_rows_sorted(self, monkeypatch):
        csv = (
            "Date,Open,High,Low,Close,Volume\n"
            "2026-05-02,1.0,1.1,0.9,1.10,0\n"
            "2026-05-01,1.0,1.1,0.9,1.05,0\n"
        )
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        s = fetchers._fetch_stooq_jgb10y(days_back=10)
        # Last value should be the most recent date (May 2)
        assert abs(float(s.iloc[-1]) - 1.10) < 1e-6


# ── get_ofr_fsi ───────────────────────────────────────────────────────────────
class TestGetOfrFsi:
    def test_normal_csv(self, monkeypatch):
        csv = "Date,OFR FSI\n2026-05-01,0.42\n2026-05-02,0.55\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        val = fetchers.get_ofr_fsi()
        assert val is not None
        assert abs(val - 0.55) < 1e-6

    def test_stress_index_col_variant(self, monkeypatch):
        csv = "Date,Financial Stress Index\n2026-05-01,1.23\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        val = fetchers.get_ofr_fsi()
        assert val is not None
        assert abs(val - 1.23) < 1e-6

    def test_non_200_returns_none(self, monkeypatch):
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text="", status_code=503, ok=False))
        assert fetchers.get_ofr_fsi() is None

    def test_missing_fsi_col_returns_none(self, monkeypatch):
        csv = "Date,SomeOtherColumn\n2026-05-01,1.0\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        assert fetchers.get_ofr_fsi() is None

    def test_empty_csv_returns_none(self, monkeypatch):
        csv = "Date,OFR FSI\n"
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=csv))
        assert fetchers.get_ofr_fsi() is None


# ── _edgar_gc_count ───────────────────────────────────────────────────────────
class TestEdgarGcCount:
    def test_normal_hit_count(self, monkeypatch):
        body = json.dumps({"hits": {"total": {"value": 42, "relation": "eq"}}})
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=body))
        result = fetchers._edgar_gc_count("2026-01-01", "2026-02-01")
        assert result == 42

    def test_total_as_int_legacy(self, monkeypatch):
        body = json.dumps({"hits": {"total": 17}})
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=body))
        assert fetchers._edgar_gc_count("2026-01-01", "2026-02-01") == 17

    def test_non_200_returns_none(self, monkeypatch):
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text="", status_code=429, ok=False))
        assert fetchers._edgar_gc_count("2026-01-01", "2026-02-01") is None

    def test_zero_hits(self, monkeypatch):
        body = json.dumps({"hits": {"total": {"value": 0}}})
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=body))
        assert fetchers._edgar_gc_count("2026-01-01", "2026-02-01") == 0

    def test_missing_hits_key(self, monkeypatch):
        body = json.dumps({})
        monkeypatch.setattr(fetchers._session, "get", _mock_get(text=body))
        assert fetchers._edgar_gc_count("2026-01-01", "2026-02-01") == 0


# ── score_google_trends (pure scoring of z-score dict) ────────────────────────
class TestScoreGoogleTrends:
    def test_red_high_zscore(self):
        scores = {"bank_run": 3.0, "recession": 0.5}
        sig = fetchers.score_google_trends(scores)
        assert sig.level == "RED"

    def test_amber_moderate_zscore(self):
        scores = {"bank_run": 1.8, "recession": 0.5}
        sig = fetchers.score_google_trends(scores)
        assert sig.level == "AMBER"

    def test_green_low_zscore(self):
        scores = {"bank_run": 0.5, "recession": 0.3}
        sig = fetchers.score_google_trends(scores)
        assert sig.level == "GREEN"

    def test_na_all_none(self):
        scores = {"bank_run": None, "recession": None}
        sig = fetchers.score_google_trends(scores)
        assert sig.level == "N/A"

    def test_na_empty_dict(self):
        sig = fetchers.score_google_trends({})
        assert sig.level == "N/A"


# ── get_zillow_rent_yoy CSV transform ─────────────────────────────────────────
class TestGetZillowRentYoy:
    """Tests the pandas transform path with a mocked CSV, bypassing the cache."""

    def _make_csv(self, region_col="RegionName", n_months=14, last_val=200.0, year_ago_val=180.0):
        """Build a minimal ZORI-shaped CSV row with one unique month-column per month."""
        import pandas as pd, io
        # Build unique YYYY-MM strings by incrementing month properly
        year, month = 2024, 3
        months = []
        for _ in range(n_months):
            month += 1
            if month > 12:
                month = 1
                year += 1
            months.append(f"{year}-{month:02d}")
        vals = [150.0] * (n_months - 13) + [year_ago_val] + [160.0] * 11 + [last_val]
        row = {"RegionID": "102001", region_col: "United States", "RegionType": "country"}
        for m, v in zip(months, vals):
            row[m] = v
        df = pd.DataFrame([row])
        buf = io.StringIO()
        df.to_csv(buf, index=False)
        return buf.getvalue()

    def _write_csv(self, tmp_path, **kwargs):
        csv = self._make_csv(**kwargs)
        p = tmp_path / "zori.csv"
        p.write_text(csv, encoding="utf-8")
        return str(p)

    def test_normal_yoy_calculation(self, monkeypatch, tmp_path):
        url = self._write_csv(tmp_path, last_val=200.0, year_ago_val=180.0)
        monkeypatch.setattr(fetchers._edgar, "_ZILLOW_CACHE", tmp_path / "nocache.csv")
        monkeypatch.setattr(fetchers._edgar, "ZILLOW_ZORI_URL", url)
        val = fetchers.get_zillow_rent_yoy()
        assert val is not None
        expected = (200.0 / 180.0 - 1.0) * 100
        assert abs(val - expected) < 0.01

    def test_missing_us_row_returns_none(self, monkeypatch, tmp_path):
        import io
        df = pd.DataFrame([{"RegionName": "California", "2025-01": 300.0}])
        buf = io.StringIO()
        df.to_csv(buf, index=False)
        csv_path = tmp_path / "zori.csv"
        csv_path.write_text(buf.getvalue(), encoding="utf-8")
        monkeypatch.setattr(fetchers._edgar, "_ZILLOW_CACHE", tmp_path / "nocache.csv")
        monkeypatch.setattr(fetchers._edgar, "ZILLOW_ZORI_URL", str(csv_path))
        assert fetchers.get_zillow_rent_yoy() is None

    def test_too_few_months_returns_none(self, monkeypatch, tmp_path):
        url = self._write_csv(tmp_path, n_months=5)
        monkeypatch.setattr(fetchers._edgar, "_ZILLOW_CACHE", tmp_path / "nocache.csv")
        monkeypatch.setattr(fetchers._edgar, "ZILLOW_ZORI_URL", url)
        assert fetchers.get_zillow_rent_yoy() is None


# ── GT cache TTL validation ───────────────────────────────────────────────────
class TestGtCacheTtl:
    def test_ttl_is_12h(self):
        assert fetchers._GT_CACHE_TTL_HOURS == 12


# ── EDGAR rate-limit guard ────────────────────────────────────────────────────
class TestEdgarRateLimit:
    def test_rate_limit_guard_present(self):
        """Verify EDGAR rate-limit guard: parallel impl uses max_workers=4."""
        import inspect
        src = inspect.getsource(fetchers.get_edgar_going_concern)
        assert "max_workers=4" in src, "EDGAR GC must cap concurrency at 4 workers"


# ── BLS v2 API upgrade ────────────────────────────────────────────────────────
class TestBlsCpiBasket:
    def _mock_post(self, body: dict):
        """Return monkeypatch-compatible function for _session.post."""
        resp = MockResponse(text=json.dumps(body))
        return lambda *a, **kw: resp

    def test_v2_pct_change_path(self, monkeypatch):
        """With key set, v2 server-side pct_change is used when present."""
        body = {
            "Results": {"series": [{
                "seriesID": "APU0000702111",
                "data": [{
                    "year": "2026", "period": "M04", "value": "5.00",
                    "calculations": {"pct_changes": {"12": "7.5"}},
                }],
            }]}
        }
        monkeypatch.setattr(fetchers._osint, "_BLS_API_KEY", "fake-bls-key")
        monkeypatch.setattr(fetchers._session, "post", self._mock_post(body))
        result = fetchers.get_cpi_basket_yoy()
        assert result["yoy_pct"] is not None
        assert abs(result["yoy_pct"] - 7.5) < 0.01

    def test_v1_fallback_manual_calc(self, monkeypatch):
        """Without key (v1 path), manual 12-point diff is used."""
        # pts[0]=cur=110, pts[12]=yr_ago=100 → YoY = (110-100)/100*100 = +10%
        data_pts = [
            {"year": "2026", "period": f"M{(12-i) or 12:02d}", "value": "110" if i == 0 else ("100" if i == 12 else "105")}
            for i in range(13)
        ]
        body = {"Results": {"series": [{"seriesID": "APU0000702111", "data": data_pts}]}}
        monkeypatch.setattr(fetchers._osint, "_BLS_API_KEY", "")
        monkeypatch.setattr(fetchers._session, "post", self._mock_post(body))
        result = fetchers.get_cpi_basket_yoy()
        assert result["yoy_pct"] is not None
        assert abs(result["yoy_pct"] - 10.0) < 0.01

    def test_empty_series_returns_none_yoy(self, monkeypatch):
        body = {"Results": {"series": []}}
        monkeypatch.setattr(fetchers._osint, "_BLS_API_KEY", "")
        monkeypatch.setattr(fetchers._session, "post", self._mock_post(body))
        # EIA call will be blocked, so result depends only on BLS
        monkeypatch.setattr(fetchers._osint, "EIA_API_KEY", "")
        result = fetchers.get_cpi_basket_yoy()
        assert result["yoy_pct"] is None

    def test_v2_endpoint_used_when_key_present(self, monkeypatch):
        """Verify v2 URL is selected when BLS key is configured."""
        import inspect
        src = inspect.getsource(fetchers.get_cpi_basket_yoy)
        assert "publicAPI/v2/timeseries/data/" in src


# ── _sign_cache / _verify_cache roundtrip ────────────────────────────────────
class TestCacheSigningRoundtrip:
    def test_roundtrip_valid(self, monkeypatch, tmp_path):
        monkeypatch.setattr(fetchers._config, "_CACHE_SIGNING_KEY", b"test-key-for-signing-0123456789")
        content = b'{"bank_run": 1.5, "ts": 1700000000}'
        sig = fetchers._sign_cache(content)
        assert sig is not None
        sig_path = tmp_path / "cache.sig"
        sig_path.write_text(sig, encoding="ascii")
        assert fetchers._verify_cache(content, sig_path) is True

    def test_tampered_content_fails(self, monkeypatch, tmp_path):
        monkeypatch.setattr(fetchers._config, "_CACHE_SIGNING_KEY", b"test-key-for-signing-0123456789")
        content = b'{"bank_run": 1.5}'
        sig = fetchers._sign_cache(content)
        sig_path = tmp_path / "cache.sig"
        sig_path.write_text(sig, encoding="ascii")
        tampered = b'{"bank_run": 99.9}'
        assert fetchers._verify_cache(tampered, sig_path) is False

    def test_no_signing_key_returns_falsy(self, monkeypatch):
        monkeypatch.setattr(fetchers._config, "_CACHE_SIGNING_KEY", b"")
        assert not fetchers._sign_cache(b"data")

    def test_no_signing_key_verify_returns_true(self, tmp_path, monkeypatch):
        """When no signing key, _verify_cache always passes (unsigned caches are allowed)."""
        monkeypatch.setattr(fetchers._config, "_CACHE_SIGNING_KEY", b"")
        content = b'{"ok": true}'
        result = fetchers._verify_cache(content, tmp_path / "nonexistent.sig")
        assert result is True

    def test_missing_sig_file_with_key_returns_false(self, tmp_path, monkeypatch):
        """Signing key set but no sig file = cache integrity unverifiable → rejected."""
        monkeypatch.setattr(fetchers._config, "_CACHE_SIGNING_KEY", b"test-key-for-signing-0123456789")
        assert fetchers._verify_cache(b"data", tmp_path / "nonexistent.sig") is False
