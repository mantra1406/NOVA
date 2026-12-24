import network
import socket
import time
import gc
import os
import json
import binascii
import machine
import select

try:
    import esp
except ImportError:
    esp = None

try:
    import esp32
except ImportError:
    esp32 = None

# ------------ CONFIGURATION ------------

WIFI_NAME = "NOVA"
WIFI_PASSWORD = "CHANGE_ME_WIFI_PASSWORD"  # set your own (min 8 chars)

ADMIN_USERNAME = "admin"  # change before deploying
ADMIN_PASSWORD = "CHANGE_ME_ADMIN_PASSWORD"  # set your own

HOST = "0.0.0.0"
PORT = 80
WWW = "/www"
UPLOAD_DIR = "/uploads"

# SD card module (SPI). Change these pins if you wired it differently.
# Default wiring: CS=GPIO5, SCK=GPIO18, MOSI=GPIO23, MISO=GPIO19.
SD_CS_PIN = 5
SD_SCK_PIN = 18
SD_MOSI_PIN = 23
SD_MISO_PIN = 19
SD_MOUNT = "/sd"
SD_UPLOAD_DIR = "/sd/uploads"

SESSION_TIMEOUT = 30 * 60 * 1000
MAX_UPLOAD_INTERNAL = 64 * 1024
MAX_UPLOAD_SD = 2 * 1024 * 1024

sessions = {}
login_attempts = {}

START_TICKS = time.ticks_ms()
AP = None
RESTART_REQUESTED = False
SD_MOUNTED = False
ACTIVE_UPLOAD_DIR = UPLOAD_DIR
STORAGE_SOURCE = "internal"

# Community chat + multiplayer rooms live in RAM only:
# they vanish on reboot, and chat also expires by age below.
CHAT_MESSAGES = []
CHAT_PRESENCE = {}  # ip -> {name, last} for online list
CHAT_NEXT_ID = 1
CHAT_LAST_POST = {}
CHAT_MAX_MESSAGES = 100
CHAT_TTL_MS = 60 * 60 * 1000
ROOMS = {}
ROOM_TTL_MS = 30 * 60 * 1000
MAX_ROOMS = 8

# Admin-managed Wi-Fi settings + client blocking (persisted).
WIFI_SSID = None
WIFI_PASS = None
ADMIN_USER_CURRENT = None
ADMIN_PASS_CURRENT = None
BLOCKED_IPS = []
SEEN_CLIENTS = {}

MODULES = {
    "arcade": True,
    "ai": True,
    "community": True,
    "network": True,
    "files": True,
    "system": True
}

CONFIG_FILE = "/nova_config.json"


def url_decode(value):
    value = value.replace("+", " ")
    out = ""
    i = 0
    while i < len(value):
        if value[i] == "%" and i + 2 < len(value):
            try:
                out += chr(int(value[i + 1:i + 3], 16))
                i += 3
                continue
            except ValueError:
                pass
        out += value[i]
        i += 1
    return out


def load_config():
    global MODULES, WIFI_SSID, WIFI_PASS, BLOCKED_IPS
    global ADMIN_USER_CURRENT, ADMIN_PASS_CURRENT

    WIFI_SSID = WIFI_NAME
    WIFI_PASS = WIFI_PASSWORD
    ADMIN_USER_CURRENT = ADMIN_USERNAME
    ADMIN_PASS_CURRENT = ADMIN_PASSWORD

    try:
        with open(CONFIG_FILE, "r") as file:
            data = json.load(file)

        saved = data.get("modules", {})

        for name in MODULES:
            if name in saved and isinstance(saved[name], bool):
                MODULES[name] = saved[name]

        wifi = data.get("wifi", {})
        if isinstance(wifi.get("name"), str) and wifi["name"]:
            WIFI_SSID = wifi["name"][:32]
        if isinstance(wifi.get("password"), str) and \
                len(wifi["password"]) >= 8:
            WIFI_PASS = wifi["password"][:63]

        admin = data.get("admin", {})
        if isinstance(admin.get("username"), str) and admin["username"]:
            ADMIN_USER_CURRENT = admin["username"][:32]
        if isinstance(admin.get("password"), str) and \
                len(admin["password"]) >= 6:
            ADMIN_PASS_CURRENT = admin["password"][:63]

        blocked = data.get("blocked_ips", [])
        if isinstance(blocked, list):
            BLOCKED_IPS = [ip for ip in blocked
                           if isinstance(ip, str)][:32]

        print("NOVA configuration loaded")

    except:
        save_config()
        print("Default NOVA configuration created")


def save_config():
    try:
        with open(CONFIG_FILE, "w") as file:
            json.dump({
                "modules": MODULES,
                "wifi": {"name": WIFI_SSID, "password": WIFI_PASS},
                "admin": {"username": ADMIN_USER_CURRENT,
                          "password": ADMIN_PASS_CURRENT},
                "blocked_ips": BLOCKED_IPS
            }, file)

        print("Configuration saved")
        return True

    except Exception as error:
        print("Configuration save error:", error)
        return False


