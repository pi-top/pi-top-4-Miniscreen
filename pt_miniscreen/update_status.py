import glob
import json
import gzip
import logging
import os
import re
import statistics
import subprocess
import time
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# pt-os-update-monitor writes this while it holds off a shutdown for an update
UPDATE_HOLD_FILE = "/run/systemd/system/poweroff.target.d/reboot-guard.conf"
UU_LOG = "/var/log/unattended-upgrades/unattended-upgrades.log"
UU_PROGRESS_FILE = "/run/unattended-upgrades.progress"
DPKG_LOG = "/var/log/dpkg.log"
DPKG_LOGS = "/var/log/dpkg.log*"
ARCHIVES_DIR = "/var/cache/apt/archives"
REBOOT_REQUIRED_FILE = "/run/reboot-required"
# the last completion shown and one waiting to be; in /run, as a reboot
# needs no reminder
COMPLETIONS_FILE = "/run/pt-miniscreen-update.json"
PROC_DIR = "/proc"

IDLE = "idle"
DOWNLOADING = "downloading"
PLANNING = "planning"
INSTALLING = "installing"
UPDATING = "updating"
COMPLETE = "complete"

# how long "Update complete" counts as news after unattended-upgrades finishes
COMPLETE_WINDOW = 120
# a step stays on screen through the short gaps between steps: briefly, or while
# apt's daily script runs (before unattended-upgrade starts, and after it ends)
# or the monitor still holds shutdown, but not for longer than the max
BRIDGE_SECONDS = 5
BRIDGE_MAX_SECONDS = 60
STEPS = (DOWNLOADING, PLANNING, INSTALLING)

# a failed look-up of the download size is tried again after this long
DOWNLOAD_RETRY_SECONDS = 10

# planning time shares measured on full catch-ups: per-package check, a silent
# gap, the conffile check, then the black/whitelist check
PLAN_SHARES = (36.0, 24.0, 1.5, 38.5)
PLAN_GAP_PER_CHECK_SECOND = 0.65
# with --force-confold there are no conffile or list passes: checks, then this gap
CONFOLD_GAP_PER_CHECK_SECOND = 0.6
CONFOLD_GAP_SECONDS = 3.0
# checks come at least every 2 s, so a longer pause means that pass is over
PLAN_CHECKS_OVER_AFTER = 10
# a run logs its start after its process starts, but its log time drops the
# milliseconds and a process's start time counts from a whole-second boot time
RUN_START_SLACK = 2

DEFAULT_STEP_SECONDS = 1.0
# share of the install % from time estimates; the rest counts packages done, so a
# step that runs over its estimate still moves the %
TIME_WEIGHT = 0.7
SEED_SECONDS = {
    "initramfs-tools": {"unpack": 1.0, "configure": 1.0, "trigger": 60.0},
    "kernel": {"unpack": 5.0, "configure": 25.0},
    "headers": {"unpack": 10.0, "configure": 1.0},
}
STOP_MARKERS = (
    "Installing the upgrades failed",
    "SIGTERM received",
    "Upgrade was interrupted",
    "System is on battery power, stopping",
    "System is on metered connection, stopping",
)
RESTART_PACKAGES = re.compile(r"^(linux-image-|raspi-firmware$|raspberrypi-kernel$)")
# what started an update other than unattended-upgrades, by a program among
# its process's ancestors; the web portal is the same over Wi-Fi or the cable
UPDATE_SOURCES = {
    "pt-usb-setup": "USB drive",
    "pt-os-web-portal": "web portal",
    "sshd": "Terminal",
    "lxterminal": "Terminal",
}


def is_updating() -> bool:
    return os.path.exists(UPDATE_HOLD_FILE)


