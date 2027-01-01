"""Host-side tests for the sensorfwd frame parser and timestamp mapping."""

import struct

import collect_sensors as cs


def frame(*records):
    return struct.pack("<I", len(records)) + b"".join(cs.XYZ_RECORD.pack(*r) for r in records)


def test_record_size_matches_sensorfwd():
    # Measured on the watch: 28-byte frame for one sample.
    assert len(frame((1, 0.0, 0.0, 0.0))) == 28


def test_single_and_batched_frames():
    parser = cs.FrameParser()
    out = parser.feed(frame((10, 1.0, 2.0, 3.0)) + frame((20, 4.0, 5.0, 6.0), (30, 7.0, 8.0, 9.0)))
    assert [r[0] for r in out] == [10, 20, 30]
    assert out[2][1:] == (7.0, 8.0, 9.0)


def test_frame_split_across_reads():
    data = frame((10, 1.0, 2.0, 3.0), (20, 4.0, 5.0, 6.0))
    parser = cs.FrameParser()
    assert parser.feed(data[:3]) == []
    assert parser.feed(data[3:17]) == []
    assert [r[0] for r in parser.feed(data[17:])] == [10, 20]
    assert parser.buffer == b""


def test_real_watch_bytes():
    raw = bytes.fromhex("0100000020b70a5600000000506d7444508d5dc22db2d7424ce18200")
    ((ts, x, _y, _z),) = cs.FrameParser().feed(raw)
    assert ts == 0x560AB720
    assert round(x, 1) == 977.7


def test_sample_wall_time_goes_back_by_boottime_delay():
    # sample stamped 2.5 s (boottime) before "now"
    assert cs.sample_wall_time(97_500_000, 1000.0, 100.0) == 997.5


def test_real_watch_heart_rate_bytes():
    raw = bytes.fromhex("01000000f4988b6f00000000010000005e000000")
    ((ts, status, bpm),) = cs.FrameParser(cs.HEART_RATE_RECORD).feed(raw)
    assert (ts, status, bpm) == (0x6F8B98F4, 1, 94)


def test_status_counts_and_publishes(tmp_path, monkeypatch):
    path = tmp_path / "status"
    status = cs.Status(str(path))
    monkeypatch.setattr(cs, "STATUS", status)
    for _ in range(3):
        cs.write_event(_Sink(), "movement", {"accelerometer": {}})
    cs.write_event(_Sink(), "heart_rate", {"heart_rate": {"bpm": None}})
    cs.write_event(_Sink(), "heart_rate", {"heart_rate": {"bpm": 57}})
    status.publish(now=100.0)
    lines = path.read_text().splitlines()
    assert lines[0].split()[0] == "running"
    assert lines[1:] == ["movement 3", "heart_rate 1 57"]
    # Rate-limited while running, but a stop is always written.
    cs.write_event(_Sink(), "movement", {"accelerometer": {}})
    status.publish(now=110.0)
    assert path.read_text().splitlines()[1] == "movement 3"
    status.publish("stopped", "user", now=111.0)
    lines = path.read_text().splitlines()
    assert lines[0].split()[0] == "stopped" and lines[0].split()[3] == "user"
    assert lines[1] == "movement 4"


def test_status_without_a_path_writes_nothing(tmp_path):
    cs.Status("").publish("stopped", "user")
    assert list(tmp_path.iterdir()) == []


class _Sink:
    def write(self, text):
        pass


def test_hal_movement_is_in_sensorfwd_milli_g(tmp_path):
    out = tmp_path / "night.jsonl"
    with open(out, "w") as output:
        assert cs.write_hal_movement(output, "a 5000000000 0 0 9.80665".split())
        assert not cs.write_hal_movement(output, "tick 5000000000".split())
    event = __import__("json").loads(out.read_text())
    assert event["accelerometer"]["sensor_timestamp"] == 5000000
    assert abs(event["accelerometer"]["z"] - 1000.0) < 0.01


def test_hal_heart_rate_drops_warmup_and_takes_the_median(tmp_path, monkeypatch):
    sent = []
    clock = [100.0]
    monkeypatch.setattr(cs, "boottime", lambda: clock[0])
    hr = cs.HalHeartRate(300.0, sent.append)
    out = tmp_path / "night.jsonl"
    with open(out, "w") as output:
        hr.step(output, 100.0)
        assert sent == ["hr 1"]
        first = 101_000_000_000
        for second, bpm in enumerate([120] * 10 + [60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75]):
            hr.receive(output, first + second * 1_000_000_000, bpm, 0)
    assert sent == ["hr 1", "hr 0"]
    event = __import__("json").loads(out.read_text())
    assert event["heart_rate"]["bpm"] == 68 and event["heart_rate"]["samples"] == 16
    assert hr.next_start == 400.0