# ------------ INITIALIZATION ------------

def mount_sd_card():
    global SD_MOUNTED, ACTIVE_UPLOAD_DIR, STORAGE_SOURCE

    try:
        import sdcard

        # Pull-up on MISO helps modules without one on the DO line.
        machine.Pin(SD_MISO_PIN, machine.Pin.IN, machine.Pin.PULL_UP)

        spi = machine.SPI(
            2,
            baudrate=8000000,
            polarity=0,
            phase=0,
            sck=machine.Pin(SD_SCK_PIN),
            mosi=machine.Pin(SD_MOSI_PIN),
            miso=machine.Pin(SD_MISO_PIN)
        )
        cs = machine.Pin(SD_CS_PIN, machine.Pin.OUT, value=1)

        # Two attempts at a breadboard-friendly speed: some cards
        # need a second init after power-up before they answer.
        sd = None
        last_error = None
        for attempt in range(2):
            try:
                sd = sdcard.SDCard(spi, cs, baudrate=8000000)
                break
            except Exception as error:
                last_error = error
                time.sleep_ms(250)

        if sd is None:
            raise last_error

        print("SD card answered, sectors:", sd.sectors)
        try:
            os.mount(os.VfsFat(sd), SD_MOUNT)
        except OSError as mount_error:
            # Already mounted (soft reboot in Thonny) is fine only
            # if the mount point is actually readable.
            try:
                os.listdir(SD_MOUNT)
            except OSError:
                raise OSError(
                    "card answered but filesystem mount failed ("
                    + str(mount_error) + ") - format card as FAT32, "
                    "not exFAT/NTFS")

        SD_MOUNTED = True
        ACTIVE_UPLOAD_DIR = SD_UPLOAD_DIR
        STORAGE_SOURCE = "sd"
        print("SD card mounted at", SD_MOUNT)

    except ImportError:
        SD_MOUNTED = False
        ACTIVE_UPLOAD_DIR = UPLOAD_DIR
        STORAGE_SOURCE = "internal"
        print("SD card not mounted: sdcard.py missing on device root")
    except Exception as error:
        SD_MOUNTED = False
        ACTIVE_UPLOAD_DIR = UPLOAD_DIR
        STORAGE_SOURCE = "internal"
        print("SD card not mounted, using internal flash:", error)


def max_upload_size():
    return MAX_UPLOAD_SD if SD_MOUNTED else MAX_UPLOAD_INTERNAL


def make_directories():
    for folder in (ACTIVE_UPLOAD_DIR,):
        try:
            os.mkdir(folder)
        except OSError:
            pass


def start_wifi():
    global AP

    gc.collect()
    print("Free heap before Wi-Fi:", gc.mem_free())
    ap = network.WLAN(network.AP_IF)
    AP = ap
    # Do NOT active(False) first: on soft reboot that deinit
    # path can fail with WiFi Out of Memory (rx buffers).
    if not ap.active():
        ap.active(True)
    try:
        ap.config(max_clients=6)
    except Exception:
        pass

    ap.config(
        essid=WIFI_SSID or WIFI_NAME,
        password=WIFI_PASS or WIFI_PASSWORD,
        authmode=network.AUTH_WPA2_PSK
    )

    while not ap.active():
        time.sleep(0.1)

    print("NOVA Wi-Fi started")
    print("SSID:", WIFI_SSID or WIFI_NAME)
    print("IP:", ap.ifconfig()[0])


# ------------ SYSTEM INFO ------------

def uptime_ms():
    return time.ticks_diff(time.ticks_ms(), START_TICKS)


def storage_info():
    try:
        stats = os.statvfs(SD_MOUNT if SD_MOUNTED else "/")
        block_size = stats[0]
        total = block_size * stats[2]
        free = block_size * stats[3]
        return total, free, total - free
    except Exception:
        return None, None, None


def connected_clients():
    clients = []

    if AP is None:
        return clients

    try:
        stations = AP.status("stations")
    except Exception:
        return clients

    for station in stations or []:
        try:
            mac = ":".join(
                "%02x" % byte for byte in station[0]
            )
            rssi = station[1] if len(station) > 1 else None
        except Exception:
            continue

        clients.append({"mac": mac, "rssi": rssi})

    return clients


