"""Tests for profile and role recommendation logic."""
from __future__ import annotations

import pytest

from itl_provisioner.profiles import (
    PROFILES,
    ROLES,
    recommend_profile,
    recommend_role,
)


class TestProfiles:
    def test_all_profiles_have_required_keys(self):
        required = {"label", "description", "installer"}
        for pid, prof in PROFILES.items():
            missing = required - set(prof.keys())
            assert not missing, f"Profile '{pid}' missing keys: {missing}"

    def test_known_profile_ids(self):
        assert "itl-standard" in PROFILES
        assert "vanilla" in PROFILES

    def test_recommend_role_no_gpu(self):
        role_id, reason = recommend_role([])
        assert isinstance(role_id, str)
        assert role_id in ROLES
        assert reason

    def test_recommend_role_with_gpu(self):
        gpus = [{"name": "NVIDIA A100", "vendor_id": "10de", "device_id": "20b2", "class": "0x0300"}]
        role_id, reason = recommend_role(gpus)
        assert role_id in ROLES

    def test_recommend_profile_returns_valid_profile(self):
        prof_id, reason = recommend_profile([], "worker-app")
        assert prof_id in PROFILES
        assert reason

    def test_recommend_profile_gpu_node(self):
        gpus = [{"name": "NVIDIA A100", "vendor_id": "10de", "device_id": "20b2", "class": "0x0300"}]
        prof_id, reason = recommend_profile(gpus, "worker-gpu")
        assert prof_id in PROFILES