def test_hal_heart_rate_without_a_reading_writes_null(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "boottime", lambda: 0.0)
    sent = []
    hr = cs.HalHeartRate(300.0, sent.append)
    out = tmp_path / "night.jsonl"
    with open(out, "w") as output:
        hr.step(output, 0.0)
        hr.step(output, cs.HEART_RATE_WINDOW + 1)
    assert sent == ["hr 1", "hr 0"]
    assert __import__("json").loads(out.read_text())["heart_rate"]["bpm"] is None


def test_hal_continuous_heart_rate_records_every_reading_and_restarts(tmp_path, monkeypatch):
    sent = []
    clock = [100.0]
    monkeypatch.setattr(cs, "boottime", lambda: clock[0])
    hr = cs.HalHeartRate(0.0, sent.append)
    out = tmp_path / "night.jsonl"
    with open(out, "w") as output:
        hr.step(output, 100.0)
        for second in range(200):
            clock[0] = 101.0 + second
            hr.receive(output, int(clock[0] * 1e9), 60, 0)
            hr.step(output, clock[0])
        assert sent == ["hr 1"]          # stays on past HEART_RATE_WINDOW
        clock[0] += cs.HEART_RATE_WINDOW + 1
        hr.step(output, clock[0])        # silent: off
        hr.step(output, clock[0])        # and on again
    assert sent == ["hr 1", "hr 0", "hr 1"]
    events = [__import__("json").loads(line)["heart_rate"] for line in out.read_text().splitlines()]
    assert [e["samples"] for e in events] == [1] * 190 + [0]


def charger(tmp_path, monkeypatch, text):
    path = tmp_path / "present"
    path.write_text(text)
    monkeypatch.setattr(cs, "CHARGER_PRESENT", str(path))
    return path


def test_charger_stops_a_night_put_on_the_charger(tmp_path, monkeypatch):
    path = charger(tmp_path, monkeypatch, "0\n")
    watch = cs.ChargerWatch()
    assert not watch.stop(0.0)
    path.write_text("1\n")
    assert not watch.stop(100.0)
    assert not watch.stop(100.0 + cs.CHARGER_CONFIRM - 1)
    assert watch.stop(100.0 + cs.CHARGER_CONFIRM + cs.CHARGER_CHECK_EVERY)


def test_charger_brief_contact_does_not_stop(tmp_path, monkeypatch):
    path = charger(tmp_path, monkeypatch, "0")
    watch = cs.ChargerWatch()
    watch.stop(0.0)
    for start in (100.0, 200.0):
        path.write_text("1")
        assert not watch.stop(start)
        path.write_text("0")
        assert not watch.stop(start + cs.CHARGER_CHECK_EVERY)


def test_recording_started_on_the_charger_goes_on_until_it_was_off_once(tmp_path, monkeypatch):
    path = charger(tmp_path, monkeypatch, "1")
    watch = cs.ChargerWatch()
    assert not any(watch.stop(t) for t in range(0, 3600, 20))
    path.write_text("0")
    assert not watch.stop(4000.0)
    path.write_text("1")
    assert not watch.stop(5000.0)
    assert watch.stop(5000.0 + cs.CHARGER_CONFIRM)


def test_charger_unreadable_never_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "CHARGER_PRESENT", str(tmp_path / "missing"))
    watch = cs.ChargerWatch()
    assert not any(watch.stop(t) for t in range(0, 3600, 20))


def take_readings(tmp_path, monkeypatch, values, period=300.0):
    """Run the reading loop on successive bpm values; returns the start times and the events."""
    clock = [1000.0]
    monkeypatch.setattr(cs, "boottime", lambda: clock[0])
    sent, starts = [], []
    hr = cs.HalHeartRate(period, sent.append)
    out = tmp_path / "night.jsonl"
    with open(out, "w") as output:
        for bpm in values:
            clock[0] = max(clock[0], hr.deadline())
            starts.append(clock[0])
            hr.step(output, clock[0])
            assert sent[-1] == "hr 1"
            while hr.on_since is not None:
                clock[0] += 1.0
                hr.receive(output, int(clock[0] * 1e9), bpm, 3)
            assert sent[-1] == "hr 0"
    events = [__import__("json").loads(line)["heart_rate"] for line in out.read_text().splitlines()]
    return starts, events


def test_readings_start_every_period_whatever_they_take(tmp_path, monkeypatch):
    starts, events = take_readings(tmp_path, monkeypatch, [55] * 5)
    assert starts == [1000.0, 1300.0, 1600.0, 1900.0, 2200.0]
    assert not any("recheck" in e for e in events)
    assert events[0]["bpms"] == [55] * 16 and events[0]["statuses"] == [3] * 16


def test_a_jump_is_kept_and_read_again_at_once_only_once(tmp_path, monkeypatch):
    # An artefact (91, then 55), then a real change (75 twice), then the grid again.
    starts, events = take_readings(tmp_path, monkeypatch, [55, 54, 56, 91, 55, 56, 75, 75, 56])
    assert [e["bpm"] for e in events] == [55, 54, 56, 91, 55, 56, 75, 75, 56]
    assert [i for i, e in enumerate(events) if e.get("recheck")] == [4, 7]
    assert starts[4] - starts[3] < 30 and starts[5] == 2200.0
    assert starts[7] - starts[6] < 30 and starts[8] == 2800.0


