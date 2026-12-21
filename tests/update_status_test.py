import glob
import os
from time import time

import pytest

from pt_miniscreen import update_status
from pt_miniscreen.update_status import (
    DOWNLOADING,
    INSTALLING,
    PLANNING,
    UPDATING,
    History,
    InstallEstimate,
    UpdateStatus,
    UURun,
    package_history,
    planning_percent,
    update_source,
)

T0 = 1_700_000_000.0


def test_is_updating_follows_the_update_monitor_hold_file(mocker, tmp_path):
    hold_file = tmp_path / "reboot-guard.conf"
    mocker.patch.object(update_status, "UPDATE_HOLD_FILE", str(hold_file))
    assert not update_status.is_updating()

    hold_file.write_text("[Unit]\nRefuseManualStart=yes\n")
    assert update_status.is_updating()


@pytest.mark.parametrize(
    "status, text",
    [
        (UpdateStatus(DOWNLOADING, 42), "Downloading 42%"),
        (UpdateStatus(PLANNING), "Preparing..."),
        (UpdateStatus(INSTALLING, 7), "Installing 7%"),
        (UpdateStatus(UPDATING), "Updating..."),
        (UpdateStatus(UPDATING, source="USB drive"), "via USB drive..."),
    ],
)
def test_short_text(status, text):
    assert status.busy
    assert status.short_text == text


def _uu_line(seconds, message):
    from datetime import datetime

    stamp = datetime.fromtimestamp(T0 + seconds).strftime("%Y-%m-%d %H:%M:%S")
    return f"{stamp},000 {message}"


def _run(entries):
    return UURun(start=T0, lines=[_uu_line(s, m) for s, m in entries])


def test_planning_counts_through_the_checks_then_waits_for_the_gap():
    checks = [(i, f"DEBUG Checking: pkg{i}") for i in range(10)]
    run = _run([(0, "INFO Starting unattended upgrades script")] + checks[:5])
    assert planning_percent(run, 10, T0 + 5) == 18

    run = _run([(0, "INFO Starting unattended upgrades script")] + checks)
    halfway_through_gap = T0 + 9 + 0.65 * 9 / 2
    assert 47 <= planning_percent(run, 10, halfway_through_gap) <= 48


def test_planning_with_confold_is_the_checks_then_a_gap():
    checks = [(i, f"DEBUG Checking: pkg{i}") for i in range(10)]
    start = [(0, "INFO Starting unattended upgrades script")]

    # 6 of 10 checks in 5 s projects 8.3 s of checking and an 8 s gap
    run = _run(start + checks[:6])
    assert planning_percent(run, 10, T0 + 5, confold=True) == 30

    run = _run(start + checks)
    assert planning_percent(run, 10, T0 + 13, confold=True) == 74
    assert planning_percent(run, 10, T0 + 60, confold=True) == 99


def test_planning_has_no_percent_until_it_knows_how_many_to_check():
    run = _run([(0, "INFO Starting"), (1, "DEBUG Checking: a")])
    assert planning_percent(run, None, T0 + 2) is None
    # a long pause means that pass is over, so the count is known
    assert planning_percent(run, None, T0 + 20) == 60


def _dpkg(seconds, kind, package, state=None):
    state = state or kind
    return (T0 + seconds, kind, package, state)


SLOW_RUN = [
    _dpkg(0, "startup", "", "startup"),
    _dpkg(0, "upgrade", "slow"),
    _dpkg(1, "status", "slow", "unpacked"),
    _dpkg(2, "upgrade", "quick"),
    _dpkg(3, "status", "quick", "unpacked"),
    _dpkg(3, "startup", "", "startup"),
    _dpkg(3, "configure", "slow"),
    _dpkg(30, "status", "slow", "installed"),
    _dpkg(30, "configure", "quick"),
    _dpkg(31, "status", "quick", "installed"),
]


def test_history_times_each_phase_of_each_package():
    history = package_history(SLOW_RUN)
    assert history.seconds["slow"]["configure"] == 27
    assert history.seconds["quick"]["configure"] == 1