def system_info(admin=False):
    gc.collect()

    free_ram = gc.mem_free()

    try:
        alloc_ram = gc.mem_alloc()
    except Exception:
        alloc_ram = None

    storage_total, storage_free, storage_used = storage_info()
    clients = connected_clients()

    info = {
        "device": "ESP32",
        "platform": "MicroPython",
        "wifi": WIFI_SSID or WIFI_NAME,
        "ip": AP.ifconfig()[0] if AP is not None else None,
        "free_ram": free_ram,
        "alloc_ram": alloc_ram,
        "total_ram": (
            free_ram + alloc_ram
            if alloc_ram is not None else None
        ),
        "uptime_ms": uptime_ms(),
        "storage_total": storage_total,
        "storage_free": storage_free,
        "storage_used": storage_used,
        "storage_source": STORAGE_SOURCE,
        "sd_mounted": SD_MOUNTED,
        "max_upload": max_upload_size(),
        "clients": len(clients)
    }

    if admin:
        try:
            info["cpu_freq_mhz"] = machine.freq() // 1000000
        except Exception:
            info["cpu_freq_mhz"] = None

        try:
            info["flash_size"] = (
                esp.flash_size() if esp is not None else None
            )
        except Exception:
            info["flash_size"] = None

        try:
            if esp32 is not None:
                fahrenheit = esp32.raw_temperature()
                info["temperature_c"] = round(
                    (fahrenheit - 32) * 5 / 9, 1
                )
            else:
                info["temperature_c"] = None
        except Exception:
            info["temperature_c"] = None

        info["stations"] = clients

    return info


# ------------ HTTP HELPERS ------------

def send_response(client, status, body, content_type="text/plain",
                  extra_headers=""):
    if isinstance(body, str):
        body = body.encode()

    headers = (
        "HTTP/1.1 " + status + "\r\n"
        "Content-Type: " + content_type + "\r\n"
        "Content-Length: " + str(len(body)) + "\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        + extra_headers + "\r\n"
    )

    client.send(headers.encode())
    client.send(body)


def send_json(client, data, status="200 OK", extra_headers=""):
    send_response(
        client, status, json.dumps(data),
        "application/json", extra_headers
    )


def read_request(client):
    data = b""

    while b"\r\n\r\n" not in data:
        chunk = client.recv(512)
        if not chunk:
            return None

        data += chunk

        if len(data) > 4096:
            return None

    split_at = data.find(b"\r\n\r\n")
    header_data = data[:split_at]
    initial_body = data[split_at + 4:]

    lines = header_data.decode().split("\r\n")
    request_line = lines[0].split()

    if len(request_line) < 2:
        return None

    headers = {}

    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    try:
        content_length = int(headers.get("content-length", "0"))
    except:
        return None

    target = request_line[1]
    query = {}
    if "?" in target:
        for pair in target.split("?", 1)[1].split("&"):
            if "=" in pair:
                key, value = pair.split("=", 1)
                query[key] = url_decode(value)

    return {
        "method": request_line[0],
        "path": target.split("?")[0],
        "query": query,
        "headers": headers,
        "content_length": content_length,
        "initial_body": initial_body
    }


def read_small_body(client, request, limit=4096):
    length = request["content_length"]

    if length > limit:
        return None

    body = request["initial_body"]

    if len(body) > length:
        body = body[:length]

    while len(body) < length:
        chunk = client.recv(min(512, length - len(body)))
        if not chunk:
            return None
        body += chunk

    return body


# ------------ SESSIONS ------------

def create_token():
    try:
        return binascii.hexlify(os.urandom(16)).decode()
    except:
        return str(time.ticks_ms()) + str(os.stat("/")[6])


def get_token(request):
    cookie = request["headers"].get("cookie", "")

    for item in cookie.split(";"):
        item = item.strip()
        if item.startswith("nova_session="):
            return item.split("=", 1)[1]

    return None


def is_authenticated(request):
    token = get_token(request)

    if not token or token not in sessions:
        return False

    if time.ticks_diff(time.ticks_ms(), sessions[token]) > SESSION_TIMEOUT:
        del sessions[token]
        return False

    sessions[token] = time.ticks_ms()
    return True


def clear_session(request):
    token = get_token(request)
    if token in sessions:
        del sessions[token]


# ------------ LOGIN LIMIT ------------

def login_blocked(ip):
    attempt = login_attempts.get(ip)

    if not attempt:
        return False

    count, last_time = attempt

    if count >= 5:
        if time.ticks_diff(time.ticks_ms(), last_time) < 60000:
            return True

        del login_attempts[ip]

    return False


def failed_login(ip):
    attempt = login_attempts.get(ip)

    if not attempt:
        login_attempts[ip] = [1, time.ticks_ms()]
    else:
        attempt[0] += 1
        attempt[1] = time.ticks_ms()


# ------------ FILE HELPERS ------------

def valid_filename(name):
    if not name or len(name) > 64:
        return False

    if name in (".", ".."):
        return False

    allowed = (
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789._-"
    )

    for char in name:
        if char not in allowed:
            return False

    return True


def list_files():
    result = []

    try:
        for name in os.listdir(ACTIVE_UPLOAD_DIR):
            if not valid_filename(name):
                continue

            path = ACTIVE_UPLOAD_DIR + "/" + name

            try:
                info = os.stat(path)
                result.append({
                    "name": name,
                    "size": info[6]
                })
            except:
                pass

    except:
        pass

    return result


PREVIEW_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp",
    "svg": "image/svg+xml", "pdf": "application/pdf",
    "txt": "text/plain", "md": "text/plain", "log": "text/plain",
    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
    "mp4": "video/mp4", "webm": "video/webm"
}