def test_no_second_reading_below_the_jump_or_without_history(tmp_path, monkeypatch):
    starts, events = take_readings(tmp_path, monkeypatch, [55, 90, 55, 63, 60])
    assert not any("recheck" in e for e in events)
    assert starts[-1] == 2200.0


def test_a_slow_reading_skips_the_missed_starts(tmp_path, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(cs, "boottime", lambda: clock[0])
    hr = cs.HalHeartRate(30.0, lambda command: None)
    with open(tmp_path / "night.jsonl", "w") as output:
        hr.step(output, 0.0)
        clock[0] = 91.0
        hr.step(output, 91.0)
    assert hr.next_start == 120.0


def test_hal_end_takes_the_wake_lock_before_the_helper_stops(tmp_path, monkeypatch):
    lock, seen, out = tmp_path / "wake_lock", tmp_path / "seen", tmp_path / "night.jsonl"
    helper = tmp_path / "sleep-hal"
    # One sample, then wait for the end of stdin and note what the lock file holds.
    helper.write_text(f'#!/bin/sh\necho "a 1000000000 0 0 9.8"\ncat > /dev/null\ncp {lock} {seen}\n')
    helper.chmod(0o755)
    monkeypatch.setattr(cs, "SLEEP_HAL", str(helper))
    monkeypatch.setattr(cs, "WAKE_LOCK", str(lock))
    assert cs.run_hal(str(out), 0.5, 300.0) == "done"
    name, timeout_ns = seen.read_text().split()
    assert name == "sleep-recorder-end" and 50e9 <= int(timeout_ns) <= 120e9
    assert out.read_text().count("movement") == 1


def test_unwritable_wake_lock_does_not_stop_the_recorder(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "WAKE_LOCK", str(tmp_path / "missing" / "wake_lock"))
    cs.stay_awake_to_the_end()


def feed_minutes(watch, pattern, start=0):
    """One sample per second: True a moving minute, False a still one, None no sample.

    Returns the index of the minute after which the watch says awake, or None."""
    for index, moving in enumerate(pattern):
        if moving is not None:
            for second in range(60):
                x = 200.0 * (second % 2) if moving else 3.0 * (second % 2)
                watch.add((start + index) * 60_000_000 + second * 1_000_000, x, 0.0, 1000.0)
        if watch.awake:
            return index
    return None


def test_half_an_hour_up_after_sleep_stops():
    # The 30th active minute is complete when the next one begins.
    assert feed_minutes(cs.ActivityWatch(), [False] * 60 + [True] * 40) == 60 + cs.AWAKE_WINDOW


def test_shorter_activity_does_not_stop():
    night = [False] * 60 + [True] * (cs.AWAKE_WINDOW - 1) + [False] * 60
    assert feed_minutes(cs.ActivityWatch(), night) is None


def test_moving_before_sleep_does_not_stop():
    assert feed_minutes(cs.ActivityWatch(), [True] * 120 + [False] * 120) is None


def test_a_few_still_minutes_while_up_still_stop():
    up = ([True] * 5 + [False]) * 10
    assert feed_minutes(cs.ActivityWatch(), [False] * 60 + up) is not None
    half = [True, False] * 60
    assert feed_minutes(cs.ActivityWatch(), [False] * 60 + half) is None


def test_a_gap_is_neither_sleep_nor_activity():
    assert feed_minutes(cs.ActivityWatch(), [None] * 60 + [True] * 60) is None
    assert feed_minutes(cs.ActivityWatch(), [False] * 20 + [None] * 40 + [True] * 60) is None
    assert feed_minutes(cs.ActivityWatch(), [False] * 60 + [None] * 40 + [True] * 29) is None


def test_hal_recording_ends_when_up(tmp_path, monkeypatch):
    # A fake sleep-hal prints 60 still then 40 moving minutes, 1 sample per second (m/s^2).
    helper = tmp_path / "hal"
    helper.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "for s in range(6000):\n"
        "    a = (2.0 if s >= 3600 else 0.02) * (s % 2)\n"
        "    print('a', s * 10**9, a, 0.0, 9.8)\n"
        "sys.stdout.flush()\n"
        "sys.stdin.read()\n"
    )
    helper.chmod(0o755)
    monkeypatch.setattr(cs, "SLEEP_HAL", str(helper))
    monkeypatch.setattr(cs, "WAKE_LOCK", str(tmp_path / "lock"))
    monkeypatch.setattr(cs, "CHARGER_PRESENT", str(tmp_path / "missing"))
    monkeypatch.setattr(cs, "battery_capacity", lambda: None)
    out = tmp_path / "night.jsonl"
    assert cs.run_hal(str(out), 60.0, 300.0) == "awake"
    assert '"type":"stopped"' in out.read_text() and '"reason":"awake"' in out.read_text()