def test_install_percent_weights_packages_by_how_long_they_took_before():
    history = package_history(SLOW_RUN)
    estimate = InstallEstimate(["slow", "quick"], history)
    # same run again, shifted later
    later = [(t + 100, k, p, s) for t, k, p, s in SLOW_RUN]

    # unpacks done: little of the time, half the steps
    assert estimate.percent(later[:6], T0 + 103) < 25
    # halfway through the slow configure
    halfway = estimate.percent(later[:7], T0 + 116.5)
    assert 40 <= halfway <= 60
    assert estimate.percent(later[:8], T0 + 130) >= 90


def test_install_percent_moves_with_each_package_when_steps_run_over():
    # history says unpacking is the work, but configuring is what takes long now
    history = History(
        {p: {"unpack": 2.0, "configure": 0.0, "trigger": 0.0} for p in "abc"}, {}
    )
    estimate = InstallEstimate(list("abc"), history)
    lines = [_dpkg(i, "status", p, "unpacked") for i, p in enumerate("abc")]
    unpacked = estimate.percent(lines, T0 + 3)
    assert unpacked < 90
    lines += [_dpkg(3, "configure", "a"), _dpkg(10, "status", "a", "installed")]
    assert estimate.percent(lines, T0 + 10) > unpacked


def test_install_percent_never_reaches_100_while_running():
    estimate = InstallEstimate(["quick"], History({}, {}))
    lines = [_dpkg(0, "configure", "quick"), _dpkg(1, "status", "quick", "installed")]
    assert estimate.percent(lines, T0 + 2) == 99


@pytest.fixture
def device(mocker, tmp_path):
    """The files and processes an update leaves, on a fake device."""
    from datetime import datetime

    paths = {
        "UPDATE_HOLD_FILE": tmp_path / "reboot-guard.conf",
        "UU_LOG": tmp_path / "unattended-upgrades.log",
        "UU_PROGRESS_FILE": tmp_path / "unattended-upgrades.progress",
        "DPKG_LOG": tmp_path / "dpkg.log",
        "REBOOT_REQUIRED_FILE": tmp_path / "reboot-required",
        "ARCHIVES_DIR": tmp_path / "archives",
    }
    for name, path in paths.items():
        mocker.patch.object(update_status, name, str(path))
    mocker.patch.object(update_status, "DPKG_LOGS", str(tmp_path / "dpkg.log*"))
    (tmp_path / "archives" / "partial").mkdir(parents=True)
    update_status._uu_cache.update({"key": None, "run": None})

    class Device:
        start = time() - 100
        processes = []

        def stamp(self, seconds, fmt="%Y-%m-%d %H:%M:%S"):
            return datetime.fromtimestamp(self.start + seconds).strftime(fmt)

        def uu(self, seconds, message):
            with open(paths["UU_LOG"], "a") as f:
                f.write(f"{self.stamp(seconds)},000 {message}\n")
            update_status._uu_cache.update({"key": None})

        def dpkg(self, seconds, line):
            with open(paths["DPKG_LOG"], "a") as f:
                f.write(f"{self.stamp(seconds)} {line}\n")

        def touch(self, name, seconds):
            paths[name].touch()
            os.utime(paths[name], (self.start + seconds, self.start + seconds))

    device = Device()
    device.source = None
    mocker.patch.object(
        update_status, "update_source", side_effect=lambda: device.source
    )
    mocker.patch.object(
        update_status, "_processes", side_effect=lambda: device.processes
    )
    mocker.patch.object(update_status, "count_upgradable", return_value=10)
    mocker.patch.object(update_status, "download_total", return_value=1000.0)
    mocker.patch.object(update_status, "uses_confold", return_value=False)
    device.paths = paths
    return device