def stream_download(client, name, inline=False):
    if not valid_filename(name):
        send_response(client, "400 Bad Request", "Invalid filename")
        return

    path = ACTIVE_UPLOAD_DIR + "/" + name

    try:
        size = os.stat(path)[6]

        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if inline and ext in PREVIEW_TYPES:
            content_type = PREVIEW_TYPES[ext]
            disposition = "inline"
        else:
            content_type = "application/octet-stream"
            disposition = "attachment"

        headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: " + content_type + "\r\n"
            "Content-Length: " + str(size) + "\r\n"
            "Content-Disposition: " + disposition +
            "; filename=\"" + name + "\"\r\n"
            "Connection: close\r\n\r\n"
        )

        client.send(headers.encode())

        with open(path, "rb") as file:
            while True:
                chunk = file.read(4096)
                if not chunk:
                    break
                client.send(chunk)

    except:
        send_response(client, "404 Not Found", "File not found")


def stream_upload(client, request):
    length = request["content_length"]

    limit = max_upload_size()

    if length <= 0 or length > limit:
        if limit >= 1024 * 1024:
            limit_text = str(limit // (1024 * 1024)) + " MB"
        else:
            limit_text = str(limit // 1024) + " KB"

        send_json(
            client,
            {
                "success": False,
                "message": "File must be between 1 byte and "
                           + limit_text + "."
            },
            "413 Payload Too Large"
        )
        return

    name = request["headers"].get("x-filename", "")

    try:
        name = name.replace("%20", " ")
    except:
        pass

    if not valid_filename(name):
        send_json(
            client,
            {"success": False, "message": "Invalid filename."},
            "400 Bad Request"
        )
        return

    path = ACTIVE_UPLOAD_DIR + "/" + name
    received = 0

    try:
        with open(path, "wb") as file:
            initial = request["initial_body"][:length]

            if initial:
                file.write(initial)
                received += len(initial)

            while received < length:
                chunk = client.recv(min(512, length - received))

                if not chunk:
                    raise OSError("Upload interrupted")

                file.write(chunk)
                received += len(chunk)

        send_json(client, {
            "success": True,
            "message": "File uploaded successfully.",
            "name": name,
            "size": received
        })

    except Exception as error:
        try:
            os.remove(path)
        except:
            pass

        print("Upload error:", error)

        send_json(
            client,
            {"success": False, "message": "Upload failed."},
            "500 Internal Server Error"
        )


# ------------ STATIC FILES ------------

def serve_static(client, filename, content_type):
    try:
        path = WWW + filename
        size = os.stat(path)[6]

        cache = ""
        if filename.endswith(".css") or filename.endswith(".js"):
            cache = "Cache-Control: max-age=600\r\n"
        client.send((
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: " + content_type + "\r\n"
            "Content-Length: " + str(size) + "\r\n"
            + cache +
            "Connection: close\r\n\r\n"
        ).encode())

        with open(path, "rb") as file:
            while True:
                chunk = file.read(4096)
                if not chunk:
                    break
                client.send(chunk)

    except:
        send_response(client, "404 Not Found", "Page not found")


# ------------ ROUTES ------------


# ------------ COMMUNITY CHAT + MULTIPLAYER ------------

def clean_text(value, max_length):
    if not isinstance(value, str):
        return ""
    cleaned = ""
    for char in value.strip():
        if ord(char) >= 32:
            cleaned += char
    return cleaned[:max_length].strip()


def read_json(client, request):
    body = read_small_body(client, request, 2048)
    if not body:
        return None
    try:
        return json.loads(body)
    except:
        return None


def prune_chat():
    now = time.ticks_ms()
    while CHAT_MESSAGES and \
            time.ticks_diff(now, CHAT_MESSAGES[0]["at"]) > CHAT_TTL_MS:
        CHAT_MESSAGES.pop(0)
    while len(CHAT_MESSAGES) > CHAT_MAX_MESSAGES:
        CHAT_MESSAGES.pop(0)


def online_names():
    now = time.ticks_ms()
    expired = [ip for ip, info in CHAT_PRESENCE.items()
               if time.ticks_diff(now, info["last"]) > 60000]
    for ip in expired:
        del CHAT_PRESENCE[ip]
    names = []
    for info in CHAT_PRESENCE.values():
        if info["name"] not in names:
            names.append(info["name"])
    return names


def handle_chat_get(client, request, ip):
    prune_chat()
    name = clean_text(request.get("query", {}).get("name", ""), 20)
    if name:
        CHAT_PRESENCE[ip] = {"name": name, "last": time.ticks_ms()}
    try:
        since = int(request.get("query", {}).get("since", "0"))
    except:
        since = 0
    messages = [
        {"id": m["id"], "name": m["name"], "text": m["text"]}
        for m in CHAT_MESSAGES if m["id"] > since
    ]
    send_json(client, {
        "success": True,
        "messages": messages,
        "latest": CHAT_NEXT_ID - 1,
        "online": online_names()
    })


def handle_chat_post(client, request, ip):
    global CHAT_NEXT_ID

    now = time.ticks_ms()
    last = CHAT_LAST_POST.get(ip)
    if last is not None and time.ticks_diff(now, last) < 1500:
        send_json(client,
                  {"success": False, "message": "Slow down a little."},
                  "429 Too Many Requests")
        return

    data = read_json(client, request)
    if not data:
        send_json(client, {"success": False}, "400 Bad Request")
        return

    name = clean_text(data.get("name"), 20)
    text = clean_text(data.get("text"), 300)
    if not name or not text:
        send_json(client,
                  {"success": False,
                   "message": "Enter your name and a message."},
                  "400 Bad Request")
        return

    CHAT_LAST_POST[ip] = now
    CHAT_PRESENCE[ip] = {"name": name, "last": now}
    CHAT_MESSAGES.append(
        {"id": CHAT_NEXT_ID, "name": name, "text": text, "at": now})
    CHAT_NEXT_ID += 1
    prune_chat()
    send_json(client, {"success": True})


WIN_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6)
)


