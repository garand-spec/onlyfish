import argparse
import json
<<<<<<< HEAD
import secrets
=======
>>>>>>> d7f7ed0 (first-commit)
import socket
import ssl
import subprocess
import string
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from room_core import (
    MATCH_TOTAL_FISH,
    ROOM_ID_LENGTH,
    RoomError,
    create_room,
    join_room,
    rejoin_room,
    reset_rooms,
    sync_room,
)


ROOT = Path(__file__).resolve().parent
HOST = "0.0.0.0"
DEFAULT_HTTP_PORT = 8000
DEFAULT_HTTPS_PORT = 8443
CERT_DIR = ROOT / ".cert"
CERT_FILE = CERT_DIR / "demo-local.crt"
KEY_FILE = CERT_DIR / "demo-local.key"
OPENSSL_CONFIG = CERT_DIR / "openssl.cnf"
REMOTE_ID_LENGTH = 6
REMOTE_SESSION_TTL_SECONDS = 180
REMOTE_CONTROLLER_TIMEOUT_SECONDS = 3
REMOTE_ALPHABET = string.ascii_uppercase + string.digits
remote_sessions = {}
remote_sessions_lock = threading.Lock()
P2P_SIGNAL_ID_LENGTH = 10
P2P_SIGNAL_TOKEN_BYTES = 16
P2P_SIGNAL_TTL_SECONDS = 180
P2P_SIGNAL_ALPHABET = string.ascii_uppercase + string.digits
p2p_signal_sessions = {}
p2p_signal_sessions_lock = threading.Lock()


class RemoteError(ValueError):
    pass


class P2PSignalError(ValueError):
    pass


def _now():
    return time.time()


def _normalize_remote_id(value):
    remote_id = str(value or "").strip().upper()
    if len(remote_id) != REMOTE_ID_LENGTH or not remote_id.isalnum():
        return ""
    return remote_id


def _generate_remote_id():
    return "".join(secrets.choice(REMOTE_ALPHABET) for _ in range(REMOTE_ID_LENGTH))


def _normalize_p2p_signal_id(value):
    session_id = str(value or "").strip().upper()
    if len(session_id) != P2P_SIGNAL_ID_LENGTH or not session_id.isalnum():
        return ""
    return session_id


def _generate_p2p_signal_id():
    return "".join(secrets.choice(P2P_SIGNAL_ALPHABET) for _ in range(P2P_SIGNAL_ID_LENGTH))


def _normalize_p2p_secret_token(value):
    token = str(value or "").strip().lower()
    if len(token) != P2P_SIGNAL_TOKEN_BYTES * 2:
        return ""
    if any(ch not in "0123456789abcdef" for ch in token):
        return ""
    return token


def _generate_p2p_secret_token():
    return secrets.token_hex(P2P_SIGNAL_TOKEN_BYTES)