def test_tracker_follows_an_update_from_download_to_complete(device):
    tracker = update_status.UpdateTracker()
    assert tracker.poll() == UpdateStatus()

    device.processes = [
        (device.start, ["/usr/bin/apt-get", "-y", "-d", "dist-upgrade"])
    ]
    (device.paths["ARCHIVES_DIR"] / "partial" / "a.deb").write_bytes(b"x" * 420)
    assert tracker.poll() == UpdateStatus(DOWNLOADING, 42)

    device.processes = [
        (device.start + 10, ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"])
    ]
    device.touch("UPDATE_HOLD_FILE", 12)
    device.uu(10, "INFO Starting unattended upgrades script")
    for i in range(5):
        device.uu(11 + i, f"DEBUG Checking: pkg{i}")
    planning = tracker.poll(now=device.start + 16)
    assert planning.phase == PLANNING and planning.percent == 18

    device.uu(30, "INFO Packages that will be upgraded: tool linux-image-rpi-v8")
    device.touch("UU_PROGRESS_FILE", 31)
    device.dpkg(31, "startup archives unpack")
    device.dpkg(31, "upgrade tool:arm64 1 2")
    device.dpkg(32, "status unpacked tool:arm64 2")
    assert tracker.poll(now=device.start + 33).phase == INSTALLING

    # the kernel, and the initramfs rebuild still to come, outweigh the rest
    device.dpkg(40, "configure linux-image-rpi-v8:arm64 2 2")
    installing = tracker.poll(now=device.start + 55)
    assert installing.phase == INSTALLING and 5 < installing.percent < 50

    device.dpkg(70, "status installed linux-image-rpi-v8:arm64 2")
    device.uu(71, "INFO All upgrades installed")
    device.processes = []
    device.paths["UPDATE_HOLD_FILE"].unlink()
    complete = tracker.poll(now=device.start + 72)
    assert complete.phase == update_status.COMPLETE
    assert complete.restart_required
    assert complete.run_id == pytest.approx(device.start + 10, abs=1)

    # long after, there is nothing left to say
    assert tracker.poll(now=device.start + 72 + 600) == UpdateStatus()


def test_tracker_says_updating_when_it_cannot_tell_more(device):
    tracker = update_status.UpdateTracker()
    device.touch("UPDATE_HOLD_FILE", 0)
    device.processes = [(device.start, ["/usr/bin/dpkg", "--configure", "-a"])]
    assert tracker.poll() == UpdateStatus(UPDATING)


def test_tracker_names_what_started_the_update(device):
    tracker = update_status.UpdateTracker()
    device.touch("UPDATE_HOLD_FILE", 0)
    device.processes = [(device.start, ["/usr/bin/apt-get", "dist-upgrade", "-y"])]
    device.source = "web portal"
    assert tracker.poll() == UpdateStatus(UPDATING, source="web portal")


def _fake_proc(mocker, tmp_path, processes):
    for pid, parent, argv in processes:
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "cmdline").write_bytes(
            b"\0".join(a.encode() for a in argv) + b"\0"
        )
        fields = ["S", str(parent)] + ["0"] * 48
        (tmp_path / str(pid) / "stat").write_text(f"{pid} (a b) " + " ".join(fields))
    mocker.patch.object(update_status, "PROC_DIR", str(tmp_path))


@pytest.mark.parametrize(
    "starter, source",
    [
        (["/usr/bin/python3", "/usr/bin/pt-usb-setup", "--skip-dialog"], "USB drive"),
        (["/usr/bin/python3", "/usr/bin/pt-os-web-portal"], "web portal"),
        (["sshd: pi@pts/0"], "Terminal"),
        (["lxterminal"], "Terminal"),
        (["/usr/bin/python3", "/usr/bin/unattended-upgrade"], None),
    ],
)
def test_update_source_walks_up_from_apt(mocker, tmp_path, starter, source):
    _fake_proc(
        mocker,
        tmp_path,
        [
            (1, 0, ["/sbin/init"]),
            (50, 1, starter),
            (60, 50, ["-bash"]),
            (70, 60, ["sudo", "apt-get", "dist-upgrade"]),
            (80, 70, ["/usr/bin/apt-get", "dist-upgrade"]),
            (90, 80, ["/usr/bin/dpkg", "--status-fd", "23", "--configure"]),
        ],
    )
    assert update_source() == source


def test_update_source_without_apt_is_unknown(mocker, tmp_path):
    _fake_proc(mocker, tmp_path, [(1, 0, ["/sbin/init"]), (50, 1, ["sshd: pi@pts/0"])])
    assert update_source() is None


def test_tracker_ignores_a_pass_that_found_nothing_to_install(device):
    tracker = update_status.UpdateTracker()
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(1, "INFO No packages found that can be upgraded unattended")
    assert tracker.poll() == UpdateStatus()


