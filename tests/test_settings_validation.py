"""Settings write validation and redaction.

settings.set / settings.update are reachable over the local RPC API, so unknown keys, wrong types
and credential groups must be rejected before anything is persisted.
"""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

from core import config


class ValidateSettingTest(unittest.TestCase):
    def assert_rejected(self, key, value):
        with self.assertRaises(ValueError, msg=f"{key!r} should be rejected"):
            config.validate_setting(key, value)

    def assert_accepted(self, key, value):
        try:
            config.validate_setting(key, value)
        except ValueError as exc:
            self.fail(f"{key!r} should be accepted, got: {exc}")

    # ---------------------------------------------------------------- shape
    def test_empty_and_private_keys_are_rejected(self):
        for key in ("", "   ", "_evil", "island._hidden", "a..b"):
            self.assert_rejected(key, "x")

    def test_unknown_group_is_rejected(self):
        self.assert_rejected("nope.nope", "x")
        self.assert_rejected("credential", {})

    def test_known_group_unknown_leaf_is_rejected(self):
        self.assert_rejected("island.nonexistent_thing", 1)
        self.assert_rejected("agent.nope", 1)

    def test_credential_groups_are_rejected(self):
        self.assert_rejected("integrations", {"vpn_ip_lookup": True})
        self.assert_rejected("integrations.vpn_ip_lookup", "yes")
        self.assert_rejected("keys", [])

    # ---------------------------------------------------------------- types
    def test_type_mismatch_is_rejected(self):
        self.assert_rejected("agent.max_steps", "five")
        self.assert_rejected("agent.max_steps", True)
        self.assert_rejected("user_name", 5)
        self.assert_rejected("island.scale", "1.5")
        self.assert_rejected("island.waves.color", 5)
        self.assert_rejected("scenarios.fast_path", "yes")

    def test_matching_types_are_accepted(self):
        self.assert_accepted("agent.max_steps", 5)
        self.assert_accepted("agent.autonomy", "danger")
        self.assert_accepted("user_name", "en")
        self.assert_accepted("island.scale", 1.5)
        self.assert_accepted("weather.lat", 55.75)
        self.assert_accepted("weather.lat", None)

    def test_autonomy_is_limited_to_known_modes(self):
        for mode in config.AUTONOMY_VALUES:
            self.assert_accepted("agent.autonomy", mode)
        self.assert_rejected("agent.autonomy", "yolo")

    # ---------------------------------------------------------------- open subtrees
    def test_open_maps_accept_user_defined_keys(self):
        self.assert_accepted("models.params", {"groq:x": {"reasoning_effort": "low"}})
        self.assert_accepted("models.custom_providers", {"local": {"base": "http://localhost"}})
        self.assert_accepted("mcp.servers", {"srv": {"command": "npx"}})
        self.assert_accepted("island.parts", {"clock": False})
        self.assert_accepted("island.visual_layout", {"capsule": {}})
        self.assert_accepted("island.visual_layout.capsule", {"clock": {"x": 0, "y": 0, "w": 2, "h": 1}})
        self.assert_accepted("island.panel_size.now", {"w": 560, "h": 460})

    def test_open_maps_still_check_the_value_type(self):
        self.assert_rejected("models.params", "not-an-object")
        self.assert_rejected("mcp.servers", ["not", "an", "object"])
        self.assert_rejected("island.parts", {"clock": "yes"})

    def test_theme_is_a_known_ui_key(self):
        self.assert_accepted("theme", {"preset": "dark", "accent": ""})
        self.assert_accepted("theme", {"preset": "custom:mine", "accent": "nous"})
        self.assert_rejected("theme", "dark")


