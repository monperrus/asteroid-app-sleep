# Sleep app: first working step

This is a privacy-preserving sleep/wake research prototype, not a medical
device and not a sleep-stage classifier. Movement is the primary signal;
heart-rate data can later help identify likely quiet wakefulness but must not
be treated as clinical-grade data.

## Step 1: capture an overnight sensor log

By default the recorder reads the sensor hub without sensorfwd.
`sleep-hal` (C, root) opens the Android sensors HAL, asks the accelerometer
for one sample per second delivered at most every 20 s (the BMI160 holds
3000 in its FIFO), and wakes the watch every 20 s with a
`CLOCK_BOOTTIME_ALARM` to flush it, so the watch sleeps between drains. Measured
at 60 s latency: 99 % of seconds kept, with the watch suspended 93 % of the time. The hub hands
samples over in chunks of one latency's worth whatever the flush, so at 60 s
a stop lost up to the last minute; at 20 s it loses a few seconds. Heart rate has no
FIFO: `sleep-hal` switches it on every 300 s, the first 10 s after the first
bpm are dropped (the HAL's status is almost always 0, so it cannot mark the
PPG's warm-up) and the median of the next 15 s is recorded, with the samples
and their statuses (`bpms`, `statuses`). Readings start on a 300 s grid,
rounded up to the next 20 s wake. A reading 9 bpm or more from the median of
the last five is kept and a second one, marked `"recheck": true`, is taken at
once, so that an analysis can drop the first when the second refutes it. The status
cannot do this: most such jumps come with status 3, the best one.
`collect_sensors.py` drives it (`SLEEP_SOURCE=hal`) and writes the same
events as below, the accelerometer converted to sensorfwd's milli-g. sensorfwd
is stopped for the night, since two HAL clients fight over the sensors; if
`sleep-hal` fails to start, delivers nothing in 90 s or dies, the collector
starts sensorfwd and records the rest of the night through it as described
next.

`collect_sensors.py` streams accelerometer samples from sensorfwd's data
socket (`/run/sensord.sock`, requested interval 1 s; the HAL delivers about
every 0.65–1 s) and blocks until sensorfwd sends data. It never polls, so
it never wakes the watch by itself. Heart rate is read once every 300 s: the
HRM is started, and the median of up to 15 s of readings after the PPG's
warm-up is recorded. Movement and
heart rate are separate timestamped JSON Lines events. A movement event has
this shape:

```json
{"type":"movement","observed_at":"2026-01-01T00:00:01.000Z","monotonic_ns":1000062000000,"accelerometer":{"sensor_timestamp":1000000000,"x":980.0,"y":-49.0,"z":110.5}}
```

and a heart-rate event has this shape (`bpm` is `null` while the PPG warms up
or the watch is off the wrist):

```json
{"type":"heart_rate","observed_at":"2026-01-01T00:05:00.000Z","monotonic_ns":1299001000000,"heart_rate":{"sensor_timestamp":1299000000,"bpm":60,"status":1,"samples":1}}
```

Heart rate is sparse for battery, at a cost to staging. Streamed, the HRM
reports every 1-2 s whatever interval is asked (0 and 30 000 ms measured), which wakes the watch every 1-2 s all night. One reading per
300 s (`samples` = readings in the median, 0 with `bpm` `null` when none came
within 90 s) is enough for sleep onset, offset and total sleep, which come from
movement, but says little about heart-rate variability. Published wrist
staging (Walch et al., SLEEP 2019) used bpm at ~0.2 Hz. Continuous heart
rate is still `collect_sensors.py OUT DURATION 1 0`. For a number of whole
nights, write that number to `~/.local/state/sleep-recorder/continuous-hr-nights`:
each recording uses one up, then the 300 s cadence returns. It draws about 54 mA:
the 10 % floor ends it after about 6 h, so it does not last a whole night.

`sensor_timestamp` is `CLOCK_BOOTTIME` in microseconds, which keeps counting
during suspend. `observed_at` is the sample's own time, derived from it, so a
batch delivered late still gets its true time. `monotonic_ns` is when the
collector received the event. The recording length, the heart-rate cycle and
the battery check all run on `CLOCK_BOOTTIME`. When the battery falls below
10 % the collector writes a `{"type":"stopped","reason":"battery_floor",...}`
event and exits. The floor ends the recording, not other drains: the gauge
falls fast near empty, and the watch can go flat minutes later.

Reading the sensors over D-Bus instead does not work well: polling `xyz` once a second
costs about 53 mA against an 8.8 mA wrist baseline, and `heartRate` returns cached values.

Putting the watch on the charger ends the recording after a minute, with a
`{"type":"stopped","reason":"charger"}` event: off the wrist the HRM still
reports a bpm. A recording started on the
charger goes on until the watch has been off it once.

Getting up ends it too, with a `{"type":"stopped","reason":"awake"}` event: 30 min
in which at least 24 are active, the first and the last included. A minute is active when the
acceleration changes by more than 50 milli-g from one sample to the next, on average (sum of the
three axes). This needs a quiet half hour first (3 active minutes at most), so moving about before
falling asleep does not end the night; being up for half an hour in the middle of the night does.

A recording lasts ten hours unless stopped. It writes:

- JSONL data to `/home/ceres/sleep-recordings/sleep-<UTC timestamp>.jsonl`
- the collector's diagnostic output to a matching `.log` file
- its active PID to `/home/ceres/.local/state/sleep-recorder/recording.pid`
- its state for the app to `/home/ceres/.local/state/sleep-recorder/status`,
  at most every 30 s: `running|stopped STARTED UPDATED [REASON]`,
  `movement N`, `heart_rate N LAST_BPM`

The `sleep-recorder.service` system service prevents launcher shutdown from
stopping the recording. Starting an already active service is a no-op. It
stops `sensorfwd` for the recording (and starts it after only if it ran);
it first switches the modem off (LTE and sound, `sleep-modem-off`; not restored after), and
it also turns Wi-Fi, Bluetooth and the always-on display off for the
recording. After it Bluetooth is always on, the others only if they were on before (Bluetooth through
BlueZ, so bluesleep holds no wake lock). From the last sample until all that is done it holds a wake
lock (`sleep-recorder-end`, 60 s at most): without it the watch sleeps through its own shutdown,
and the service ends minutes late, when an alarm wakes the watch.
With continuous heart rate the recorder costs 38-54 mA (AP awake 55-64 % of the time, much of it
suspending and resuming, so batching the accelerometer saves little); with Wi-Fi associated too, 73 mA. It
removes the PID file when the recording ends. Data files are created with owner-only permissions.

## Current user flow

Open **Sleep** in the AsteroidOS launcher before going to bed and touch
START: the button turns amber (STARTING) and the watch buzzes; after about
12 s it turns red (STOP). While recording, the app shows the elapsed time,
the number of movement samples and heart-rate readings and the last bpm,
updated every 30 s. Hold STOP for one second to end the recording; the app
then shows how the last recording ended (stopped, finished, low battery, on the
charger, up).
The app writes `start|stop UNIXTIME` to
`~/.local/state/sleep-recorder/command`; `sleep-control.path` (system) turns
that into `systemctl start|stop sleep-recorder.service`. The display follows
its normal blanking timers and the recording goes on with the app closed.
From a shell:

```sh
echo "" | sudo -S systemctl stop sleep-recorder.service
```

## Retrieving a recording

Recordings stay on the watch (`/home/ceres/sleep-recordings/`) until copied, over USB or Wi-Fi:

```sh
adb pull /home/ceres/sleep-recordings/ .
scp 'ceres@WATCH:sleep-recordings/*.jsonl' .
```

## Next steps

1. Validate movement-derived sleep/wake estimates against a sleep diary.
2. Only then consider a conservative summary (bedtime, wake time, estimated
   total sleep, and awake periods). Do not make medical or sleep-stage claims.
