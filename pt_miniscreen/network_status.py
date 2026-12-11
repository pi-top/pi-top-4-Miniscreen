import logging
import ssl
from http.client import HTTPSConnection
from threading import Thread
from time import monotonic
from typing import Any, Dict

from pitop.common.command_runner import run_command

from .version import __version__

logger = logging.getLogger(__name__)

READ_STATE = "nmcli -t -f CONNECTIVITY general"
CHECK_NOW = "nmcli networking connectivity check"

# Further's web app, so a school that uses Further lets it through
CONFIRM_HOST = "further.pi-top.com"
CONFIRM_TIMEOUT = 5
# for the whole check: DNS and every address; keeps the sign-in poll well inside
# the 20 s dimming timeout
CONFIRM_DEADLINE = 8
CONFIRM_EVERY = 300
# a failure can be a clock not yet synced or a blip, so it's retried sooner
RETRY_FAILED_AFTER = 30
USER_AGENT = (
    "pt-miniscreen" if __version__ == "N/A" else f"pt-miniscreen/{__version__}"
) + " (connectivity check)"

_last = {"portal": False, "online": False}
_confirmed: Dict[str, Any] = {"until": None, "online": False}
_check: Dict[str, Any] = {"thread": None, "result": {}}


def get_connectivity(check_now: bool = False) -> str:
    """NetworkManager's connectivity: full, portal, limited, none or unknown.

    check_now asks for a new check instead of reading the last result:
    behind a portal NetworkManager backs off to one check every 5 minutes.
    """
    try:
        value = run_command(
            CHECK_NOW if check_now else READ_STATE, timeout=15, log_errors=False
        ).strip()
    except Exception as e:
        logger.debug(f"Couldn't read connectivity: {e}")
        value = ""
    return value or "unknown"


def reaches_pi_top() -> bool:
    """True if CONFIRM_HOST answers over verified HTTPS, which a portal can't fake."""
    connection = HTTPSConnection(
        CONFIRM_HOST, timeout=CONFIRM_TIMEOUT, context=ssl.create_default_context()
    )
    try:
        # any answer will do; redirects aren't followed
        connection.request("HEAD", "/", headers={"User-Agent": USER_AGENT})
        connection.getresponse()
        return True
    except Exception as e:
        logger.debug(f"Couldn't reach {CONFIRM_HOST}: {e}")
        return False
    finally:
        connection.close()


def _reaches_pi_top_in_time() -> bool:
    """reaches_pi_top(), counted as failed if it takes over CONFIRM_DEADLINE."""
    thread = _check["thread"]
    # one check at a time: a late one is waited for, not repeated
    if thread is None or not thread.is_alive():
        result: Dict[str, bool] = {}
        thread = Thread(
            target=lambda: result.update(online=reaches_pi_top()), daemon=True
        )
        _check.update(thread=thread, result=result)
        thread.start()
    thread.join(CONFIRM_DEADLINE)
    return not thread.is_alive() and _check["result"].get("online", False)


def _confirmed_online() -> bool:
    until = _confirmed["until"]
    if until is None or monotonic() >= until:
        online = _reaches_pi_top_in_time()
        _confirmed["online"] = online
        _confirmed["until"] = monotonic() + (
            CONFIRM_EVERY if online else RETRY_FAILED_AFTER
        )
    return bool(_confirmed["online"])


def needs_sign_in(check_now: bool = False) -> bool:
    connectivity = get_connectivity(check_now)
    if connectivity == "portal":
        # web filters answer NetworkManager's plain HTTP check like a portal
        online = _confirmed_online()
    else:
        _confirmed["until"] = None
        online = connectivity == "full"
    _last["portal"] = connectivity == "portal" and not online
    _last["online"] = online
    return _last["portal"]


def is_behind_portal() -> bool:
    """The app's last result, for pages that redraw often."""
    return _last["portal"]


def is_online() -> bool:
    """The app's last result: full connectivity, or a portal that isn't one."""
    return _last["online"]
