# NOVA 2.0

A standalone local web platform running on an ESP32 (MicroPython).
The ESP32 creates its own WPA2 Wi-Fi access point and serves the
whole website itself at `http://192.168.4.1` — no internet, cloud
or laptop needed in normal operation.

**Your universe. Your rules.**

## Modules

- **Home / module hub** — landing page linking every module, with
  admin-controlled on/off toggles that persist across restarts and
  are enforced by the backend (disabled module = HTTP 403).
- **Admin** — login with session cookie, 30-minute inactivity
  timeout, lockout after 5 failed attempts, module toggles,
  device status, and a remote Restart ESP32 action.
- **File Space** — public file list/download; admin-only
  upload/delete with streamed transfers.
- **System Monitor** (`/system`) — live free RAM, uptime,
  connected clients, Wi-Fi/IP and storage, refreshed every
  5 seconds.
- **NOVA Arcade** (`/arcade`) — Snake (`/arcade/snake`) and
  Breakout (`/arcade/breakout`). Both run entirely in the
  player's browser, so the ESP32 does no work during gameplay
  and other pages stay responsive.
- **SD card storage** — an optional SPI MicroSD module (32GB
  tested size) mounts at `/sd`; File Space then stores in
  `/sd/uploads` with a 2 MB per-file limit. Without a card,
  NOVA falls back to internal flash with a 64 KB limit.
- **Community chat** (`/community`) — open chat with a name
  entered beforehand; messages expire after 1 hour, only the
  latest 50 are kept, and all chat clears on reboot (RAM only).
- **Multiplayer Tic-Tac-Toe** (`/arcade/multiplayer`) — create
  a room, share the 4-digit code, play head-to-head with
  scores and rematches. Rooms auto-delete after 30 min idle.
- **AI Lab / Network** — placeholder modules.

## Hardware

- ESP32 DevKit (ESP-WROOM-32) running MicroPython
- Optional MicroSD SPI module, wired to the standard VSPI pins:

  | SD module | ESP32 |
  |-----------|-------|
  | VCC | 3V3 (bare slot) or VIN (module with regulator) |
  | GND | GND |
  | CS | GPIO 5 |
  | SCK / CLK | GPIO 18 |
  | MISO / DO | GPIO 19 |
  | MOSI / DI | GPIO 23 |

  Format the card **FAT32** (exFAT/NTFS will not mount).

## Setup

1. **Set your own credentials first.** In `main.py`, change
   `WIFI_PASSWORD`, `ADMIN_USERNAME` and `ADMIN_PASSWORD`
   (the values in this repo are placeholders).
2. Upload to the ESP32 root with Thonny (or any MicroPython tool):
   `main.py` and `sdcard.py`.
3. Upload the contents of `www/` into `/www` on the device.
4. Restart the board, join the `NOVA` Wi-Fi network, and open
   `http://192.168.4.1`.

## Layout

```
main.py      MicroPython server: AP, routes, auth, modules, files
sdcard.py    MicroPython SPI SD-card driver (MIT, MicroPython project)
www/         Frontend pages served by the ESP32
```

## Notes / limitations

- HTTP only (no TLS on the ESP32 AP).
- Single-threaded server: one request at a time; large transfers
  can briefly delay other visitors. Games avoid this by running
  fully client-side.
- Sessions live in RAM and reset on reboot; module toggles
  persist in `/nova_config.json`.

Developed by JOYSAD.