class RedactTest(unittest.TestCase):
    def test_credential_leaves_are_masked(self):
        out = config.redact({"weather": {"yandex_key": "sk-real", "city": "Казань"}})
        self.assertEqual(out["weather"]["yandex_key"], "•••")
        self.assertEqual(out["weather"]["city"], "Казань")

    def test_empty_values_are_left_alone(self):
        self.assertEqual(config.redact({"weather": {"yandex_key": ""}})["weather"]["yandex_key"], "")

    def test_redact_value_uses_the_key_path(self):
        self.assertEqual(config.redact_value("weather.yandex_key", "sk-real"), "•••")
        self.assertEqual(config.redact_value("user_name", "ru"), "ru")
        self.assertEqual(config.redact_value("weather", {"yandex_key": "yk", "city": "Казань"}),
                         {"yandex_key": "•••", "city": "Казань"})

    def test_public_snapshot_masks_the_real_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "settings.json"
            path.write_text(json.dumps({"weather": {"yandex_key": "sk-live"}}), encoding="utf-8")
            store = config.Settings(path)
            self.assertEqual(store.snapshot()["weather"]["yandex_key"], "sk-live")
            self.assertEqual(store.public_snapshot()["weather"]["yandex_key"], "•••")


class SettingsSetTest(unittest.TestCase):
    """Writes that bypass validation must not reach disk."""

    def make_store(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return config.Settings(pathlib.Path(tmp.name) / "settings.json")

    def test_set_rejects_an_unknown_key_without_writing(self):
        store = self.make_store()
        with self.assertRaises(ValueError):
            store.set("evil.path", {"a": 1})
        self.assertNotIn("evil", store.snapshot())
        self.assertFalse(store.path.exists(), "nothing should be persisted")

    def test_set_rejects_a_wrong_type(self):
        store = self.make_store()
        with self.assertRaises(ValueError):
            store.set("agent.max_steps", "many")
        self.assertEqual(store.get("agent.max_steps"), config.DEFAULTS["agent"]["max_steps"])

    def test_set_accepts_a_valid_change_and_persists_it(self):
        store = self.make_store()
        store.set("agent.autonomy", "danger")
        self.assertEqual(store.get("agent.autonomy"), "danger")
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8"))["agent"]["autonomy"], "danger")

    def test_update_rejects_the_whole_batch_atomically(self):
        store = self.make_store()
        with self.assertRaises(ValueError):
            store.update({"user_name": "en", "agent.max_steps": "many"})
        # The first key must not have been applied before the second one failed.
        self.assertNotEqual(store.get("user_name"), "en")

    def test_reset_restores_the_default(self):
        store = self.make_store()
        store.set("user_name", "en")
        store.reset("user_name")
        self.assertEqual(store.get("user_name"), config.DEFAULTS["user_name"])

    def test_removed_island_health_and_focus_are_dropped(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "settings.json"
        path.write_text(json.dumps({"island": {
            "health": {"enabled": True, "interval": 20},
            "parts": {"clock": True, "focus": False, "w_health": True, "caps": True, "sleep": True,
                      "ticker": True, "obs": True, "battery_percent": True, "p_eq": True},
            "layout": {"left": ["clock", "focus"], "right": ["sleep", "ticker"]},
            "panel_layout": {"now": {"w_note": {"x": 0}, "w_health": {"x": 1}}},
            "visual_layout": {"capsule": {"clock": {"x": 0}, "focus": {"x": 1}, "caps": {"x": 2}},
                              "now": {"w_note": {"x": 0}, "w_health": {"x": 1}, "p_eq": {"x": 2}}}},
            "integrations": {"obs": {"port": 4455, "password": "x"}, "downloads": True}},
            ensure_ascii=False), encoding="utf-8")
        store = config.Settings(path)
        self.assertIsNone(store.get("island.health"))
        self.assertEqual(store.get("island.parts"), {"clock": True})
        self.assertEqual(store.get("island.visual_layout"), {
            "capsule": {"clock": {"x": 0}}, "now": {"w_note": {"x": 0}}})
        self.assertEqual(store.get("island.panel_layout"), {"now": {"w_note": {"x": 0}}})
        self.assertEqual(store.get("island.layout"), {"left": ["clock"], "right": []})
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("health", raw["island"])
        self.assertNotIn("caps", raw["island"]["parts"])
        self.assertNotIn("caps", raw["island"]["visual_layout"]["capsule"])
        blob = json.dumps(raw, ensure_ascii=False)
        for gone in ("focus", "w_health", "sleep", "ticker", "obs", "battery_percent", "p_eq"):
            self.assertNotIn(gone, blob)
        self.assertNotIn("obs", raw.get("integrations", {}))


if __name__ == "__main__":
    unittest.main()