def prune_rooms():
    now = time.ticks_ms()
    expired = [
        code for code, room in ROOMS.items()
        if time.ticks_diff(now, room["touched"]) > ROOM_TTL_MS
    ]
    for code in expired:
        del ROOMS[code]


def new_room_code():
    for _ in range(20):
        code = str(1000 + (os.urandom(2)[0] * 256 +
                           os.urandom(1)[0]) % 9000)
        if code not in ROOMS:
            return code
    return None


def room_state(room):
    return {
        "success": True,
        "room": room["code"],
        "board": room["board"],
        "turn": room["turn"],
        "winner": room["winner"],
        "players": {"X": room["players"]["X"]["name"],
                    "O": room["players"]["O"]["name"]
                    if room["players"]["O"] else None},
        "scores": room["scores"],
        "round": room["round"]
    }


def check_winner(board):
    for a, b, c in WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    if all(board):
        return "draw"
    return None


def handle_room_create(client, request):
    prune_rooms()
    if len(ROOMS) >= MAX_ROOMS:
        send_json(client,
                  {"success": False,
                   "message": "Too many rooms right now. Try later."},
                  "429 Too Many Requests")
        return
    data = read_json(client, request)
    name = clean_text(data.get("name") if data else None, 20)
    if not name:
        send_json(client,
                  {"success": False, "message": "Enter your name first."},
                  "400 Bad Request")
        return
    code = new_room_code()
    if not code:
        send_json(client, {"success": False}, "500 Internal Server Error")
        return
    token = create_token()
    ROOMS[code] = {
        "code": code,
        "board": [""] * 9,
        "turn": "X",
        "winner": None,
        "players": {"X": {"name": name, "token": token}, "O": None},
        "scores": {"X": 0, "O": 0, "draw": 0},
        "round": 1,
        "starter": "X",
        "touched": time.ticks_ms()
    }
    state = room_state(ROOMS[code])
    state["player"] = "X"
    state["token"] = token
    send_json(client, state)


def handle_room_join(client, request):
    prune_rooms()
    data = read_json(client, request)
    if not data:
        send_json(client, {"success": False}, "400 Bad Request")
        return
    code = clean_text(data.get("room"), 4)
    name = clean_text(data.get("name"), 20)
    room = ROOMS.get(code)
    if not room:
        send_json(client,
                  {"success": False,
                   "message": "Room not found. Check the code."},
                  "404 Not Found")
        return
    if not name:
        send_json(client,
                  {"success": False, "message": "Enter your name first."},
                  "400 Bad Request")
        return
    if room["players"]["O"]:
        send_json(client,
                  {"success": False, "message": "Room is already full."},
                  "409 Conflict")
        return
    token = create_token()
    room["players"]["O"] = {"name": name, "token": token}
    room["touched"] = time.ticks_ms()
    state = room_state(room)
    state["player"] = "O"
    state["token"] = token
    send_json(client, state)


def find_player(room, token):
    for symbol in ("X", "O"):
        player = room["players"][symbol]
        if player and token and player["token"] == token:
            return symbol
    return None


def handle_room_state(client, request):
    prune_rooms()
    code = request.get("query", {}).get("room", "")
    room = ROOMS.get(code)
    if not room:
        send_json(client,
                  {"success": False, "message": "Room expired or not found."},
                  "404 Not Found")
        return
    send_json(client, room_state(room))


def handle_room_move(client, request):
    prune_rooms()
    data = read_json(client, request)
    if not data:
        send_json(client, {"success": False}, "400 Bad Request")
        return
    room = ROOMS.get(clean_text(data.get("room"), 4))
    if not room:
        send_json(client, {"success": False}, "404 Not Found")
        return
    symbol = find_player(room, data.get("token"))
    if not symbol:
        send_json(client, {"success": False}, "403 Forbidden")
        return
    if room["winner"] or not room["players"]["O"]:
        send_json(client,
                  {"success": False, "message": "Game is not running."},
                  "409 Conflict")
        return
    if room["turn"] != symbol:
        send_json(client,
                  {"success": False, "message": "Not your turn."},
                  "409 Conflict")
        return
    try:
        cell = int(data.get("cell"))
    except:
        cell = -1
    if cell < 0 or cell > 8 or room["board"][cell]:
        send_json(client,
                  {"success": False, "message": "Invalid move."},
                  "400 Bad Request")
        return
    room["board"][cell] = symbol
    room["winner"] = check_winner(room["board"])
    if room["winner"]:
        room["scores"][room["winner"]] += 1
    else:
        room["turn"] = "O" if symbol == "X" else "X"
    room["touched"] = time.ticks_ms()
    send_json(client, room_state(room))


