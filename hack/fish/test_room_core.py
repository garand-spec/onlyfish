import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import room_core  # noqa: E402


class RoomCoreTests(unittest.TestCase):
    def setUp(self):
        room_core.reset_rooms()

    def test_create_and_join_room(self):
        created = room_core.create_room(now=100.0)
        self.assertEqual(len(created["room_id"]), room_core.ROOM_ID_LENGTH)

        joined = room_core.join_room(created["room_id"], now=101.0)
        self.assertEqual(joined["room_id"], created["room_id"])
        self.assertNotEqual(joined["player_id"], created["player_id"])

    def test_ready_players_start_match_and_reset_scores(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)

        room_core.sync_room(
            {"room_id": created["room_id"], "player_id": created["player_id"], "ready": True, "score": 3, "weight": 4.2},
            now=102.0,
        )
        snapshot = room_core.sync_room(
            {"room_id": created["room_id"], "player_id": joined["player_id"], "ready": True, "score": 2, "weight": 1.1},
            now=103.0,
        )

        self.assertEqual(snapshot["status"], "playing")
        self.assertEqual(snapshot["start_time"], 106.0)
        self.assertEqual(snapshot["fish_remaining"], room_core.MATCH_TOTAL_FISH)
        self.assertEqual(snapshot["player"]["score"], 0)
        self.assertEqual(snapshot["player"]["weight"], 0.0)

    def test_score_delta_is_authoritative_for_fish_consumption(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": created["player_id"], "ready": True}, now=102.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": joined["player_id"], "ready": True}, now=103.0)

        first = room_core.sync_room(
            {
                "room_id": created["room_id"],
                "player_id": created["player_id"],
                "score": 1,
                "weight": 2.4,
                "fish_caught": 1,
            },
            now=107.0,
        )
        second = room_core.sync_room(
            {
                "room_id": created["room_id"],
                "player_id": created["player_id"],
                "score": 1,
                "weight": 2.4,
                "fish_caught": 1,
            },
            now=108.0,
        )

        self.assertEqual(first["fish_remaining"], room_core.MATCH_TOTAL_FISH - 1)
        self.assertEqual(second["fish_remaining"], room_core.MATCH_TOTAL_FISH - 1)

    def test_countdown_does_not_accept_catches(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": created["player_id"], "ready": True}, now=102.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": joined["player_id"], "ready": True}, now=103.0)

        countdown_snapshot = room_core.sync_room(
            {
                "room_id": created["room_id"],
                "player_id": created["player_id"],
                "score": 1,
                "weight": 2.4,
                "fish_caught": 1,
            },
            now=104.0,
        )
        playing_snapshot = room_core.sync_room(
            {
                "room_id": created["room_id"],
                "player_id": created["player_id"],
                "score": 1,
                "weight": 2.4,
                "fish_caught": 1,
            },
            now=107.0,
        )

        self.assertEqual(countdown_snapshot["player"]["score"], 0)
        self.assertEqual(countdown_snapshot["fish_remaining"], room_core.MATCH_TOTAL_FISH)
        self.assertEqual(playing_snapshot["player"]["score"], 1)
        self.assertEqual(playing_snapshot["fish_remaining"], room_core.MATCH_TOTAL_FISH - 1)

    def test_fish_pool_caps_accepted_catches(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": created["player_id"], "ready": True}, now=102.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": joined["player_id"], "ready": True}, now=103.0)

        snapshot = room_core.sync_room(
            {
                "room_id": created["room_id"],
                "player_id": created["player_id"],
                "score": room_core.MATCH_TOTAL_FISH + 5,
                "weight": 50,
                "fish_caught": room_core.MATCH_TOTAL_FISH + 5,
            },
            now=107.0,
        )

        self.assertEqual(snapshot["status"], "finished")
        self.assertEqual(snapshot["fish_remaining"], 0)
        self.assertEqual(snapshot["player"]["score"], room_core.MATCH_TOTAL_FISH)

    def test_stale_player_is_removed_and_room_returns_to_waiting(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": created["player_id"], "ready": True}, now=102.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": joined["player_id"], "ready": True}, now=103.0)

        snapshot = room_core.sync_room(
            {"room_id": created["room_id"], "player_id": created["player_id"], "ready": True},
            now=124.0,
        )

        self.assertEqual(snapshot["status"], "waiting")
        self.assertEqual(snapshot["player_count"], 1)
        self.assertIsNone(snapshot["opponent"])

    def test_rejoin_restores_player_before_timeout(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": created["player_id"], "ready": True}, now=102.0)

        restored = room_core.rejoin_room(joined["room_id"], joined["player_id"], now=115.0)

        self.assertEqual(restored["room_id"], joined["room_id"])
        self.assertEqual(restored["player_id"], joined["player_id"])
        self.assertEqual(restored["snapshot"]["player"]["connection"]["state"], "connected")
        self.assertEqual(restored["snapshot"]["opponent"]["connection"]["state"], "unstable")

    def test_inactive_ready_player_does_not_start_match(self):
        created = room_core.create_room(now=100.0)
        joined = room_core.join_room(created["room_id"], now=101.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": created["player_id"], "ready": True}, now=102.0)
        room_core.sync_room({"room_id": created["room_id"], "player_id": joined["player_id"], "ready": True}, now=110.0)

        self.assertEqual(
            room_core.sync_room(
                {"room_id": joined["room_id"], "player_id": joined["player_id"], "ready": True},
                now=111.0,
            )["status"],
            "waiting",
        )


if __name__ == "__main__":
    unittest.main()