def _clamp_number(value, minimum, maximum, default=0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _cleanup_remote_sessions_locked(now):
    expired = []
    for remote_id, session in remote_sessions.items():
        touched_at = max(
            session.get("created_at", 0),
            session.get("updated_at", 0),
            session.get("screen_seen_at", 0),
            session.get("controller_seen_at", 0),
        )
        if now - touched_at > REMOTE_SESSION_TTL_SECONDS:
            expired.append(remote_id)
    for remote_id in expired:
        del remote_sessions[remote_id]


def _cleanup_p2p_signal_sessions_locked(now):
    expired = []
    for session_id, session in p2p_signal_sessions.items():
        touched_at = max(
            session.get("created_at", 0),
            session.get("updated_at", 0),
            session.get("offer_at", 0),
            session.get("answer_at", 0),
            session.get("host_poll_at", 0),
            session.get("guest_join_at", 0),
            session.get("guest_claim_at", 0),
        )
        if now - touched_at > P2P_SIGNAL_TTL_SECONDS:
            expired.append(session_id)
    for session_id in expired:
        del p2p_signal_sessions[session_id]


def _normalize_sdp(value):
    sdp = str(value or "").strip()
    if not sdp:
        raise P2PSignalError("sdp required")
    if len(sdp) > 20000:
        raise P2PSignalError("sdp too large")
    return sdp


def _initial_remote_state(now):
    return {
        "seq": 0,
        "aim": 0,
        "power": 0,
        "phase": "idle",
        "button": False,
        "cast_seq": 0,
        "cast_power": 0,
        "strike_seq": 0,
        "struggle_active": False,
        "struggle_rod": 0.375,
        "struggle_fish_offset": 0,
        "sensor": "",
        "at": now,
    }


def create_remote_session(now=None):
    now = now or _now()
    with remote_sessions_lock:
        _cleanup_remote_sessions_locked(now)
        remote_id = _generate_remote_id()
        while remote_id in remote_sessions:
            remote_id = _generate_remote_id()
        remote_sessions[remote_id] = {
            "id": remote_id,
            "created_at": now,
            "updated_at": now,
            "screen_seen_at": now,
            "controller_seen_at": 0,
            "state": _initial_remote_state(now),
        }
        return {"remote_id": remote_id}


def create_p2p_signal_session(now=None):
    now = now or _now()
    with p2p_signal_sessions_lock:
        _cleanup_p2p_signal_sessions_locked(now)
        session_id = _generate_p2p_signal_id()
        while session_id in p2p_signal_sessions:
            session_id = _generate_p2p_signal_id()
        host_token = _generate_p2p_secret_token()
        guest_token = _generate_p2p_secret_token()
        p2p_signal_sessions[session_id] = {
            "id": session_id,
            "host_token": host_token,
            "guest_token": guest_token,
            "guest_claim_token": "",
            "created_at": now,
            "updated_at": now,
            "offer_sdp": "",
            "answer_sdp": "",
            "offer_at": 0,
            "answer_at": 0,
            "host_poll_at": 0,
            "guest_join_at": 0,
            "guest_claim_at": 0,
        }
        return {
            "session_id": session_id,
            "host_token": host_token,
            "guest_token": guest_token,
        }


def publish_p2p_offer(payload, now=None):
    now = now or _now()
    session_id = _normalize_p2p_signal_id(payload.get("session_id"))
    if not session_id:
        raise P2PSignalError("session_id required")
    host_token = _normalize_p2p_secret_token(payload.get("host_token"))
    if not host_token:
        raise P2PSignalError("host_token required")
    sdp = _normalize_sdp(payload.get("sdp"))

    with p2p_signal_sessions_lock:
        _cleanup_p2p_signal_sessions_locked(now)
        session = p2p_signal_sessions.get(session_id)
        if not session:
            raise P2PSignalError("p2p session not found")
        if host_token != session.get("host_token"):
            raise P2PSignalError("invalid host token")
        session["offer_sdp"] = sdp
        session["answer_sdp"] = ""
        session["guest_claim_token"] = ""
        session["offer_at"] = now
        session["answer_at"] = 0
        session["guest_join_at"] = 0
        session["guest_claim_at"] = 0
        session["updated_at"] = now
        return {"ok": True, "session_id": session_id}


def fetch_p2p_offer(payload, now=None):
    now = now or _now()
    session_id = _normalize_p2p_signal_id(payload.get("session_id"))
    if not session_id:
        raise P2PSignalError("session_id required")
    guest_token = _normalize_p2p_secret_token(payload.get("guest_token"))
    if not guest_token:
        raise P2PSignalError("guest_token required")
    claim_token = _normalize_p2p_secret_token(payload.get("claim_token"))

    with p2p_signal_sessions_lock:
        _cleanup_p2p_signal_sessions_locked(now)
        session = p2p_signal_sessions.get(session_id)
        if not session:
            raise P2PSignalError("p2p session not found")
        if guest_token != session.get("guest_token"):
            raise P2PSignalError("invalid guest token")
        if session.get("guest_claim_token"):
            if claim_token != session.get("guest_claim_token"):
                raise P2PSignalError("p2p guest already joined")
        elif session.get("offer_sdp"):
            claim_token = _generate_p2p_secret_token()
            session["guest_claim_token"] = claim_token
            session["guest_claim_at"] = now
        session["guest_join_at"] = now
        session["updated_at"] = now
        return {
            "ok": True,
            "session_id": session_id,
            "offer_ready": bool(session.get("offer_sdp")),
            "offer_sdp": session.get("offer_sdp", ""),
            "claim_token": session.get("guest_claim_token", "") if session.get("offer_sdp") else "",
        }


def publish_p2p_answer(payload, now=None):
    now = now or _now()
    session_id = _normalize_p2p_signal_id(payload.get("session_id"))
    if not session_id:
        raise P2PSignalError("session_id required")
    guest_token = _normalize_p2p_secret_token(payload.get("guest_token"))
    if not guest_token:
        raise P2PSignalError("guest_token required")
    claim_token = _normalize_p2p_secret_token(payload.get("claim_token"))
    if not claim_token:
        raise P2PSignalError("claim_token required")
    sdp = _normalize_sdp(payload.get("sdp"))

    with p2p_signal_sessions_lock:
        _cleanup_p2p_signal_sessions_locked(now)
        session = p2p_signal_sessions.get(session_id)
        if not session:
            raise P2PSignalError("p2p session not found")
        if guest_token != session.get("guest_token"):
            raise P2PSignalError("invalid guest token")
        if not session.get("offer_sdp"):
            raise P2PSignalError("offer not ready")
        if claim_token != session.get("guest_claim_token"):
            raise P2PSignalError("invalid guest claim")
        if session.get("answer_sdp"):
            raise P2PSignalError("answer already published")
        session["answer_sdp"] = sdp
        session["answer_at"] = now
        session["updated_at"] = now
        return {"ok": True, "session_id": session_id}


def poll_p2p_answer(payload, now=None):
    now = now or _now()
    session_id = _normalize_p2p_signal_id(payload.get("session_id"))
    if not session_id:
        raise P2PSignalError("session_id required")
    host_token = _normalize_p2p_secret_token(payload.get("host_token"))
    if not host_token:
        raise P2PSignalError("host_token required")

    with p2p_signal_sessions_lock:
        _cleanup_p2p_signal_sessions_locked(now)
        session = p2p_signal_sessions.get(session_id)
        if not session:
            raise P2PSignalError("p2p session not found")
        if host_token != session.get("host_token"):
            raise P2PSignalError("invalid host token")
        session["host_poll_at"] = now
        session["updated_at"] = now
        return {
            "ok": True,
            "session_id": session_id,
            "answer_ready": bool(session.get("answer_sdp")),
            "answer_sdp": session.get("answer_sdp", ""),
        }


def update_remote_input(payload, now=None):
    now = now or _now()
    remote_id = _normalize_remote_id(payload.get("remote_id"))
    if not remote_id:
        raise RemoteError("remote_id required")

    with remote_sessions_lock:
        _cleanup_remote_sessions_locked(now)
        session = remote_sessions.get(remote_id)
        if not session:
            raise RemoteError("remote session not found")

        state = session["state"]
        sensor = str(payload.get("sensor") or "")[:80]
        phase = "charge" if payload.get("phase") == "charge" else "idle"
        state.update(
            {
                "seq": max(_to_int(payload.get("seq"), state.get("seq", 0)), state.get("seq", 0)),
                "aim": _clamp_number(payload.get("aim"), -0.62, 0.62, state.get("aim", 0)),
                "power": _clamp_number(payload.get("power"), 0, 1, state.get("power", 0)),
                "phase": phase,
                "button": bool(payload.get("button")),
                "cast_seq": max(_to_int(payload.get("cast_seq"), state.get("cast_seq", 0)), state.get("cast_seq", 0)),
                "cast_power": _clamp_number(payload.get("cast_power"), 0, 1, state.get("cast_power", 0)),
                "strike_seq": max(_to_int(payload.get("strike_seq"), state.get("strike_seq", 0)), state.get("strike_seq", 0)),
                "struggle_active": bool(payload.get("struggle_active")),
                "struggle_rod": _clamp_number(payload.get("struggle_rod"), 0, 0.75, state.get("struggle_rod", 0.375)),
                "struggle_fish_offset": _clamp_number(
                    payload.get("struggle_fish_offset"),
                    -0.16,
                    0.16,
                    state.get("struggle_fish_offset", 0),
                ),
                "sensor": sensor,
                "at": now,
            }
        )
        session["controller_seen_at"] = now
        session["updated_at"] = now
        return {
            "ok": True,
            "remote_id": remote_id,
            "screen_connected": now - session.get("screen_seen_at", 0) <= REMOTE_CONTROLLER_TIMEOUT_SECONDS,
        }


def poll_remote_input(payload, now=None):
    now = now or _now()
    remote_id = _normalize_remote_id(payload.get("remote_id"))
    if not remote_id:
        raise RemoteError("remote_id required")

    with remote_sessions_lock:
        _cleanup_remote_sessions_locked(now)
        session = remote_sessions.get(remote_id)
        if not session:
            raise RemoteError("remote session not found")
        session["screen_seen_at"] = now
        state = dict(session["state"])
        controller_seen_at = session.get("controller_seen_at", 0)
        controller_age = now - controller_seen_at if controller_seen_at else None
        return {
            "ok": True,
            "remote_id": remote_id,
            "state": state,
            "controller_connected": controller_age is not None and controller_age <= REMOTE_CONTROLLER_TIMEOUT_SECONDS,
            "controller_age": controller_age,
            "server_time": now,
        }


class DemoHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        if self.path.split("?", 1)[0] == "/api/network/info":
            self._handle_network_info()
            return
        super().do_GET()

    def do_POST(self):
        if self.path == "/api/room/create":
            self._handle_create_room()
        elif self.path == "/api/room/join":
            self._handle_join_room()
        elif self.path == "/api/room/rejoin":
            self._handle_rejoin_room()
        elif self.path == "/api/room/sync":
            self._handle_sync()
<<<<<<< HEAD
        elif self.path == "/api/remote/create":
            self._handle_remote_create()
        elif self.path == "/api/remote/input":
            self._handle_remote_input()
        elif self.path == "/api/remote/poll":
            self._handle_remote_poll()
        elif self.path == "/api/p2p/create":
            self._handle_p2p_create()
        elif self.path == "/api/p2p/offer":
            self._handle_p2p_offer()
        elif self.path == "/api/p2p/join":
            self._handle_p2p_join()
        elif self.path == "/api/p2p/answer":
            self._handle_p2p_answer()
        elif self.path == "/api/p2p/poll":
            self._handle_p2p_poll()
        elif self.path == "/api/p2p/client-log":
            self._handle_p2p_client_log()
=======
>>>>>>> d7f7ed0 (first-commit)
        else:
            self.send_error(404, "API not found")

    def _read_json(self):
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length == 0:
            return {}
        try:
            post_data = self.rfile.read(content_length)
            if not post_data:
                return {}
            return json.loads(post_data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def _send_json(self, data):
        self.send_response(200)
        self.send_header("Content-type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _handle_create_room(self):
        self._send_json(create_room())

    def _handle_network_info(self):
        scheme = "https" if isinstance(self.request, ssl.SSLSocket) else "http"
        port = self.server.server_address[1]
        lan_ips = get_lan_ips()
        self._send_json(
            {
                "scheme": scheme,
                "port": port,
                "lan_ips": lan_ips,
                "preferred_url": f"{scheme}://{lan_ips[0]}:{port}/demo.html" if lan_ips else "",
                "lan_urls": [f"{scheme}://{ip}:{port}/demo.html" for ip in lan_ips],
            }
        )

    def _handle_join_room(self):
        try:
            self._send_json(join_room(self._read_json().get("room_id")))
        except RoomError as error:
            self._send_json({"error": str(error)})

    def _handle_rejoin_room(self):
        try:
            payload = self._read_json()
            self._send_json(rejoin_room(payload.get("room_id"), payload.get("player_id")))
        except RoomError as error:
            self._send_json({"error": str(error)})

    def _handle_sync(self):
        try:
            self._send_json(sync_room(self._read_json()))
        except RoomError as error:
            self._send_json({"error": str(error)})

<<<<<<< HEAD
    def _handle_remote_create(self):
        self._send_json(create_remote_session())

    def _handle_remote_input(self):
        try:
            self._send_json(update_remote_input(self._read_json()))
        except RemoteError as error:
            self._send_json({"error": str(error)})

    def _handle_remote_poll(self):
        try:
            self._send_json(poll_remote_input(self._read_json()))
        except RemoteError as error:
            self._send_json({"error": str(error)})

    def _handle_p2p_create(self):
        self._send_json(create_p2p_signal_session())

    def _handle_p2p_offer(self):
        try:
            self._send_json(publish_p2p_offer(self._read_json()))
        except P2PSignalError as error:
            self._send_json({"error": str(error)})

    def _handle_p2p_join(self):
        try:
            self._send_json(fetch_p2p_offer(self._read_json()))
        except P2PSignalError as error:
            self._send_json({"error": str(error)})

    def _handle_p2p_answer(self):
        try:
            self._send_json(publish_p2p_answer(self._read_json()))
        except P2PSignalError as error:
            self._send_json({"error": str(error)})

    def _handle_p2p_poll(self):
        try:
            self._send_json(poll_p2p_answer(self._read_json()))
        except P2PSignalError as error:
            self._send_json({"error": str(error)})

    def _handle_p2p_client_log(self):
        payload = self._read_json()
        stage = str(payload.get("stage") or "")[:60]
        message = str(payload.get("message") or "")[:300]
        session_id = str(payload.get("session_id") or "")[:24]
        user_agent = str(payload.get("user_agent") or self.headers.get("User-Agent") or "")[:200]
        print(
            f"[P2P client] ip={self.client_address[0]} session={session_id} "
            f"stage={stage} message={message} ua={user_agent}"
        )
        self._send_json({"ok": True})

=======
>>>>>>> d7f7ed0 (first-commit)
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Permissions-Policy",
            "accelerometer=(self), gyroscope=(self), magnetometer=(self), camera=(self)",
        )
        super().end_headers()


def find_free_port(host, start_port):
    port = start_port
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError:
                port += 1
                continue
            return port


def get_lan_ips():
    ips = []

    def add_ip(ip):
        if ip.startswith(("127.", "169.254.")):
            return
        if ip not in ips:
            ips.append(ip)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("8.8.8.8", 80))
            add_ip(probe.getsockname()[0])
        except OSError:
            pass

    hostname = socket.gethostname()
    for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
        add_ip(info[4][0])

    return ips


def ensure_certificate(lan_ips):
    alt_names = ["DNS.1 = localhost", "IP.1 = 127.0.0.1"]
    for index, ip in enumerate(lan_ips, start=2):
        alt_names.append(f"IP.{index} = {ip}")
    config_text = "\n".join(
        [
            "[req]",
            "distinguished_name = dn",
            "x509_extensions = v3_req",
            "prompt = no",
            "",
            "[dn]",
            "CN = 3d-gyro-demo.local",
            "",
            "[v3_req]",
            "subjectAltName = @alt_names",
            "",
            "[alt_names]",
            *alt_names,
            "",
        ]
    )

    if (
        CERT_FILE.exists()
        and KEY_FILE.exists()
        and OPENSSL_CONFIG.exists()
        and OPENSSL_CONFIG.read_text(encoding="utf-8") == config_text
    ):
        return

    CERT_DIR.mkdir(exist_ok=True)
    if CERT_FILE.exists():
        CERT_FILE.unlink()
    if KEY_FILE.exists():
        KEY_FILE.unlink()
    OPENSSL_CONFIG.write_text(config_text, encoding="utf-8")

    command = [
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(KEY_FILE),
        "-out",
        str(CERT_FILE),
        "-days",
        "365",
        "-config",
        str(OPENSSL_CONFIG),
    ]

    try:
        subprocess.run(command, check=True, cwd=str(ROOT), stdout=subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise RuntimeError("OpenSSL 未安装，无法生成 HTTPS 证书。可改用 --http 运行。") from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError("本地证书生成失败，请检查 OpenSSL 是否可用。") from error


def build_server(port, use_https, lan_ips):
    server = ThreadingHTTPServer((HOST, port), DemoHandler)
    if use_https:
        ensure_certificate(lan_ips)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile=str(CERT_FILE), keyfile=str(KEY_FILE))
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def main():
    parser = argparse.ArgumentParser(description="Serve the 3D gyro fishing demo.")
    parser.add_argument("--http", action="store_true", help="Use plain HTTP instead of HTTPS.")
    parser.add_argument("--port", type=int, help="Preferred port.")
    args = parser.parse_args()

    use_https = not args.http
    lan_ips = get_lan_ips()
    preferred_port = args.port or (DEFAULT_HTTPS_PORT if use_https else DEFAULT_HTTP_PORT)
    port = find_free_port(HOST, preferred_port)
    scheme = "https" if use_https else "http"

    try:
        server = build_server(port, use_https, lan_ips)
    except RuntimeError as error:
        print(str(error))
        return

    local_url = f"{scheme}://127.0.0.1:{port}/demo.html"
    print(f"Serving demo at {local_url}")
    for ip in lan_ips:
        print(f"Phone URL: {scheme}://{ip}:{port}/demo.html")
    if use_https:
        print("On the phone, accept the local certificate warning before enabling gyroscope.")
    else:
        print("HTTP mode is for desktop fallback; phone gyroscope usually requires HTTPS.")
    webbrowser.open(local_url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