def handle_room_rematch(client, request):
    prune_rooms()
    data = read_json(client, request)
    if not data:
        send_json(client, {"success": False}, "400 Bad Request")
        return
    room = ROOMS.get(clean_text(data.get("room"), 4))
    if not room:
        send_json(client, {"success": False}, "404 Not Found")
        return
    if not find_player(room, data.get("token")):
        send_json(client, {"success": False}, "403 Forbidden")
        return
    if not room["winner"]:
        send_json(client,
                  {"success": False, "message": "Finish this round first."},
                  "409 Conflict")
        return
    room["starter"] = "O" if room["starter"] == "X" else "X"
    room["board"] = [""] * 9
    room["winner"] = None
    room["turn"] = room["starter"]
    room["round"] += 1
    room["touched"] = time.ticks_ms()
    send_json(client, room_state(room))


def handle_request(client, request, ip):
    global RESTART_REQUESTED, WIFI_SSID, WIFI_PASS
    global ADMIN_USER_CURRENT, ADMIN_PASS_CURRENT

    method = request["method"]
    path = request["path"]

    SEEN_CLIENTS[ip] = {"last": time.ticks_ms(), "path": path}
    if len(SEEN_CLIENTS) > 32:
        oldest = min(SEEN_CLIENTS,
                     key=lambda k: SEEN_CLIENTS[k]["last"])
        del SEEN_CLIENTS[oldest]

    if ip in BLOCKED_IPS:
        send_response(client, "403 Forbidden",
                      "You have been removed from NOVA by the admin.")
        return

    # Check whether a public module is enabled
    module_paths = {
        "/arcade": "arcade",
        "/arcade/snake": "arcade",
        "/arcade/breakout": "arcade",
        "/arcade/multiplayer": "arcade",
        "/ai": "ai",
        "/community": "community",
        "/network": "network",
        "/files": "files",
        "/system": "system"
    }

    if method == "GET" and path in module_paths:
        module_name = module_paths[path]

        if not MODULES.get(module_name, False):
            send_response(
                client,
                "403 Forbidden",
                "This NOVA module is currently disabled."
            )
            return

    public_pages = {
        "/": ("index.html", "text/html"),
        "/index.html": ("index.html", "text/html"),
        "/arcade": ("arcade.html", "text/html"),
        "/arcade/snake": ("snake.html", "text/html"),
        "/arcade/breakout": ("breakout.html", "text/html"),
        "/arcade/multiplayer": ("multiplayer.html", "text/html"),
        "/ai": ("ai.html", "text/html"),
        "/community": ("community.html", "text/html"),
        "/network": ("network.html", "text/html"),
        "/system": ("system.html", "text/html"),
        "/style.css": ("style.css", "text/css"),
        "/app.js": ("app.js", "application/javascript"),
        "/files": ("files.html", "text/html")
    }

    if method == "GET" and path in public_pages:
        filename, content_type = public_pages[path]
        serve_static(client, "/" + filename, content_type)
        return

    if method == "GET" and path == "/admin":
        serve_static(client, "/admin.html", "text/html")
        return

    # LOGIN
    if method == "POST" and path == "/api/admin/login":
        if login_blocked(ip):
            send_json(
                client,
                {"success": False, "message": "Too many attempts. Wait one minute."},
                "429 Too Many Requests"
            )
            return

        body = read_small_body(client, request)

        if body is None:
            send_json(client, {"success": False}, "400 Bad Request")
            return

        try:
            data = json.loads(body.decode())
            username = data.get("username", "")
            password = data.get("password", "")
        except:
            send_json(client, {"success": False}, "400 Bad Request")
            return

        if username == ADMIN_USER_CURRENT and password == ADMIN_PASS_CURRENT:
            login_attempts.pop(ip, None)
            token = create_token()
            sessions[token] = time.ticks_ms()

            cookie = (
                "Set-Cookie: nova_session=" + token +
                "; Path=/; HttpOnly; SameSite=Strict\r\n"
            )

            send_json(
                client,
                {"success": True},
                "200 OK",
                cookie
            )
        else:
            failed_login(ip)
            send_json(
                client,
                {"success": False, "message": "Incorrect username or password."},
                "401 Unauthorized"
            )

        return

    # SESSION CHECK
    if method == "GET" and path == "/api/admin/me":
        if is_authenticated(request):
            send_json(client, {"authenticated": True})
        else:
            send_json(
                client,
                {"authenticated": False},
                "401 Unauthorized"
            )
        return

    # LOGOUT
    if method == "POST" and path == "/api/admin/logout":
        clear_session(request)
        send_json(
            client,
            {"success": True},
            "200 OK",
            "Set-Cookie: nova_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict\r\n"
        )
        return

    # ADMIN DASHBOARD
    
    if method == "GET" and path == "/api/admin/dashboard":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return

        info = system_info(admin=True)
        info["success"] = True
        send_json(client, info)
        return
    
    # ADMIN WI-FI SETTINGS (applies after restart)
    if method == "POST" and path == "/api/admin/wifi":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return
        data = read_json(client, request)
        if not data:
            send_json(client, {"success": False}, "400 Bad Request")
            return
        name = clean_text(data.get("name"), 32)
        password = data.get("password")
        if not name:
            send_json(client,
                      {"success": False,
                       "message": "Wi-Fi name cannot be empty."},
                      "400 Bad Request")
            return
        if password:
            if not isinstance(password, str) or \
                    not 8 <= len(password) <= 63:
                send_json(client,
                          {"success": False,
                           "message": "Password must be 8-63 characters."},
                          "400 Bad Request")
                return
        old_name, old_pass = WIFI_SSID, WIFI_PASS
        WIFI_SSID = name
        if password:
            WIFI_PASS = password
        if not save_config():
            WIFI_SSID, WIFI_PASS = old_name, old_pass
            send_json(client, {"success": False}, "500 Internal Server Error")
            return
        send_json(client, {
            "success": True,
            "message": "Saved. Restart NOVA to apply the new Wi-Fi settings."
        })
        return

    # ADMIN CLIENT LIST + BLOCK / UNBLOCK
    if method == "GET" and path == "/api/admin/clients":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return
        now = time.ticks_ms()
        clients = []
        for client_ip, seen in SEEN_CLIENTS.items():
            clients.append({
                "ip": client_ip,
                "last_path": seen["path"],
                "seconds_ago": time.ticks_diff(now, seen["last"]) // 1000,
                "blocked": client_ip in BLOCKED_IPS,
                "you": client_ip == ip
            })
        clients.sort(key=lambda c: c["seconds_ago"])
        send_json(client, {
            "success": True,
            "clients": clients,
            "blocked_ips": BLOCKED_IPS,
            "wifi_name": WIFI_SSID or WIFI_NAME
        })
        return

    if method == "POST" and path == "/api/admin/block":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return
        data = read_json(client, request)
        if not data:
            send_json(client, {"success": False}, "400 Bad Request")
            return
        target = clean_text(data.get("ip"), 45)
        block = data.get("blocked")
        if not target or not isinstance(block, bool):
            send_json(client, {"success": False}, "400 Bad Request")
            return
        if block and target == ip:
            send_json(client,
                      {"success": False,
                       "message": "You cannot block your own device."},
                      "400 Bad Request")
            return
        if block and target not in BLOCKED_IPS:
            BLOCKED_IPS.append(target)
        if not block and target in BLOCKED_IPS:
            BLOCKED_IPS.remove(target)
        save_config()
        send_json(client, {
            "success": True,
            "message": ("Blocked " if block else "Unblocked ") + target,
            "blocked_ips": BLOCKED_IPS
        })
        return

    # ADMIN CREDENTIAL CHANGE
    if method == "POST" and path == "/api/admin/credentials":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return
        data = read_json(client, request)
        if not data:
            send_json(client, {"success": False}, "400 Bad Request")
            return
        if data.get("current_password") != ADMIN_PASS_CURRENT:
            send_json(client,
                      {"success": False,
                       "message": "Current password is wrong."},
                      "403 Forbidden")
            return
        new_user = clean_text(data.get("username"), 32)
        new_pass = data.get("password")
        if new_pass and (not isinstance(new_pass, str) or
                         not 6 <= len(new_pass) <= 63):
            send_json(client,
                      {"success": False,
                       "message": "New password must be 6-63 characters."},
                      "400 Bad Request")
            return
        if new_user:
            ADMIN_USER_CURRENT = new_user
        if new_pass:
            ADMIN_PASS_CURRENT = new_pass
        save_config()
        send_json(client, {
            "success": True,
            "message": "Admin login updated. Use it next time you log in."
        })
        return

    # ADMIN CLEAR CHAT
    if method == "POST" and path == "/api/admin/clear-chat":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return
        del CHAT_MESSAGES[:]
        send_json(client, {"success": True, "message": "Chat cleared."})
        return

    # ADMIN MODULE MANAGEMENT - GET
    if method == "GET" and path == "/api/admin/modules":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return

        send_json(client, {
            "success": True,
            "modules": MODULES
        })
        return

    # ADMIN MODULE MANAGEMENT - UPDATE
    if method == "POST" and path == "/api/admin/modules":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return

        body = read_small_body(client, request)

        try:
            data = json.loads(body.decode())
            name = data.get("name")
            enabled = data.get("enabled")

            if name not in MODULES or not isinstance(enabled, bool):
                raise ValueError("Invalid module settings")

            old_value = MODULES[name]
            MODULES[name] = enabled

            if not save_config():
                MODULES[name] = old_value
                raise OSError("Could not save configuration")

            send_json(client, {
                "success": True,
                "message": "Module updated.",
                "modules": MODULES
            })

        except:
            send_json(client, {
                "success": False,
                "message": "Could not update module."
            }, "400 Bad Request")

        return

    # PUBLIC MODULE STATUS
    if method == "GET" and path == "/api/modules":
        send_json(client, {
            "success": True,
            "modules": MODULES
        })
        return
    
        # PROTECT FILE SPACE APIs
    if path == "/api/files" or path.startswith("/download/") or path.startswith("/preview/"):
        if not MODULES.get("files", False):
            send_json(
                client,
                {
                    "success": False,
                    "message": "File Space is disabled."
                },
                "403 Forbidden"
            )
            return
    # COMMUNITY CHAT (RAM only, auto-expires)
    if path == "/api/chat":
        if not MODULES.get("community", False):
            send_json(client,
                      {"success": False, "message": "Community is disabled."},
                      "403 Forbidden")
            return
        if method == "GET":
            handle_chat_get(client, request, ip)
            return
        if method == "POST":
            handle_chat_post(client, request, ip)
            return

    # MULTIPLAYER ROOMS (Tic-Tac-Toe, RAM only)
    if path.startswith("/api/rooms"):
        if not MODULES.get("arcade", False):
            send_json(client,
                      {"success": False, "message": "Arcade is disabled."},
                      "403 Forbidden")
            return
        if method == "POST" and path == "/api/rooms":
            handle_room_create(client, request)
            return
        if method == "POST" and path == "/api/rooms/join":
            handle_room_join(client, request)
            return
        if method == "GET" and path == "/api/rooms/state":
            handle_room_state(client, request)
            return
        if method == "POST" and path == "/api/rooms/move":
            handle_room_move(client, request)
            return
        if method == "POST" and path == "/api/rooms/rematch":
            handle_room_rematch(client, request)
            return

    # PUBLIC FILE LIST
    if method == "GET" and path == "/api/files":
        send_json(client, {
            "success": True,
            "files": list_files(),
            "storage_source": STORAGE_SOURCE
        })
        return

    # PUBLIC FILE DOWNLOAD
    if method == "GET" and path.startswith("/download/"):
        name = path[len("/download/"):]
        stream_download(client, name)
        return

    # PUBLIC FILE PREVIEW (inline, correct content type)
    if method == "GET" and path.startswith("/preview/"):
        name = path[len("/preview/"):]
        stream_download(client, name, inline=True)
        return

    # ADMIN FILE UPLOAD
    if method == "POST" and path == "/api/admin/upload":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return

        stream_upload(client, request)
        return

    # ADMIN FILE DELETE
    if method == "POST" and path == "/api/admin/delete":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return

        body = read_small_body(client, request)

        try:
            data = json.loads(body.decode())
            name = data.get("name", "")

            if not valid_filename(name):
                raise ValueError("Invalid filename")

            os.remove(ACTIVE_UPLOAD_DIR + "/" + name)

            send_json(client, {
                "success": True,
                "message": "File deleted."
            })

        except:
            send_json(
                client,
                {"success": False, "message": "Could not delete file."},
                "400 Bad Request"
            )

        return

    # ADMIN RESTART
    if method == "POST" and path == "/api/admin/restart":
        if not is_authenticated(request):
            send_json(client, {"success": False}, "401 Unauthorized")
            return

        RESTART_REQUESTED = True

        send_json(client, {
            "success": True,
            "message": "NOVA is restarting. Reconnect to the "
                       "NOVA Wi-Fi in a few seconds."
        })
        return

    # SYSTEM STATUS
    if method == "GET" and path == "/api/status":
        send_json(client, system_info())
        return

    send_response(client, "404 Not Found", "Page not found")


# ------------ SERVER ------------

def start_server():
    server = socket.socket()

    try:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except:
        pass

    server.bind((HOST, PORT))
    server.listen(8)

    print("NOVA server running")
    print("Open http://192.168.4.1")

    while True:
        client = None

        try:
            client, address = server.accept()
            client.settimeout(5)

            # Browsers open idle preconnect sockets. If no request
            # bytes arrive quickly, drop it instead of blocking
            # every other user behind an empty connection.
            poller = select.poll()
            poller.register(client, select.POLLIN)
            if not poller.poll(1500):
                client.close()
                client = None
                continue

            request = read_request(client)

            if request:
                handle_request(client, request, address[0])

        except Exception as error:
            print("Request error:", error)

        finally:
            if client:
                try:
                    client.close()
                except:
                    pass

            gc.collect()

            if RESTART_REQUESTED:
                print("Restart requested by administrator")
                time.sleep(1)
                machine.reset()


def main():
    load_config()
    gc.collect()
    start_wifi()
    mount_sd_card()
    make_directories()
    gc.collect()
    start_server()


main()