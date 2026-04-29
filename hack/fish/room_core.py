import threading
import time
import uuid


ROOM_ID_LENGTH = 6
ROOM_MAX_PLAYERS = 2
ROOM_CONNECTION_UNSTABLE_AFTER = 3
ROOM_PLAYER_TIMEOUT = 20
MATCH_COUNTDOWN_SECONDS = 3
MATCH_DURATION_SECONDS = 120
MATCH_TOTAL_FISH = 20
PLAYER_STATE_VALUES = {"idle", "charge", "cast", "wait", "bite", "caught", "struggle"}

rooms = {}
rooms_lock = threading.Lock()


class RoomError(Exception):
    pass


def _now():
    return time.time()


def _generate_room_id():
    return str(uuid.uuid4())[:ROOM_ID_LENGTH].upper()


def _generate_player_id():
    return str(uuid.uuid4())


def _clamp_float(value, minimum, maximum, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:
        return default
    return max(minimum, min(maximum, number))


def _clamp_non_negative(value, default=0):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, number)


def _normalize_room_id(value):
    room_id = str(value or "").strip().upper()
    if len(room_id) != ROOM_ID_LENGTH or not room_id.isalnum():
        raise RoomError("房间号无效")
    return room_id


def _build_player(player_id, aim, now):
    return {
        "id": player_id,
        "score": 0,
        "weight": 0.0,
        "state": "idle",
        "aim": aim,
        "pull": 0.0,
        "bobber_x": 0.0,
        "bobber_y": 0.13,
        "bobber_z": 0.0,
        "last_seen": now,
        "ready": False,
    }


def _connection_state(player, now):
    age = max(0.0, now - player["last_seen"])
    return {
        "state": "connected" if age <= ROOM_CONNECTION_UNSTABLE_AFTER else "unstable",
        "age": round(age, 3),
    }


def _public_player_snapshot(player, now):
    return {
        "id": player["id"],
        "score": player["score"],
        "weight": player["weight"],
        "state": player["state"],
        "aim": player["aim"],
        "pull": player["pull"],
        "bobber_x": player["bobber_x"],
        "bobber_y": player["bobber_y"],
        "bobber_z": player["bobber_z"],
        "ready": player["ready"],
        "connection": _connection_state(player, now),
    }


def _room_snapshot(room, player_id, now):
    opponent = None
    for pid, candidate in room["players"].items():
        if pid != player_id:
            opponent = _public_player_snapshot(candidate, now)
            break
    return {
        "status": room["status"],
        "start_time": room["start_time"],
        "fish_remaining": room["fish_remaining"],
        "player": _public_player_snapshot(room["players"][player_id], now),
        "opponent": opponent,
        "server_time": now,
        "player_count": len(room["players"]),
        "unstable_after": ROOM_CONNECTION_UNSTABLE_AFTER,
        "player_timeout": ROOM_PLAYER_TIMEOUT,
    }


def _cleanup_room_locked(room_id, now):
    room = rooms.get(room_id)
    if not room:
        return None

    stale_ids = [
        pid
        for pid, player in room["players"].items()
        if now - player["last_seen"] > ROOM_PLAYER_TIMEOUT
    ]
    for pid in stale_ids:
        del room["players"][pid]

    if not room["players"]:
        del rooms[room_id]
        return None

    if room["status"] != "finished" and len(room["players"]) < ROOM_MAX_PLAYERS:
        room["status"] = "waiting"
        room["start_time"] = 0

    return room


def _apply_player_presence(player, payload, now):
    player["last_seen"] = now
    state = str(payload.get("state") or player["state"]).strip()
    if state in PLAYER_STATE_VALUES:
        player["state"] = state
    player["aim"] = _clamp_float(payload.get("aim"), -1.2, 1.2, player["aim"])
    player["pull"] = _clamp_float(payload.get("pull"), 0.0, 1.0, player["pull"])
    player["bobber_x"] = _clamp_float(payload.get("bobber_x"), -30.0, 30.0, player["bobber_x"])
    player["bobber_y"] = _clamp_float(payload.get("bobber_y"), -5.0, 10.0, player["bobber_y"])
    player["bobber_z"] = _clamp_float(payload.get("bobber_z"), -50.0, 20.0, player["bobber_z"])
    player["ready"] = bool(payload.get("ready", player["ready"]))


def _start_match_locked(room, now):
    room["status"] = "playing"
    room["start_time"] = now + MATCH_COUNTDOWN_SECONDS
    room["fish_remaining"] = MATCH_TOTAL_FISH
    for player in room["players"].values():
        player["score"] = 0
        player["weight"] = 0.0


def _player_is_connected(player, now):
    return now - player["last_seen"] <= ROOM_CONNECTION_UNSTABLE_AFTER