@dataclass(frozen=True)
class UpdateStatus:
    phase: str = IDLE
    percent: Optional[int] = None
    restart_required: bool = False
    run_id: Optional[float] = None
    source: Optional[str] = None

    @property
    def busy(self) -> bool:
        return self.phase in (DOWNLOADING, PLANNING, INSTALLING, UPDATING)

    @property
    def short_text(self) -> str:
        label = {
            DOWNLOADING: "Downloading",
            PLANNING: "Preparing",
            INSTALLING: "Installing",
        }.get(self.phase)
        if label is None:
            return f"via {self.source}..." if self.source else "Updating..."
        if self.percent is None:
            return f"{label}..."
        return f"{label} {self.percent}%"


LOG_TIME = "%Y-%m-%d %H:%M:%S"


@lru_cache(maxsize=4096)
def _log_time(text: str) -> Optional[float]:
    # log lines share seconds, and strptime is most of the cost of a dpkg log
    try:
        return datetime.strptime(text, LOG_TIME).timestamp()
    except ValueError:
        return None


def _mtime(path: str) -> Optional[float]:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def _is_update_process(argv: List[str]) -> bool:
    return (
        _is_uu(argv)
        or _is_apt(argv)
        or any(os.path.basename(a) == "apt.systemd.daily" for a in argv[:2])
    )


def _processes() -> List[Tuple[float, List[str]]]:
    """(start time, argv) of the running processes an update is made of."""
    try:
        with open(f"{PROC_DIR}/stat") as f:
            boot = next(
                float(line.split()[1]) for line in f if line.startswith("btime")
            )
        ticks = os.sysconf("SC_CLK_TCK")
    except Exception:
        boot, ticks = 0.0, 100

    found = []
    for pid in os.listdir(PROC_DIR):
        if not pid.isdigit():
            continue
        try:
            with open(f"{PROC_DIR}/{pid}/cmdline", "rb") as f:
                argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
            if not argv or not _is_update_process(argv):
                continue
            with open(f"{PROC_DIR}/{pid}/stat") as f:
                start = boot + int(f.read().rsplit(")", 1)[1].split()[19]) / ticks
        except (OSError, IndexError, ValueError):
            continue
        found.append((start, argv))
    return found


def _parent_and_names(pid: str) -> Tuple[str, List[str]]:
    with open(f"{PROC_DIR}/{pid}/cmdline", "rb") as f:
        argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    with open(f"{PROC_DIR}/{pid}/stat") as f:
        parent = f.read().rsplit(")", 1)[1].split()[1]
    # sshd renames itself 'sshd: pi@pts/0'
    return parent, [os.path.basename(a.split(":")[0]) for a in argv[:2]]


def update_source() -> Optional[str]:
    """What started the running apt or dpkg, from UPDATE_SOURCES."""
    for pid in os.listdir(PROC_DIR):
        if not pid.isdigit():
            continue
        try:
            parent, names = _parent_and_names(pid)
        except (OSError, IndexError, ValueError):
            continue
        if not names or names[0] not in ("apt-get", "apt", "dpkg"):
            continue
        seen = set()
        while parent not in ("0", "1") and parent not in seen:
            seen.add(parent)
            try:
                parent, names = _parent_and_names(parent)
            except (OSError, IndexError, ValueError):
                break
            source = next(
                (UPDATE_SOURCES[n] for n in names if n in UPDATE_SOURCES), None
            )
            if source:
                return source
    return None


def _is_uu(argv: List[str]) -> bool:
    # apt's daily script runs it with --help to see what it supports
    if "--help" in argv:
        return False
    name = os.path.basename(argv[0])
    if name == "unattended-upgrade":
        return True
    return (
        name.startswith("python")
        and len(argv) > 1
        and os.path.basename(argv[1]) == "unattended-upgrade"
    )


def _is_apt(argv: List[str]) -> bool:
    return os.path.basename(argv[0]) in ("apt-get", "apt", "dpkg")


def _is_apt_download(argv: List[str]) -> bool:
    return os.path.basename(argv[0]) == "apt-get" and (
        "-d" in argv or "--download-only" in argv
    )