def test_tracker_shows_no_completion_after_a_failed_install(device):
    tracker = update_status.UpdateTracker()
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(5, "INFO Packages that will be upgraded: tool")
    device.touch("UU_PROGRESS_FILE", 6)
    device.uu(9, "ERROR Installing the upgrades failed!")
    assert tracker.poll(now=device.start + 10) == UpdateStatus()


def test_tracker_shows_preparing_once_the_run_logs_its_start(device):
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start, ["/usr/bin/python3", "/usr/bin/unattended-upgrade"])
    ]
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(1, "DEBUG Checking: pkg0")
    assert tracker.poll(now=device.start + 2).phase == PLANNING


def test_tracker_shows_installing_once_planned(device):
    # apt checks the downloaded packages before dpkg starts
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start, ["/usr/bin/python3", "/usr/bin/unattended-upgrade"])
    ]
    device.touch("UPDATE_HOLD_FILE", 5)
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(1, "DEBUG Checking: tool")
    device.uu(20, "INFO Packages that will be upgraded: tool")
    assert tracker.poll(now=device.start + 25) == UpdateStatus(INSTALLING, 0)


def test_tracker_keeps_the_step_through_the_gap_before_preparing(device):
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start, ["/usr/bin/apt-get", "-y", "-d", "dist-upgrade"])
    ]
    (device.paths["ARCHIVES_DIR"] / "partial" / "a.deb").write_bytes(b"x" * 990)
    assert tracker.poll(now=device.start + 60) == UpdateStatus(DOWNLOADING, 99)

    # apt's daily script runs a few seconds before unattended-upgrade starts
    daily = (
        device.start + 61,
        ["/bin/sh", "/usr/lib/apt/apt.systemd.daily", "install"],
    )
    device.processes = [daily]
    assert tracker.poll(now=device.start + 70) == UpdateStatus(DOWNLOADING, 99)

    # with nothing running, only briefly
    device.processes = []
    assert tracker.poll(now=device.start + 72).phase == DOWNLOADING
    assert tracker.poll(now=device.start + 80) == UpdateStatus()


def test_processes_lists_only_update_processes(mocker, tmp_path):
    def add(pid, argv, start_ticks=500):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "cmdline").write_bytes(
            b"\0".join(a.encode() for a in argv) + b"\0"
        )
        fields = ["S"] + ["0"] * 18 + [str(start_ticks)] + ["0"] * 30
        (tmp_path / str(pid) / "stat").write_text(f"{pid} (a b) " + " ".join(fields))

    (tmp_path / "stat").write_text("cpu 1 2 3\nbtime 1000\n")
    add(1, ["/sbin/init"])
    add(2, ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"])
    add(3, ["/usr/bin/apt-get", "-d", "dist-upgrade"])
    add(4, ["/bin/sh", "/usr/lib/apt/apt.systemd.daily", "install"])
    add(5, ["/usr/bin/python3", "/usr/share/unattended-upgrades/upgrade-shutdown"])
    (tmp_path / "6").mkdir()  # kernel thread: empty cmdline
    (tmp_path / "6" / "cmdline").write_bytes(b"")
    (tmp_path / "7").mkdir()  # exited between listing and reading
    mocker.patch.object(update_status, "PROC_DIR", str(tmp_path))
    mocker.patch.object(update_status.os, "sysconf", return_value=100)

    found = sorted(update_status._processes(), key=lambda p: p[1])
    assert [argv[:2] for _, argv in found] == [
        ["/bin/sh", "/usr/lib/apt/apt.systemd.daily"],
        ["/usr/bin/apt-get", "-d"],
        ["/usr/bin/python3", "/usr/bin/unattended-upgrade"],
    ]
    assert {start for start, _ in found} == {1005.0}


def test_dpkg_lines_since_skips_older_lines(tmp_path):
    log = tmp_path / "dpkg.log"
    stamp = lambda t: update_status.time.strftime(  # noqa: E731
        "%Y-%m-%d %H:%M:%S", update_status.time.localtime(t)
    )
    log.write_text(
        f"{stamp(T0 - 60)} status installed old:armhf 1\n"
        "not a dpkg line\n"
        f"{stamp(T0)} status unpacked new:armhf 2\n"
        f"{stamp(T0 + 5)} status installed new:armhf 2\n"
    )
    assert update_status._dpkg_lines([str(log)], T0) == [
        (T0, "status", "new", "unpacked"),
        (T0 + 5, "status", "new", "installed"),
    ]
    assert len(update_status._dpkg_lines([str(log)])) == 3


def _installing(device, tracker):
    device.processes = [
        (device.start, ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"])
    ]
    device.touch("UPDATE_HOLD_FILE", 2)
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(1, "DEBUG Checking: tool")
    device.uu(20, "INFO Packages that will be upgraded: tool")
    device.touch("UU_PROGRESS_FILE", 21)
    device.dpkg(21, "startup archives unpack")
    device.dpkg(21, "upgrade tool:arm64 1 2")
    assert tracker.poll(now=device.start + 22).phase == INSTALLING


def test_tracker_waits_for_the_hold_to_clear_before_saying_complete(device):
    tracker = update_status.UpdateTracker()
    _installing(device, tracker)
    device.dpkg(25, "status installed tool:arm64 2")
    device.uu(26, "INFO All upgrades installed")
    device.processes = []

    # the monitor still holds shutdown: a restart now would be refused
    assert tracker.poll(now=device.start + 30).phase == INSTALLING
    assert tracker.poll(now=device.start + 40).phase == INSTALLING

    device.paths["UPDATE_HOLD_FILE"].unlink()
    assert tracker.poll(now=device.start + 41).phase == update_status.COMPLETE


def test_tracker_keeps_a_step_on_screen_for_a_minute_at_most(device):
    tracker = update_status.UpdateTracker()
    _installing(device, tracker)
    device.uu(26, "INFO All upgrades installed")
    # a monitor that never lets go of the hold
    device.processes = []
    assert tracker.poll(now=device.start + 60).phase == INSTALLING
    # shutdown is still refused, so don't show the IP as if all is done
    assert tracker.poll(now=device.start + 90) == UpdateStatus(UPDATING)


def test_download_size_look_up_is_retried_but_not_every_poll(device, mocker):
    lookup = mocker.patch.object(update_status, "download_total", return_value=None)
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start, ["/usr/bin/apt-get", "-y", "-d", "dist-upgrade"])
    ]
    for seconds in (0, 2, 4):
        assert tracker.poll(now=device.start + seconds) == UpdateStatus()
    assert lookup.call_count == 1
    tracker.poll(now=device.start + 11)
    assert lookup.call_count == 2


