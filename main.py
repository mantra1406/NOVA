import network
import socket
import time
import gc
import os
import json
import binascii
import machine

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

MODULES = {
    "arcade": True,
    "ai": True,
    "community": True,
    "network": True,
    "files": True,
    "system": True
}

CONFIG_FILE = "/nova_config.json"


def load_config():
    global MODULES

    try:
        with open(CONFIG_FILE, "r") as file:
            data = json.load(file)

        saved = data.get("modules", {})

        for name in MODULES:
            if name in saved and isinstance(saved[name], bool):
                MODULES[name] = saved[name]

        print("NOVA configuration loaded")

    except:
        save_config()
        print("Default NOVA configuration created")


def save_config():
    try:
        with open(CONFIG_FILE, "w") as file:
            json.dump({"modules": MODULES}, file)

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
            baudrate=1000000,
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
                sd = sdcard.SDCard(spi, cs, baudrate=1000000)
                break
            except Exception as error:
                last_error = error
                time.sleep_ms(250)

        if sd is None:
            raise last_error

        try:
            os.mount(os.VfsFat(sd), SD_MOUNT)
        except OSError:
            # Already mounted (soft reboot in Thonny) is fine if
            # the mount point is actually readable.
            os.listdir(SD_MOUNT)

        SD_MOUNTED = True
        ACTIVE_UPLOAD_DIR = SD_UPLOAD_DIR
        STORAGE_SOURCE = "sd"
        print("SD card mounted at", SD_MOUNT)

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

    ap = network.WLAN(network.AP_IF)
    AP = ap
    ap.active(False)
    time.sleep(1)
    ap.active(True)
    ap.config(
        essid=WIFI_NAME,
        password=WIFI_PASSWORD,
        authmode=network.AUTH_WPA2_PSK
    )

    while not ap.active():
        time.sleep(0.1)

    print("NOVA Wi-Fi started")
    print("SSID:", WIFI_NAME)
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
        "wifi": WIFI_NAME,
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

    return {
        "method": request_line[0],
        "path": request_line[1].split("?")[0],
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


def stream_download(client, name):
    if not valid_filename(name):
        send_response(client, "400 Bad Request", "Invalid filename")
        return

    path = ACTIVE_UPLOAD_DIR + "/" + name

    try:
        size = os.stat(path)[6]

        headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: application/octet-stream\r\n"
            "Content-Length: " + str(size) + "\r\n"
            "Content-Disposition: attachment; filename=\"" + name + "\"\r\n"
            "Connection: close\r\n\r\n"
        )

        client.send(headers.encode())

        with open(path, "rb") as file:
            while True:
                chunk = file.read(512)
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

        client.send((
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: " + content_type + "\r\n"
            "Content-Length: " + str(size) + "\r\n"
            "Connection: close\r\n\r\n"
        ).encode())

        with open(path, "rb") as file:
            while True:
                chunk = file.read(512)
                if not chunk:
                    break
                client.send(chunk)

    except:
        send_response(client, "404 Not Found", "Page not found")


# ------------ ROUTES ------------

def handle_request(client, request, ip):
    global RESTART_REQUESTED

    method = request["method"]
    path = request["path"]
    
    # Check whether a public module is enabled
    module_paths = {
        "/arcade": "arcade",
        "/arcade/snake": "arcade",
        "/arcade/breakout": "arcade",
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
        "/ai": ("module.html", "text/html"),
        "/community": ("module.html", "text/html"),
        "/network": ("module.html", "text/html"),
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

        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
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
    if path == "/api/files" or path.startswith("/download/"):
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
    # PUBLIC FILE LIST
    if method == "GET" and path == "/api/files":
        send_json(client, {
            "success": True,
            "files": list_files()
        })
        return

    # PUBLIC FILE DOWNLOAD
    if method == "GET" and path.startswith("/download/"):
        name = path[len("/download/"):]
        stream_download(client, name)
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
    server.listen(3)

    print("NOVA server running")
    print("Open http://192.168.4.1")

    while True:
        client = None

        try:
            client, address = server.accept()
            client.settimeout(10)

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
    mount_sd_card()
    make_directories()
    load_config()
    start_wifi()
    start_server()


main()