SIZE_UNITS = {"B": 1, "kB": 1e3, "MB": 1e6, "GB": 1e9}
NEED_TO_GET = re.compile(r"Need to get ([\d.,]+) (B|kB|MB|GB)")


def download_total(since: float) -> Optional[float]:
    """Bytes the running download step said it needs, from its journal."""
    try:
        out = subprocess.run(
            [
                "journalctl",
                "-u",
                "apt-daily.service",
                "--since",
                f"@{int(since)}",
                "-o",
                "cat",
                "--no-pager",
                "-q",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except Exception as e:
        logger.debug(f"Couldn't read the download size: {e}")
        return None
    matches = NEED_TO_GET.findall(out)
    if not matches:
        return None
    number, unit = matches[-1]
    return float(number.replace(",", "")) * SIZE_UNITS[unit]


def downloaded_bytes(since: float) -> float:
    total = 0.0
    for path in glob.glob(f"{ARCHIVES_DIR}/partial/*") + glob.glob(
        f"{ARCHIVES_DIR}/*.deb"
    ):
        try:
            st = os.stat(path)
        except OSError:
            continue
        # apt keeps the server's date as mtime; ctime is when it arrived here
        if "/partial/" in path or st.st_ctime >= since:
            total += st.st_size
    return total


@dataclass
class UURun:
    start: float
    lines: List[str]

    def times_of(self, marker: str) -> List[float]:
        found = []
        for line in self.lines:
            if marker in line:
                t = _log_time(line[:19])
                if t is not None:
                    found.append(t)
        return found

    def first(self, marker: str) -> Optional[str]:
        return next((line for line in self.lines if marker in line), None)

    @property
    def planned(self) -> List[str]:
        line = self.first("Packages that will be upgraded:")
        return line.split("upgraded:", 1)[1].split() if line else []

    @property
    def plan_end(self) -> Optional[float]:
        times = self.times_of("Packages that will be upgraded:")
        return times[0] if times else None

    @property
    def stopped(self) -> bool:
        return any(marker in line for line in self.lines for marker in STOP_MARKERS)

    @property
    def last_time(self) -> Optional[float]:
        for line in reversed(self.lines):
            t = _log_time(line[:19])
            if t is not None:
                return t
        return None


_uu_cache: Dict[str, Any] = {"key": None, "run": None}


def last_uu_run() -> Optional[UURun]:
    try:
        st = os.stat(UU_LOG)
        key = (st.st_mtime, st.st_size)
        if _uu_cache["key"] == key:
            return _uu_cache["run"]
        with open(UU_LOG, errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    _uu_cache.update({"key": key, "run": _parse_last_run(lines)})
    return _uu_cache["run"]


def _parse_last_run(lines: List[str]) -> Optional[UURun]:
    starts = [
        i
        for i, line in enumerate(lines)
        if "Starting unattended upgrades script" in line
    ]
    if not starts:
        return None
    run = lines[starts[-1] :]
    start = _log_time(run[0][:19])
    return UURun(start=start, lines=run) if start is not None else None


def planning_percent(
    run: UURun, upgradable: Optional[int], now: float, confold: bool = False
) -> Optional[int]:
    checks = run.times_of(" DEBUG Checking: ")
    conffiles = run.times_of("check_conffile_prompt")
    lists = run.times_of("Checking the black and whitelist")
    check_share, gap_share, conffile_share, list_share = PLAN_SHARES
    checks_over = bool(checks) and (
        bool(conffiles or lists)
        or now - checks[-1] > PLAN_CHECKS_OVER_AFTER
        or (upgradable is not None and len(checks) >= upgradable)
    )
    if checks_over:
        n = len(checks)
    elif upgradable:
        n = max(upgradable, len(checks))
    else:
        return None

    if confold:
        return _confold_planning_percent(run, checks, n, checks_over, now)
    if lists:
        done = check_share + gap_share + conffile_share
        done += list_share * min(1.0, len(lists) / n)
    elif conffiles:
        done = check_share + gap_share + conffile_share * min(1.0, len(conffiles) / n)
    elif checks_over:
        gap = PLAN_GAP_PER_CHECK_SECOND * max(1.0, checks[-1] - run.start)
        done = check_share + gap_share * min(1.0, (now - checks[-1]) / gap)
    else:
        done = check_share * len(checks) / n
    return int(min(99.0, done))


def _confold_planning_percent(run, checks, n, checks_over, now) -> int:
    checking = max(1.0, (checks[-1] if checks_over else now) - run.start)
    if not checks_over:
        # project the whole checking pass from how far through it is
        checking /= max(len(checks), 1) / n
    gap = CONFOLD_GAP_PER_CHECK_SECOND * checking + CONFOLD_GAP_SECONDS
    return int(min(99.0, 100.0 * (now - run.start) / (checking + gap)))


def uses_confold() -> bool:
    try:
        out = subprocess.run(
            ["apt-config", "dump", "DPkg::Options"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except Exception:
        return False
    return "--force-confold" in out


DPKG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (\S+) (\S+)(?: (\S+))?")
UNPACK_STATES = ("half-installed", "unpacked")


def _dpkg_lines(
    paths: List[str], since: Optional[float] = None
) -> List[Tuple[float, str, str, str]]:
    """(time, kind, package, state) for each line, oldest file first."""
    # skip older lines by their text: parsing a whole month of log takes ~1 s
    since_text = (
        time.strftime(LOG_TIME, time.localtime(since)) if since is not None else ""
    )

    def age(path):
        match = re.search(r"\.(\d+)(\.gz)?$", path)
        return -int(match.group(1)) if match else 0

    parsed = []
    for path in sorted(paths, key=age):
        try:
            opener = gzip.open if path.endswith(".gz") else open
            with opener(path, "rt", errors="replace") as f:
                content = f.read().splitlines()
        except Exception as e:  # a cut-off .gz raises EOFError or zlib.error
            logger.debug(f"Skipping {path}: {e}")
            continue
        for line in content:
            if line[:19] < since_text:
                continue
            match = DPKG_LINE.match(line)
            if not match:
                continue
            t = _log_time(match.group(1))
            if t is None or (since is not None and t < since):
                continue
            kind, first, second = match.group(2), match.group(3), match.group(4)
            if kind == "conffile":
                continue
            if kind == "status":
                package, state = (second or "").split(":")[0], first
            else:
                package, state = first.split(":")[0], kind
            parsed.append((t, kind, package, state))
    return parsed


PHASES = ("unpack", "configure", "trigger")
TRIGGER_MARKERS = ("triggers-pending", "triggers-awaited")
DONE_STATES = ("installed", "not-installed", "config-files")


def _no_time():
    return {phase: 0.0 for phase in PHASES}


def _walk(lines):
    """Yield (line, package doing the work, its phase, seconds until the next line)."""
    phase_of: Dict[str, str] = {}
    active = None
    for line, nxt in zip(lines, lines[1:] + [None]):
        t, kind, package, state = line
        if kind == "startup":
            phase_of, active = {}, None
            yield line, None, None, 0.0
            continue
        if kind in ("install", "upgrade"):
            phase_of[package] = "unpack"
        elif kind in ("configure", "remove", "purge"):
            phase_of[package] = "configure"
        elif kind == "trigproc":
            phase_of[package] = "trigger"
        if state not in TRIGGER_MARKERS and package:
            active = package
            phase_of.setdefault(
                package, "unpack" if state in UNPACK_STATES else "configure"
            )
        seconds = 0.0
        if nxt is not None and nxt[1] != "startup":
            seconds = nxt[0] - t
        yield line, active, phase_of.get(active), seconds


@dataclass
class History:
    seconds: Dict[str, Dict[str, float]]
    triggers: Dict[str, set]


def package_history(lines) -> History:
    triggers: Dict[str, set] = {}
    active = None
    for t, kind, package, state in lines:
        if kind == "startup":
            active = None
        elif state in TRIGGER_MARKERS:
            if active and active != package:
                triggers.setdefault(active, set()).add(package)
        elif package:
            active = package
    return History(package_durations(lines), triggers)


def package_durations(lines) -> Dict[str, Dict[str, float]]:
    """Seconds each phase of each package took, from the latest run that had it."""
    durations: Dict[str, Dict[str, float]] = {}
    run: Dict[str, Dict[str, float]] = {}

    def keep(run):
        for package, phases in run.items():
            known = durations.setdefault(package, _no_time())
            for phase, seconds in phases.items():
                if seconds > 0:
                    known[phase] = seconds

    for line, package, phase, seconds in _walk(lines):
        if line[1] == "startup":
            keep(run)
            run = {}
        elif package and 0 <= seconds < 600:
            run.setdefault(package, _no_time())[phase] += seconds
    keep(run)
    return durations


class InstallEstimate:
    def __init__(self, planned: List[str], history: History):
        self.history = history.seconds
        self.planned = planned
        totals = [sum(p.values()) for p in self.history.values() if sum(p.values()) > 0]
        self.default = statistics.median(totals) if totals else DEFAULT_STEP_SECONDS
        self.expected: Dict[str, Dict[str, float]] = {}
        self.placeholders: List[str] = []
        for package in planned:
            self.expected[package] = self.seconds(package)
            if package.startswith("linux-image-rpi"):
                self.placeholders.append("kernel")
            elif package.startswith("linux-headers-rpi"):
                self.placeholders.append("headers")
        for package in planned:
            for triggered in history.triggers.get(package, ()):
                self._expect(triggered, "trigproc", "")
        if any(p.startswith(("linux-image", "initramfs-tools")) for p in planned):
            self._expect("initramfs-tools", "trigproc", "")
            self.expected["initramfs-tools"]["trigger"] = self.seconds(
                "initramfs-tools"
            )["trigger"]

    def seconds(self, package: str) -> Dict[str, float]:
        for prefix, seed in (
            ("initramfs-tools", "initramfs-tools"),
            ("linux-image-", "kernel"),
            ("linux-headers-", "headers"),
        ):
            if package == prefix or (
                prefix.endswith("-") and package.startswith(prefix)
            ):
                seeded = {**_no_time(), **SEED_SECONDS[seed]}
                known = self.history.get(package, {})
                seconds = {p: known.get(p) or seeded[p] for p in PHASES}
                if seed == "initramfs-tools":
                    rebuild = max(known.get("configure", 0), known.get("trigger", 0))
                    seconds["configure"] = 0.0
                    seconds["trigger"] = rebuild or seeded["trigger"]
                return seconds
        if package in self.history:
            return dict(self.history[package])
        return {**_no_time(), "unpack": self.default / 2, "configure": self.default / 2}

    def _expect(self, package: str, kind: str, state: str):
        if package in self.expected:
            return
        if package.startswith("linux-image-") and "kernel" in self.placeholders:
            self.placeholders.remove("kernel")
        elif package.startswith("linux-headers-") and "headers" in self.placeholders:
            self.placeholders.remove("headers")
        seconds = self.seconds(package)
        if kind == "trigproc" or state in TRIGGER_MARKERS:
            seconds = {**_no_time(), "trigger": seconds["trigger"]}
        self.expected[package] = seconds

    def percent(self, lines, now: float) -> int:
        finished: Dict[str, set] = {}
        current = None
        for line, package, phase, _ in _walk(lines):
            t, kind, name, state = line
            if kind == "startup" or not name:
                continue
            self._expect(name, kind, state)
            done = finished.setdefault(name, set())
            if state == "unpacked" or kind == "configure":
                done.add("unpack")
            if state in DONE_STATES:
                done.update(PHASES)
            elif state in TRIGGER_MARKERS:
                done.discard("trigger")
            if package:
                current = (t, package, phase)

        total = sum(sum(p.values()) for p in self.expected.values())
        total += sum(sum(SEED_SECONDS[p].values()) for p in self.placeholders)
        credited = sum(
            self.expected[name][phase]
            for name, phases in finished.items()
            for phase in phases
        )
        if current is not None:
            t, package, phase = current
            if phase not in finished.get(package, ()):
                credited += min(max(0.0, now - t), self.expected[package][phase])

        by_time = credited / total if total > 0 else 0.0
        return int(min(99.0, 100.0 * self._blend(by_time, finished)))

    def _blend(self, by_time: float, finished: Dict[str, set]) -> float:
        if not self.planned:
            return by_time
        steps = sum(
            len(finished.get(p, set()) & {"unpack", "configure"}) for p in self.planned
        )
        by_count = steps / (2 * len(self.planned))
        return TIME_WEIGHT * by_time + (1 - TIME_WEIGHT) * by_count


class UpdateTracker:
    """Works out what the automatic update is doing from the files it leaves."""

    def __init__(self):
        self._lock = Lock()
        self._status = UpdateStatus()
        self._download = None
        self._upgradable = None
        self._confold = None
        self._install = None
        self._run = None
        self._shown = {}
        self._apt_daily = False
        self._step_at = 0.0
        self._going_at = 0.0
        self._upgradable_tried = False

    @property
    def status(self) -> UpdateStatus:
        with self._lock:
            return self._status

    def poll(self, now: Optional[float] = None, quick: bool = False) -> UpdateStatus:
        """quick: skip the slow look-ups (apt, journal), as on start."""
        now = time.time() if now is None else now
        try:
            status = self._compute(now, quick)
        except Exception as e:
            logger.error(f"Couldn't read the update status: {e}")
            status = UpdateStatus(UPDATING if is_updating() else IDLE)

        if status.phase in STEPS:
            self._step_at = self._going_at = now
        elif status.phase in (IDLE, UPDATING) and self._status.phase in STEPS:
            if self._apt_daily or is_updating():
                self._going_at = now
            if (
                now - self._going_at < BRIDGE_SECONDS
                and now - self._step_at < BRIDGE_MAX_SECONDS
            ):
                status = self._status

        # a percentage never goes backwards within a phase
        if status.percent is not None:
            best = max(self._shown.get(status.phase, 0), status.percent)
            self._shown = {status.phase: best}
            status = replace(status, percent=best)
        elif not status.busy:
            self._shown = {}

        with self._lock:
            self._status = status
        return status

    def _compute(self, now: float, quick: bool) -> UpdateStatus:
        processes = _processes()
        self._apt_daily = any(
            os.path.basename(a) == "apt.systemd.daily"
            for _, argv in processes
            for a in argv[:2]
        )
        uu = [(start, argv) for start, argv in processes if _is_uu(argv)]
        apt = [(start, argv) for start, argv in processes if _is_apt(argv)]

        installs = [start for start, a in uu if "--download-only" not in a]
        if installs:
            return self._install_step(min(installs), now, quick)
        if is_updating() and apt:
            return UpdateStatus(UPDATING, source=update_source())

        self._install = None
        self._run = None
        self._upgradable = None
        self._upgradable_tried = False
        self._confold = None
        downloads = [start for start, argv in apt if _is_apt_download(argv)]
        if downloads:
            return self._download_step(min(downloads), now, quick)
        self._download = None
        if uu:
            run = last_uu_run()
            if run and run.times_of(" DEBUG Checking: "):
                return UpdateStatus(DOWNLOADING)
            return UpdateStatus()
        return self._completion(now)

    def _download_step(self, since: float, now: float, quick: bool) -> UpdateStatus:
        if self._download is None or self._download[0] != since:
            self._download = (since, None, None)
        _, total, tried_at = self._download
        retry = tried_at is None or now - tried_at >= DOWNLOAD_RETRY_SECONDS
        if total is None and quick:
            return UpdateStatus()
        if total is None and retry:
            total = download_total(since)
            self._download = (since, total, now)
        if not total:
            return UpdateStatus()
        return UpdateStatus(
            DOWNLOADING, int(min(99.0, 100.0 * downloaded_bytes(since) / total))
        )

    def _install_step(self, started: float, now: float, quick: bool) -> UpdateStatus:
        run = last_uu_run()
        # until this run logs its start, the log's last run is an earlier one;
        # once matched it stays matched, as a clock step moves its process's start
        if run is None or (
            run.start != self._run and run.start < started - RUN_START_SLACK
        ):
            return UpdateStatus(UPDATING)
        self._run = run.start
        # once planned, apt checks the downloaded packages before dpkg starts
        if not run.planned:
            if not self._upgradable_tried and not quick:
                self._upgradable = count_upgradable()
                self._upgradable_tried = True
            if self._confold is None and not quick:
                self._confold = uses_confold()
            return UpdateStatus(
                PLANNING,
                planning_percent(run, self._upgradable, now, bool(self._confold)),
            )

        if self._install is None or self._install[0] != run.start:
            if quick:
                return UpdateStatus(INSTALLING)
            history = package_history(_dpkg_lines(glob.glob(DPKG_LOGS)))
            self._install = (run.start, InstallEstimate(run.planned, history))
        since = run.plan_end or run.start
        lines = _dpkg_lines([DPKG_LOG], since)
        return UpdateStatus(INSTALLING, self._install[1].percent(lines, now))

    def _completion(self, now: float) -> UpdateStatus:
        # the monitor still holds shutdown, so a restart now would be refused
        if is_updating():
            return UpdateStatus(UPDATING)
        run = last_uu_run()
        if run is None:
            return UpdateStatus()
        progress_at = _mtime(UU_PROGRESS_FILE)
        if progress_at is None or progress_at < run.start:
            return UpdateStatus()
        last_time = run.last_time
        if last_time is None or now - last_time > COMPLETE_WINDOW:
            return UpdateStatus()
        if not run.planned or run.stopped:
            return UpdateStatus()
        installed = [
            package
            for t, kind, package, state in _dpkg_lines([DPKG_LOG], run.start)
            if state == "installed"
        ]
        restart = os.path.exists(REBOOT_REQUIRED_FILE) or any(
            RESTART_PACKAGES.match(p) for p in installed
        )
        return UpdateStatus(COMPLETE, restart_required=restart, run_id=run.start)


def read_completions() -> Tuple[Optional[float], Optional[UpdateStatus]]:
    try:
        with open(COMPLETIONS_FILE) as f:
            saved = json.load(f)
        shown = saved["shown"]
        pending = saved["pending"]
        return (
            None if shown is None else float(shown),
            (
                None
                if pending is None
                else UpdateStatus(
                    COMPLETE,
                    restart_required=bool(pending["restart_required"]),
                    run_id=float(pending["run_id"]),
                )
            ),
        )
    except Exception:
        return None, None


def save_completions(shown: Optional[float], pending: Optional[UpdateStatus]) -> None:
    saved = {
        "shown": shown,
        "pending": (
            None
            if pending is None
            else {
                "run_id": pending.run_id,
                "restart_required": pending.restart_required,
            }
        ),
    }
    try:
        with open(COMPLETIONS_FILE, "w") as f:
            json.dump(saved, f)
    except Exception as e:
        logger.error(f"Couldn't save the update completions: {e}")


def count_upgradable() -> Optional[int]:
    try:
        out = subprocess.run(
            ["apt", "list", "--upgradable"],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout
    except Exception as e:
        logger.debug(f"Couldn't count upgradable packages: {e}")
        return None
    return sum(1 for line in out.splitlines() if "[upgradable from:" in line)


tracker = UpdateTracker()
