"""Exercise request/approval history against an in-memory store only."""
import copy
import unittest
from unittest.mock import patch

import te_ as app


class TaskJourneyTests(unittest.TestCase):
    def setUp(self):
        self.data = {"children": {"test": {"points": 1000, "reward_minutes": 30,
            "subjects_a": {"school": [{"title": "reading", "completed": False, "approved": False, "reward_minutes": 5}]},
            "subjects_b": {"garden": [{"title": "practice", "completed": False, "approved": False, "reward_minutes": 1000}]},
            "pending_rewards": [], "future_reward_requests": [], "used_rewards_today": []}}}
        loader = patch.object(app, "load_data", side_effect=lambda: copy.deepcopy(self.data))
        saver = patch.object(app, "save_data", side_effect=self.store)
        loader.start()
        self.save_mock = saver.start()
        self.addCleanup(loader.stop)
        self.addCleanup(saver.stop)

    def store(self, data):
        self.data = copy.deepcopy(data)

    def test_both_goals_preserve_request_and_approval_times_without_duplicate_rewards(self):
        for goal, subject, balance, amount in [("A", "school", "reward_minutes", 5), ("B", "garden", "points", 1000)]:
            with self.subTest(goal=goal):
                req = app.TaskActionRequest(child="test", subject=subject, index=0, goal_type=goal)
                before = self.data["children"]["test"][balance]
                with patch.object(app.time, "time", return_value=100):
                    self.assertTrue(app.complete_task(req)["success"])
                with patch.object(app.time, "time", return_value=200):
                    self.assertFalse(app.complete_task(req)["success"])
                    self.assertTrue(app.approve_task(req)["success"])
                    self.assertFalse(app.approve_task(req)["success"])
                child = self.data["children"]["test"]
                task = child["subjects_" + goal.lower()][subject][0]
                log = child["used_rewards_today"][0]
                self.assertEqual((task["requested_at"], task["approved_at"]), (100, 200))
                self.assertEqual((log["requested_at"], log["approved_at"], log["timestamp"]), (100, 200, 200))
                self.assertEqual(child[balance], before + amount)
                self.assertEqual(log["unit"], "points" if goal == "B" else "minutes")

    def test_legacy_task_has_unknown_request_time_and_remains_stored(self):
        self.data["children"]["test"]["subjects_a"]["school"][0]["completed"] = True
        req = app.TaskActionRequest(child="test", subject="school", index=0)
        self.assertTrue(app.approve_task(req)["success"])
        child = self.data["children"]["test"]
        self.assertIsNone(child["used_rewards_today"][0]["requested_at"])
        self.assertEqual(len(child["subjects_a"]["school"]), 1)

    def test_coupon_request_time_survives_approval_and_pending_removal(self):
        with patch.object(app.time, "time", return_value=100):
            self.assertTrue(app.request_reward(app.RewardUseRequest(child="test", minutes=5, name="video"))["success"])
        with patch.object(app.time, "time", return_value=200):
            self.assertTrue(app.approve_reward(app.RewardActionRequest(child="test", id=100))["success"])
        child = self.data["children"]["test"]
        self.assertEqual(child["pending_rewards"], [])
        self.assertEqual(child["reward_minutes"], 25)
        self.assertEqual(child["used_rewards_today"][0]["requested_at"], 100)
        self.assertEqual(child["used_rewards_today"][0]["approved_at"], 200)

    def test_legacy_coupon_uses_existing_id_for_request_time(self):
        self.data["children"]["test"]["pending_rewards"] = [{"id": 100, "name": "game", "minutes": 5}]
        self.assertTrue(app.approve_reward(app.RewardActionRequest(child="test", id=100))["success"])
        self.assertEqual(self.data["children"]["test"]["used_rewards_today"][0]["requested_at"], 100)

    def test_future_exchange_times_preserve_existing_balance_behavior(self):
        with patch.object(app.time, "time", return_value=100):
            self.assertTrue(app.request_future_reward(app.FutureRewardRequest(child="test", request_type="현금", amount=1000))["success"])
        with patch.object(app.time, "time", return_value=200):
            req = app.FutureRewardActionRequest(child="test", index=0)
            self.assertTrue(app.approve_future_reward(req)["success"])
            self.assertFalse(app.approve_future_reward(req)["success"])
        child = self.data["children"]["test"]
        self.assertEqual(child["points"], 1000)
        self.assertEqual(child["future_reward_requests"][0]["requested_at"], 100)
        self.assertEqual(child["future_reward_requests"][0]["approved_at"], 200)


if __name__ == "__main__":
    unittest.main()