def test_upgradable_count_is_tried_once_a_pass(device, mocker):
    count = mocker.patch.object(update_status, "count_upgradable", return_value=None)
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start, ["/usr/bin/python3", "/usr/bin/unattended-upgrade"])
    ]
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(1, "DEBUG Checking: pkg0")
    for seconds in (2, 4, 6):
        assert tracker.poll(now=device.start + seconds).phase == PLANNING
    assert count.call_count == 1


def test_a_quick_poll_runs_no_slow_look_ups(device, mocker):
    size = mocker.patch.object(update_status, "download_total")
    count = mocker.patch.object(update_status, "count_upgradable")
    confold = mocker.patch.object(update_status, "uses_confold")

    device.processes = [
        (device.start, ["/usr/bin/apt-get", "-y", "-d", "dist-upgrade"])
    ]
    tracker = update_status.UpdateTracker()
    # the size is unknown until looked up, as on a normal poll
    assert tracker.poll(quick=True) == UpdateStatus()
    size.assert_not_called()
    # the next normal poll still looks it up
    tracker.poll()
    size.assert_called_once()

    device.processes = [
        (device.start, ["/usr/bin/python3", "/usr/bin/unattended-upgrade"])
    ]
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(1, "DEBUG Checking: pkg0")
    tracker = update_status.UpdateTracker()
    assert tracker.poll(now=device.start + 2, quick=True).phase == PLANNING

    for look_up in (count, confold):
        look_up.assert_not_called()

    # the next normal poll still looks them up
    tracker.poll(now=device.start + 4)
    count.assert_called_once()
    confold.assert_called_once()


def test_a_quick_poll_mid_install_reads_no_old_dpkg_logs(device, mocker):
    history = mocker.patch.object(update_status, "package_history")
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start, ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"])
    ]
    device.touch("UPDATE_HOLD_FILE", 2)
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(20, "INFO Packages that will be upgraded: tool")
    device.dpkg(21, "upgrade tool:arm64 1 2")
    assert tracker.poll(now=device.start + 22, quick=True) == UpdateStatus(INSTALLING)
    history.assert_not_called()


