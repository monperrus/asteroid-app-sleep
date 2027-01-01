# Sleep — overnight sleep/wake recorder for AsteroidOS

Privacy-preserving sleep/wake research prototype (not a medical device, not a
sleep-stage classifier). Movement is the primary signal; heart-rate data can
later help identify likely quiet wakefulness but must not be treated as
clinical-grade data.

## Contents

| File | Purpose |
|---|---|
| `sleep-app.md` | design + usage record (event format, flow, next steps) |
| `collect_sensors.py` | collector: accelerometer (~1 Hz) through `sleep-hal`, or streamed from the sensorfwd socket as a fallback, + one heart-rate reading per 300 s → JSONL and a status file; stops below 10 % battery, after 30 min of activity once you have slept, or a minute after the watch is put on the charger (no Python D-Bus deps) |
| `test_collect_sensors.py` | host tests for the frame parser and timestamp mapping (`python3 -m pytest -q test_collect_sensors.py`) |
| `sleep-recorder.service` | systemd **system** unit (survives launcher death), runs the recorder as root (the files stay ceres's); stops sensorfwd, Wi-Fi, Bluetooth and the always-on display for the night |
| `sleep-recorder-service.sh` | the service's main process (10 h recording, PID file, traps); leaves a compressed copy, `.jsonl.gz`, once the recording has ended |
| `sleep-hal.c`, `sleep-hal`, `build-sleep-hal.sh` | root helper that reads the sensors HAL directly: accelerometer batched in the hub's FIFO and drained every 20 s, heart rate on demand (the binary is built by the script, armv7 hard-float) |
| `sleep.qml` | the **Sleep** app: START/STOP, elapsed time, movement and heart-rate counts, last bpm |
| `qml-run-sleep` | `/usr/bin/qml` with the file access the app needs (status read, command write) |
| `sleep-control.path`, `sleep-control.service`, `sleep-control.sh` | system units + script: the app's command file → `systemctl start/stop sleep-recorder.service` |
| `sleep-recorder.desktop` | launcher tile — "Sleep", `ios-moon-outline` |
| `install-on-watch.sh` | installs all of the above, run as root on the watch |

## Install on the watch

With this directory named `app-sleep`, from the one above it:

```
adb push app-sleep /tmp/app-sleep && adb shell sh /tmp/app-sleep/install-on-watch.sh
```

or over Wi-Fi: `scp -r app-sleep ceres@WATCH:/tmp/`, then on the watch
`echo "" | sudo -S sh /tmp/app-sleep/install-on-watch.sh`. It restarts the
launcher, so the **Sleep** tile appears at once.

Requires `python3-core python3-json` on the watch.

## Data

- JSONL + diagnostic `.log` per night in `/home/ceres/sleep-recordings/`
- PID file `/home/ceres/.local/state/sleep-recorder/recording.pid`
- Stop early: hold STOP in the Sleep app, or `echo "" | sudo -S systemctl stop sleep-recorder.service`
- One JSON object per line; `sleep-app.md` gives the format. The app records, it does not analyse.

Written and tested on a Huawei Watch 2 (`sawfish`).

## License

MIT
