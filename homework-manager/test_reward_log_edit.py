import copy
import time
import unittest
from unittest.mock import patch

import te_ as app


class RewardLogEditTests(unittest.TestCase):
    def setUp(self):
        self.data = {"children": {"test": {"points": 1000, "reward_minutes": 30,
            "used_rewards_today": [{"timestamp": 1, "time": "original date", "minutes": 1000,
                                    "name": "reward", "unit": "points"}]}}}
        app.ADMIN_SESSIONS["test-token"] = time.time() + 60
        self.loader = patch.object(app, "load_data", side_effect=lambda: copy.deepcopy(self.data))
        self.saver = patch.object(app, "save_data", side_effect=self.store)
        self.loader.start()
        self.save_mock = self.saver.start()
        self.addCleanup(self.loader.stop)
        self.addCleanup(self.saver.stop)
        self.addCleanup(lambda: app.ADMIN_SESSIONS.pop("test-token", None))

    def store(self, data):
        self.data = copy.deepcopy(data)

    def edit(self, **values):
        args = dict(child="test", timestamp=1, name="updated", minutes=1500,
                    original_minutes=1000, original_name="reward", direction=1, admin_token="test-token")
        args.update(values)
        return app.edit_reward_log(app.RewardLogEditRequest(**args))

    def test_points_delta_and_preserved_date_unit(self):
        self.assertTrue(self.edit()["success"])
        child = self.data["children"]["test"]
        self.assertEqual(child["points"], 1500)
        self.assertEqual(child["reward_minutes"], 30)
        self.assertEqual(child["used_rewards_today"][0]["time"], "original date")
        self.assertEqual(child["used_rewards_today"][0]["unit"], "points")

    def test_requires_valid_parent_session(self):
        for token in ("", "invalid"):
            with self.assertRaises(app.HTTPException) as caught:
                self.edit(admin_token=token)
            self.assertEqual(caught.exception.status_code, 403)
        app.ADMIN_SESSIONS["test-token"] = 0
        with self.assertRaises(app.HTTPException):
            self.edit()
        self.save_mock.assert_not_called()

    def test_coupon_usage_delta(self):
        log = self.data["children"]["test"]["used_rewards_today"][0]
        log.update(unit="minutes", minutes=10, direction=-1)
        self.assertTrue(self.edit(minutes=15, original_minutes=10, direction=-1)["success"])
        self.assertEqual(self.data["children"]["test"]["reward_minutes"], 25)

    def test_name_only_keeps_balance(self):
        self.assertTrue(self.edit(minutes=1000)["success"])
        self.assertEqual(self.data["children"]["test"]["points"], 1000)

    def test_negative_balance_and_changed_record_rejected(self):
        self.assertFalse(self.edit(minutes=-1)["success"])
        self.assertFalse(self.edit(original_name="stale")["success"])
        self.assertFalse(self.edit(timestamp=999)["success"])
        self.assertFalse(self.edit(direction=-1)["success"])
        self.save_mock.assert_not_called()

    def test_duplicate_save_does_not_apply_delta_twice(self):
        self.assertTrue(self.edit()["success"])
        self.assertFalse(self.edit()["success"])
        self.assertEqual(self.data["children"]["test"]["points"], 1500)

    def test_legacy_time_requires_explicit_direction(self):
        log = self.data["children"]["test"]["used_rewards_today"][0]
        log.pop("unit")
        log["minutes"] = 10
        self.assertIsNone(app.reward_log_direction(log))
        self.assertFalse(self.edit(minutes=15, original_minutes=10, direction=0)["success"])
        self.assertTrue(self.edit(minutes=15, original_minutes=10, direction=-1)["success"])
        self.assertEqual(self.data["children"]["test"]["reward_minutes"], 25)

    def test_goal_type_preserves_points_when_legacy_unit_is_missing(self):
        log = self.data["children"]["test"]["used_rewards_today"][0]
        log.pop("unit")
        log["goal_type"] = "B"
        self.assertTrue(self.edit()["success"])
        child = self.data["children"]["test"]
        self.assertEqual(child["points"], 1500)
        self.assertEqual(child["reward_minutes"], 30)
        self.assertEqual(child["used_rewards_today"][0]["unit"], "points")

    def test_page_goal_cannot_change_legacy_time_balance(self):
        log = self.data["children"]["test"]["used_rewards_today"][0]
        log.pop("unit")
        log["minutes"] = 10
        self.assertTrue(self.edit(minutes=15, original_minutes=10, direction=-1, goal_type="B")["success"])
        child = self.data["children"]["test"]
        self.assertEqual(child["points"], 1000)
        self.assertEqual(child["reward_minutes"], 25)
        self.assertEqual(child["used_rewards_today"][0]["unit"], "minutes")

    def test_delete_requires_parent_and_preserves_balance(self):
        with self.assertRaises(app.HTTPException):
            app.delete_reward_log(app.RewardLogDeleteRequest(child="test", timestamp=1, admin_token="invalid"))
        self.assertTrue(app.delete_reward_log(app.RewardLogDeleteRequest(
            child="test", timestamp=1, admin_token="test-token"))["success"])
        child = self.data["children"]["test"]
        self.assertEqual(child["used_rewards_today"], [])
        self.assertEqual(child["points"], 1000)


if __name__ == "__main__":
    unittest.main()