def test_a_damaged_rotated_dpkg_log_is_skipped(device):
    device.dpkg(0, "status installed tool:arm64 2")
    (device.paths["DPKG_LOG"].parent / "dpkg.log.2.gz").write_bytes(
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03+I-.\x01"  # cut off
    )
    lines = update_status._dpkg_lines(glob.glob(update_status.DPKG_LOGS))
    assert [line[2] for line in lines] == ["tool"]


@pytest.mark.parametrize(
    "argv, expected",
    [
        (["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"], True),
        (["/usr/bin/python3.11", "/usr/bin/unattended-upgrade"], True),
        (["/usr/bin/unattended-upgrade"], True),
        (["less", "/usr/bin/unattended-upgrade"], False),
        (
            ["/usr/bin/python3", "/usr/share/unattended-upgrades/upgrade-shutdown"],
            False,
        ),
        (["/usr/bin/python3"], False),
        (["/usr/bin/python3", "/usr/bin/unattended-upgrade", "--help"], False),
    ],
)
def test_is_uu(argv, expected):
    assert update_status._is_uu(argv) == expected


def test_tracker_uses_the_confold_model_where_apt_keeps_old_conffiles(device, mocker):
    confold = mocker.patch.object(update_status, "uses_confold", return_value=True)
    tracker = update_status.UpdateTracker()
    device.processes = [
        (device.start + 10, ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"])
    ]
    device.uu(10, "INFO Starting unattended upgrades script")
    for i in range(5):
        device.uu(11 + i, f"DEBUG Checking: pkg{i}")
    assert tracker.poll(now=device.start + 16) == UpdateStatus(PLANNING, 27)
    tracker.poll(now=device.start + 17)
    assert confold.call_count == 1


def _finished_run(device, packages, progress=True):
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(5, f"INFO Packages that will be upgraded: {' '.join(packages)}")
    if progress:
        device.touch("UU_PROGRESS_FILE", 6)
    for package in packages:
        device.dpkg(7, f"status installed {package}:arm64 2")
    device.uu(9, "INFO All upgrades installed")


def test_a_completion_from_before_a_reboot_isnt_news(device):
    # a reboot clears /run, and with it the progress file, but not the logs
    tracker = update_status.UpdateTracker()
    _finished_run(device, ["linux-image-rpi-v8"], progress=False)
    assert tracker.poll(now=device.start + 10) == UpdateStatus()

    device.touch("UU_PROGRESS_FILE", 6)
    assert tracker.poll(now=device.start + 10).phase == update_status.COMPLETE


def test_an_update_needing_no_restart_doesnt_ask_for_one(device):
    tracker = update_status.UpdateTracker()
    _finished_run(device, ["tool"])
    complete = tracker.poll(now=device.start + 10)
    assert complete.phase == update_status.COMPLETE
    assert not complete.restart_required


def test_a_restart_asked_for_by_any_package_is_asked_for(device):
    tracker = update_status.UpdateTracker()
    _finished_run(device, ["tool"])
    device.touch("REBOOT_REQUIRED_FILE", 8)
    assert tracker.poll(now=device.start + 10).restart_required


@pytest.mark.parametrize(
    "message",
    [
        "WARNING System is on battery power, stopping",
        "WARNING System is on metered connection, stopping",
        "WARNING SIGTERM received, will stop",
    ],
)
def test_tracker_shows_no_completion_after_a_stopped_install(device, message):
    tracker = update_status.UpdateTracker()
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(5, "INFO Packages that will be upgraded: tool other")
    device.touch("UU_PROGRESS_FILE", 6)
    device.dpkg(7, "status installed tool:arm64 2")
    device.uu(8, message)
    assert tracker.poll(now=device.start + 10) == UpdateStatus()


def test_a_percentage_never_goes_back_within_a_step(device, mocker):
    tracker = update_status.UpdateTracker()
    mocker.patch.object(
        tracker,
        "_compute",
        side_effect=[
            UpdateStatus(INSTALLING, 40),
            UpdateStatus(INSTALLING, 30),
            UpdateStatus(),
            UpdateStatus(INSTALLING, 10),
        ],
    )
    assert tracker.poll(now=T0) == UpdateStatus(INSTALLING, 40)
    assert tracker.poll(now=T0 + 1) == UpdateStatus(INSTALLING, 40)
    # a new update starts again from its own percentage
    assert tracker.poll(now=T0 + 100) == UpdateStatus()
    assert tracker.poll(now=T0 + 101) == UpdateStatus(INSTALLING, 10)


def test_preparing_ignores_the_download_run_before_this_run_logs(device, mocker):
    mocker.patch.object(update_status, "uses_confold", return_value=True)
    mocker.patch.object(update_status, "count_upgradable", return_value=40)
    tracker = update_status.UpdateTracker()
    # apt's daily download step can run unattended-upgrade --download-only
    device.uu(0, "INFO Starting unattended upgrades script")
    for i in range(40):
        device.uu(1 + i, f"DEBUG Checking: pkg{i}")
    device.processes = [
        (device.start + 60, ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "-d"])
    ]
    # the install run's process is up, but it hasn't logged its start yet
    assert tracker.poll(now=device.start + 61) == UpdateStatus(UPDATING)

    device.uu(62, "INFO Starting unattended upgrades script")
    for i in range(5):
        device.uu(63 + i, f"DEBUG Checking: pkg{i}")
    assert tracker.poll(now=device.start + 68) == UpdateStatus(PLANNING, 7)


