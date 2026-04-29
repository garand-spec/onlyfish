import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import demo  # noqa: E402


class RemoteSessionTests(unittest.TestCase):
    def setUp(self):
        with demo.remote_sessions_lock:
            demo.remote_sessions.clear()
        with demo.p2p_signal_sessions_lock:
            demo.p2p_signal_sessions.clear()

    def test_create_remote_session_returns_uppercase_id(self):
        created = demo.create_remote_session(now=100.0)
        self.assertEqual(len(created["remote_id"]), demo.REMOTE_ID_LENGTH)
        self.assertEqual(created["remote_id"], created["remote_id"].upper())

    def test_input_and_poll_round_trip(self):
        created = demo.create_remote_session(now=100.0)

        update = demo.update_remote_input(
            {
                "remote_id": created["remote_id"],
                "seq": 3,
                "aim": 0.9,
                "power": 0.6,
                "phase": "charge",
                "button": True,
                "cast_seq": 2,
                "cast_power": 0.7,
                "strike_seq": 5,
                "struggle_active": True,
                "struggle_rod": 0.9,
                "struggle_fish_offset": -0.4,
                "sensor": "HTTPS ready",
            },
            now=101.0,
        )
        snapshot = demo.poll_remote_input({"remote_id": created["remote_id"]}, now=101.5)

        self.assertTrue(update["ok"])
        self.assertTrue(update["screen_connected"])
        self.assertEqual(snapshot["state"]["seq"], 3)
        self.assertAlmostEqual(snapshot["state"]["aim"], 0.62)
        self.assertEqual(snapshot["state"]["phase"], "charge")
        self.assertTrue(snapshot["state"]["button"])
        self.assertEqual(snapshot["state"]["cast_seq"], 2)
        self.assertEqual(snapshot["state"]["strike_seq"], 5)
        self.assertTrue(snapshot["state"]["struggle_active"])
        self.assertAlmostEqual(snapshot["state"]["struggle_rod"], 0.75)
        self.assertAlmostEqual(snapshot["state"]["struggle_fish_offset"], -0.16)
        self.assertTrue(snapshot["controller_connected"])

    def test_poll_reports_disconnected_controller_after_timeout(self):
        created = demo.create_remote_session(now=100.0)
        demo.update_remote_input({"remote_id": created["remote_id"], "seq": 1}, now=101.0)

        snapshot = demo.poll_remote_input(
            {"remote_id": created["remote_id"]},
            now=101.0 + demo.REMOTE_CONTROLLER_TIMEOUT_SECONDS + 0.1,
        )

        self.assertFalse(snapshot["controller_connected"])
        self.assertGreater(snapshot["controller_age"], demo.REMOTE_CONTROLLER_TIMEOUT_SECONDS)

    def test_expired_session_is_removed(self):
        created = demo.create_remote_session(now=100.0)

        with self.assertRaises(demo.RemoteError):
            demo.poll_remote_input(
                {"remote_id": created["remote_id"]},
                now=100.0 + demo.REMOTE_SESSION_TTL_SECONDS + 1,
            )


class P2PSignalSessionTests(unittest.TestCase):
    def setUp(self):
        with demo.remote_sessions_lock:
            demo.remote_sessions.clear()
        with demo.p2p_signal_sessions_lock:
            demo.p2p_signal_sessions.clear()

    def test_create_p2p_session_returns_tokens(self):
        created = demo.create_p2p_signal_session(now=100.0)

        self.assertEqual(len(created["session_id"]), demo.P2P_SIGNAL_ID_LENGTH)
        self.assertEqual(len(created["host_token"]), demo.P2P_SIGNAL_TOKEN_BYTES * 2)
        self.assertEqual(len(created["guest_token"]), demo.P2P_SIGNAL_TOKEN_BYTES * 2)
        self.assertNotEqual(created["host_token"], created["guest_token"])

    def test_offer_requires_host_token(self):
        created = demo.create_p2p_signal_session(now=100.0)

        with self.assertRaises(demo.P2PSignalError):
            demo.publish_p2p_offer(
                {
                    "session_id": created["session_id"],
                    "host_token": "bad-token",
                    "sdp": "v=0\no=- 1 1 IN IP4 127.0.0.1\n",
                },
                now=101.0,
            )

    def test_join_claim_and_answer_publish_are_bound_to_guest(self):
        created = demo.create_p2p_signal_session(now=100.0)
        demo.publish_p2p_offer(
            {
                "session_id": created["session_id"],
                "host_token": created["host_token"],
                "sdp": "v=0\no=- 1 1 IN IP4 127.0.0.1\n",
            },
            now=101.0,
        )

        join = demo.fetch_p2p_offer(
            {
                "session_id": created["session_id"],
                "guest_token": created["guest_token"],
            },
            now=102.0,
        )
        self.assertTrue(join["offer_ready"])
        self.assertTrue(join["claim_token"])

        with self.assertRaises(demo.P2PSignalError):
            demo.fetch_p2p_offer(
                {
                    "session_id": created["session_id"],
                    "guest_token": created["guest_token"],
                },
                now=103.0,
            )

        answered = demo.publish_p2p_answer(
            {
                "session_id": created["session_id"],
                "guest_token": created["guest_token"],
                "claim_token": join["claim_token"],
                "sdp": "v=0\no=- 2 2 IN IP4 127.0.0.1\n",
            },
            now=104.0,
        )
        self.assertTrue(answered["ok"])

        with self.assertRaises(demo.P2PSignalError):
            demo.publish_p2p_answer(
                {
                    "session_id": created["session_id"],
                    "guest_token": created["guest_token"],
                    "claim_token": join["claim_token"],
                    "sdp": "v=0\no=- 3 3 IN IP4 127.0.0.1\n",
                },
                now=105.0,
            )

    def test_poll_requires_host_token(self):
        created = demo.create_p2p_signal_session(now=100.0)
        demo.publish_p2p_offer(
            {
                "session_id": created["session_id"],
                "host_token": created["host_token"],
                "sdp": "v=0\no=- 1 1 IN IP4 127.0.0.1\n",
            },
            now=101.0,
        )
        join = demo.fetch_p2p_offer(
            {
                "session_id": created["session_id"],
                "guest_token": created["guest_token"],
            },
            now=102.0,
        )
        demo.publish_p2p_answer(
            {
                "session_id": created["session_id"],
                "guest_token": created["guest_token"],
                "claim_token": join["claim_token"],
                "sdp": "v=0\no=- 2 2 IN IP4 127.0.0.1\n",
            },
            now=103.0,
        )

        poll = demo.poll_p2p_answer(
            {
                "session_id": created["session_id"],
                "host_token": created["host_token"],
            },
            now=104.0,
        )
        self.assertTrue(poll["answer_ready"])

        with self.assertRaises(demo.P2PSignalError):
            demo.poll_p2p_answer(
                {
                    "session_id": created["session_id"],
                    "host_token": created["guest_token"],
                },
                now=105.0,
            )


if __name__ == "__main__":
    unittest.main()
