"""
test_routing_tools.py — Unit tests for routing fallback logic.

Tests the local distance matrix lookup and decay rate retrieval
without requiring external APIs or Firestore.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.tools.routing_tools import (
    _extract_city_name,
    _local_matrix_distance,
    encode_geohash,
    get_decay_rate,
    haversine_km,
    is_route_eligible_for_batch,
)


class TestLocalDistanceMatrix:
    """Test the last-resort local distance matrix fallback."""

    def test_direct_key_match(self):
        result = _local_matrix_distance("Hubballi", "Belagavi")
        assert result["distance_km"] == 98.0
        assert result["duration_hr"] == 2.1
        assert result["source"] == "local_matrix"

    def test_reverse_key_match(self):
        """Matrix should work in both directions."""
        result = _local_matrix_distance("Belagavi", "Hubballi")
        assert result["distance_km"] == 98.0
        assert result["source"] == "local_matrix"

    def test_unknown_route_returns_error(self):
        result = _local_matrix_distance("Mumbai", "Delhi")
        assert "error" in result
        assert result["distance_km"] == 0.0

    def test_mandi_suffix_and_city_aliases(self):
        result = _local_matrix_distance("Hubballi APMC", "Bangalore APMC Mandi")
        assert result["distance_km"] == 412.0
        assert result["source"] == "local_matrix"


class TestCityNameExtraction:
    """Test city name extraction from various location formats."""

    def test_plain_city_name(self):
        assert _extract_city_name("Hubballi") == "Hubballi"

    def test_city_with_state(self):
        assert _extract_city_name("Hubballi, Karnataka") == "Hubballi"

    def test_coordinates_returned_as_is(self):
        result = _extract_city_name("15.36,75.12")
        assert result == "15.36,75.12"


class TestDecayRate:
    """Test crop decay rate lookup."""

    def test_tomato_midpoint(self):
        result = json.loads(get_decay_rate.run(crop="Tomato"))
        # Midpoint of [1.2, 1.8] = 1.5
        assert result["shrinkage_rate_percent"] == 1.5
        assert result["crop"] == "Tomato"

    def test_onion_midpoint(self):
        result = json.loads(get_decay_rate.run(crop="Onion"))
        # Midpoint of [0.2, 0.4] = 0.3
        assert result["shrinkage_rate_percent"] == pytest.approx(0.3)

    def test_unknown_crop_uses_default(self):
        result = json.loads(get_decay_rate.run(crop="Mango"))
        assert result["shrinkage_rate_percent"] == 1.0
        assert result["source"] == "default_fallback"


class TestSpatialAndTemporalRouteMatching:
    """Test v3.0 geohash, 40 km proximity, and temporal window matching."""

    def test_geohash_and_haversine(self):
        gh = encode_geohash(15.3647, 75.1240, precision=5)
        assert len(gh) == 5
        # Hubballi to Dharwad is ~20 km (< 40 km)
        assert haversine_km(15.3647, 75.1240, 15.4589, 75.0078) < 40.0

    def test_40km_and_time_window_filtering(self):
        now = datetime.now(timezone.utc)
        batch_loc = {"lat": 15.3647, "lng": 75.1240}  # Hubballi
        dest_loc = {"lat": 15.8497, "lng": 74.4977}   # Belagavi

        valid_route = {
            "status": "AVAILABLE",
            "available_from": now - timedelta(hours=1),
            "available_until": now + timedelta(hours=12),
            "origin_location": {"lat": 15.4589, "lng": 75.0078},       # Dharwad (~16 km from Hubballi)
            "destination_location": {"lat": 15.85, "lng": 74.50},
            "is_demo": False,
        }
        assert is_route_eligible_for_batch(valid_route, batch_loc, dest_loc, batch_is_demo=False, now=now) is True

        # Expired route rejected
        expired = dict(valid_route, available_until=now - timedelta(minutes=5))
        assert is_route_eligible_for_batch(expired, batch_loc, dest_loc, batch_is_demo=False, now=now) is False

        # Origin > 40 km away (Bengaluru) rejected
        far_origin = dict(valid_route, origin_location={"lat": 12.9716, "lng": 77.5946})
        assert is_route_eligible_for_batch(far_origin, batch_loc, dest_loc, batch_is_demo=False, now=now) is False