def _apt_says(mocker, stdout):
    return mocker.patch(
        "pt_miniscreen.update_status.subprocess.run",
        return_value=mocker.Mock(stdout=stdout),
    )


@pytest.mark.parametrize(
    "out, total",
    [
        ("Need to get 168 MB of archives.\n", 168e6),
        # what's left to get, of the whole
        ("Need to get 12.3 MB/45.6 MB of archives.\n", 12.3e6),
        ("Need to get 1,234 kB of archives.\n", 1234e3),
        ("Need to get 0 B/5 MB of archives.\n", 0.0),
        ("Reading package lists...\n", None),
    ],
)
def test_download_total_reads_the_size_apt_said(mocker, out, total):
    _apt_says(mocker, out)
    expected = None if total is None else pytest.approx(total)
    assert update_status.download_total(T0) == expected


def test_count_upgradable_counts_apts_list(mocker):
    _apt_says(
        mocker,
        "Listing...\n"
        "tool/stable 2 all [upgradable from: 1]\n"
        "other/stable 3 armhf [upgradable from: 2]\n",
    )
    assert update_status.count_upgradable() == 2


@pytest.mark.parametrize(
    "out, confold",
    [
        ('DPkg::Options "";\nDPkg::Options:: "--force-confold";\n', True),
        ('DPkg::Options "";\n', False),
    ],
)
def test_uses_confold_reads_apts_options(mocker, out, confold):
    _apt_says(mocker, out)
    assert update_status.uses_confold() is confold


def test_apt_look_ups_that_fail_give_no_answer(mocker):
    mocker.patch(
        "pt_miniscreen.update_status.subprocess.run", side_effect=FileNotFoundError
    )
    assert update_status.download_total(T0) is None
    assert update_status.count_upgradable() is None
    assert update_status.uses_confold() is False


def test_apt_checking_what_unattended_upgrade_supports_isnt_an_update(device):
    tracker = update_status.UpdateTracker()
    device.uu(0, "INFO Starting unattended upgrades script")
    device.uu(5, "INFO No packages found that can be upgraded unattended")
    device.processes = [
        (
            device.start + 60,
            ["/usr/bin/python3", "/usr/bin/unattended-upgrade", "--help"],
        )
    ]
    assert tracker.poll(now=device.start + 61) == UpdateStatus()


def test_a_clock_step_mid_update_keeps_its_progress(device):
    tracker = update_status.UpdateTracker()
    argv = ["/usr/bin/python3", "/usr/bin/unattended-upgrade"]
    device.processes = [(device.start, argv)]
    device.uu(1, "INFO Starting unattended upgrades script")
    device.uu(2, "DEBUG Checking: pkg0")
    assert tracker.poll(now=device.start + 3).phase == PLANNING

    # the first time sync after an offline boot moves a process's start time
    device.processes = [(device.start + 3600, argv)]
    assert tracker.poll(now=device.start + 3605).phase == PLANNING
