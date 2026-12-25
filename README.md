# NOVA

![NOVA](docs/thumbnail.jpg)

A standalone offline web platform running on a single ESP32
(MicroPython). The ESP32 creates its own WPA2 Wi-Fi access point
and serves the whole website itself at `http://192.168.4.1` — no
internet, cloud or laptop needed. Up to 6 devices can join and
use it at the same time.

**[Watch the 57-second demo video](docs/demo.mp4)**

Developed by **Mantra Raj Shrivastava**.

## Modules

- **Arcade** (`/arcade`) — Snake, Breakout, and multiplayer
  Tic-Tac-Toe with 4-digit room codes. Games run in the player's
  browser, so the ESP32 stays responsive for everyone else.
- **Community** (`/community`) — open chat with online-users
  list; RAM-only, messages expire after 1 hour, clears on reboot.
- **AI Lab** (`/ai`) — offline rule-based assistant (help, maths,
  unit conversion, tools) running entirely in the browser.
- **File Space** (`/files`) — 32GB SD-card storage with live
  search, sort, in-page preview (images/PDF/text/audio/video)
  and downloads; internal-flash fallback without a card.
- **Network** (`/network`) — SSID, address, connected devices,
  uptime and join instructions.
- **System Monitor** (`/system`) — live RAM, uptime, clients,
  Wi-Fi/IP and storage.
- **Admin** (`/admin`) — module toggles, Wi-Fi name/password
  change, connected-user block/unblock, admin credential change,
  chat clearing and remote restart. Settings persist in
  `/nova_config.json`.

## Hardware

- ESP32 dev board (MicroPython v1.29)
- SPI MicroSD module: CS GPIO5, SCK GPIO18, MOSI GPIO23,
  MISO GPIO19; module VCC on **VIN** (5V), common GND
- SD card must be **MBR + FAT32** (GPT will not mount in
  MicroPython)

## Setup

1. Set your own `WIFI_PASSWORD`, `ADMIN_USERNAME` and
   `ADMIN_PASSWORD` in `main.py` (placeholders in this repo).
2. Upload `main.py`, `sdcard.py` and the `www/` folder to the
   device (Thonny or `mpremote`).
3. For best stability precompile `main.py` to bytecode with
   `mpy-cross` and load it from a tiny `main.py` — parsing a
   large source file at boot can starve Wi-Fi of memory
   (`WiFi Out of Memory`).
4. Restart, join the **NOVA** Wi-Fi, open `http://192.168.4.1`.

## Notes

- HTTP only (no TLS on this class of device setup).
- Single-threaded server: requests queue; idle browser
  preconnect sockets are dropped after 1.5s so they cannot
  block other users.
- Chat and game rooms are RAM-only by design.