def _should_start_match(room, now):
    return (
        room["status"] == "waiting"
        and len(room["players"]) == ROOM_MAX_PLAYERS
        and all(player.get("ready", False) for player in room["players"].values())
        and all(_player_is_connected(player, now) for player in room["players"].values())
    )


def _is_match_time_expired(room, now):
    return now > room["start_time"] + MATCH_DURATION_SECONDS


def _requested_catch_gain(payload, previous_score):
    submitted_score = _clamp_non_negative(payload.get("score"), previous_score)
    score_gain = max(0, submitted_score - previous_score)
    if "fish_caught" not in payload:
        return score_gain
    event_gain = _clamp_non_negative(payload.get("fish_caught"), 0)
    return min(score_gain, event_gain)


def _apply_catch_events(room, player, payload):
    if room["fish_remaining"] <= 0:
        room["status"] = "finished"
        return

    previous_score = player["score"]
    previous_weight = player["weight"]
    requested_gain = _requested_catch_gain(payload, previous_score)
    accepted_gain = min(requested_gain, room["fish_remaining"])
    if accepted_gain <= 0:
        return

    player["score"] += accepted_gain
    submitted_weight = _clamp_float(payload.get("weight"), 0.0, 9999.0, previous_weight)
    player["weight"] = max(previous_weight, submitted_weight)
    room["fish_remaining"] -= accepted_gain
    if room["fish_remaining"] == 0:
        room["status"] = "finished"


def reset_rooms():
    with rooms_lock:
        rooms.clear()


def create_room(now=None):
    now = _now() if now is None else now
    with rooms_lock:
        room_id = _generate_room_id()
        while room_id in rooms:
            room_id = _generate_room_id()

        player_id = _generate_player_id()
        rooms[room_id] = {
            "id": room_id,
            "players": {player_id: _build_player(player_id, -0.4, now)},
            "status": "waiting",
            "start_time": 0,
            "fish_remaining": MATCH_TOTAL_FISH,
            "seed": int(now),
        }
        return {
            "room_id": room_id,
            "player_id": player_id,
            "seed": rooms[room_id]["seed"],
        }


def join_room(room_id, now=None):
    now = _now() if now is None else now
    normalized_room_id = _normalize_room_id(room_id)

    with rooms_lock:
        room = rooms.get(normalized_room_id)
        if not room:
            raise RoomError("房间不存在")
        if len(room["players"]) >= ROOM_MAX_PLAYERS:
            raise RoomError("房间已满")
        if room["status"] != "waiting":
            raise RoomError("游戏已开始")

        player_id = _generate_player_id()
        room["players"][player_id] = _build_player(player_id, 0.4, now)
        return {
            "room_id": normalized_room_id,
            "player_id": player_id,
            "seed": room["seed"],
        }


def rejoin_room(room_id, player_id, now=None):
    now = _now() if now is None else now
    normalized_room_id = _normalize_room_id(room_id)
    normalized_player_id = str(player_id or "").strip()
    if not normalized_player_id:
        raise RoomError("玩家无效")

    with rooms_lock:
        room = rooms.get(normalized_room_id)
        if not room or normalized_player_id not in room["players"]:
            raise RoomError("会话已过期，请重新加入房间")

        player = room["players"][normalized_player_id]
        player["last_seen"] = now
        room = _cleanup_room_locked(normalized_room_id, now)
        if room is None or normalized_player_id not in room["players"]:
            raise RoomError("会话已过期，请重新加入房间")

        return {
            "room_id": normalized_room_id,
            "player_id": normalized_player_id,
            "seed": room["seed"],
            "snapshot": _room_snapshot(room, normalized_player_id, now),
        }


def sync_room(payload, now=None):
    now = _now() if now is None else now
    if not isinstance(payload, dict):
        raise RoomError("请求体无效")

    room_id = _normalize_room_id(payload.get("room_id"))
    player_id = str(payload.get("player_id") or "").strip()
    if not player_id:
        raise RoomError("玩家无效")

    with rooms_lock:
        room = rooms.get(room_id)
        if not room or player_id not in room["players"]:
            raise RoomError("房间或玩家无效")

        _apply_player_presence(room["players"][player_id], payload, now)
        room = _cleanup_room_locked(room_id, now)
        if room is None or player_id not in room["players"]:
            raise RoomError("房间已关闭")

        player = room["players"][player_id]
        if _should_start_match(room, now):
            _start_match_locked(room, now)

        if room["status"] == "playing":
            if _is_match_time_expired(room, now):
                room["status"] = "finished"
            elif now >= room["start_time"]:
                _apply_catch_events(room, player, payload)

        return _room_snapshot(room, player_id, now)
