"""Command-line entrypoint.

``aps-tui`` with no subcommand launches the chat UI, and ``aps-tui -p`` runs one
turn without it (pipe mode, see :mod:`aps_tui.pipe`). The subcommands cover
credential and diagnostic tasks that do not need a full-screen app.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

import httpx

from . import __version__, keyring_store
from .config import (
    ENV_BASE_URL,
    Config,
    config_path,
    delete_key_from_keyring,
    delete_session_from_keyring,
    load_session_from_keyring,
    resolve_config,
    resolve_store_preference,
    save_key_to_keyring,
    save_session_to_keyring,
    write_config_file,
)
from .credential_file import CredentialFile, WrongPassphraseError
from .errors import AgentCoreTuiError, ConfigError
from .keyring_store import StorePreference
from .update import UpdateRequest
from .logging_setup import (
    ENV_LOG_CONTENT,
    ENV_LOG_LEVEL,
    configure_logging,
    content_logging_enabled,
    default_log_path,
    log_path,
)

#: Health endpoint used by `status` — unauthenticated, so it costs nothing.
HEALTH_PATH = "/health"


def _build_parser() -> argparse.ArgumentParser:
    # Shared options live on a parent parser so they work both before and after
    # a subcommand (`--config x status` and `status --config x`).
    #
    # `default=argparse.SUPPRESS` is what makes that safe: without it the
    # subparser would re-set each dest to None and clobber a value that was
    # given before the subcommand. With SUPPRESS the attribute is simply not
    # written when the flag is absent, so the baseline from `set_defaults`
    # below (or the earlier occurrence) survives.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base-url", dest="base_url", default=argparse.SUPPRESS, help="app-api base URL, e.g. https://your-host/api")
    common.add_argument("--model", dest="model_id", default=argparse.SUPPRESS, help="Bedrock model ID to use for this session")
    common.add_argument(
        "--config",
        dest="config_file",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"Config file to use (default: {config_path()})",
    )
    common.add_argument(
        "--log-level",
        dest="log_level",
        default=argparse.SUPPRESS,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help=f"Log verbosity (default: INFO, or ${ENV_LOG_LEVEL})",
    )
    common.add_argument(
        "--log-file",
        dest="log_file",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"Log file (default: {default_log_path()})",
    )

    parser = argparse.ArgumentParser(
        prog="aps-tui",
        parents=[common],
        description="Terminal client for the AgentCore platform. Run with no arguments to start chatting.",
    )
    parser.add_argument("--version", action="version", version=f"aps-tui {__version__}")
    parser.add_argument(
        "-p",
        "--print",
        dest="print_prompt",
        nargs="?",
        const="",
        default=None,
        metavar="PROMPT",
        help=(
            "Pipe mode: send PROMPT (plus anything piped on stdin), print the answer to stdout, and exit. "
            "No local tools. Exit codes: 0 answered, 1 failed, 2 nothing sent, 3 paused waiting for you."
        ),
    )
    # Banner flags are on the root parser only: they affect the chat UI, which
    # is the no-subcommand path. A mutually exclusive group means
    # `--banner --no-banner` is rejected rather than silently resolved.
    banner_flags = parser.add_mutually_exclusive_group()
    banner_flags.add_argument(
        "--banner",
        dest="banner",
        action="store_true",
        default=None,
        help="Replay the startup banner, even if it has already been shown for this version",
    )
    banner_flags.add_argument(
        "--no-banner",
        dest="banner",
        action="store_false",
        default=None,
        help="Suppress the startup banner for this run (set `banner = false` in the config file to disable it permanently)",
    )
    tool_flags = parser.add_mutually_exclusive_group()
    tool_flags.add_argument(
        "--local-tools",
        dest="local_tools",
        action="store_true",
        default=None,
        help="Let the agent run commands and read/write files on this machine (each call is approved first). This is the default.",
    )
    tool_flags.add_argument(
        "--no-local-tools",
        dest="local_tools",
        action="store_false",
        default=None,
        help="Do not offer the agent any tools that run on this machine (set `local_tools = false` in the config file to make it permanent)",
    )
    # NB: no `parser.set_defaults()` for the shared dests. `set_defaults`
    # rewrites `action.default` on every matching action, and `parents=[common]`
    # shares those Action *instances* with the subparsers — so setting a default
    # here would replace SUPPRESS with None and reintroduce the clobbering this
    # is designed to avoid. `_normalise` fills the gaps after parsing instead.

    subparsers = parser.add_subparsers(dest="command")

    login = subparsers.add_parser("login", parents=[common], help="Sign in through the browser, or store an API key")
    login.add_argument(
        "--sso",
        action="store_true",
        help="Sign in through the browser instead of pasting an API key. Gets a real session, so tools, memory and conversations work.",
    )
    login.add_argument(
        "--api-key",
        dest="api_key",
        default=None,
        help="API key value. Omit to be prompted without echo, which keeps it out of your shell history.",
    )

    subparsers.add_parser("logout", parents=[common], help="Remove stored credentials for this deployment")
    subparsers.add_parser("status", parents=[common], help="Show resolved configuration and check connectivity")

    return parser


def _print_error(exc: AgentCoreTuiError) -> None:
    print(f"error: {exc.message}", file=sys.stderr)
    if exc.hint:
        print(f"  {exc.hint}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Credential store
# ---------------------------------------------------------------------------
#
# Chosen and unlocked here, before any command reads a credential, because the
# encrypted file needs a passphrase and `getpass` cannot run inside Textual.

#: Attempts allowed at an unlock or a new-passphrase confirmation.
PASSPHRASE_ATTEMPTS = 3


def _interactive() -> bool:
    """True when a passphrase can be asked for.

    Not just "stdin is a terminal": ``getpass`` reads the controlling terminal
    directly, so ``cat file | aps-tui -p ...`` can still ask while stdin is a
    pipe.
    """
    if sys.stdin.isatty():
        return True
    try:
        with open("/dev/tty", encoding="utf-8"):
            return True
    except OSError:
        return False


def _ask(prompt: str) -> str:
    """A hidden prompt. EOF means the user is not there to answer."""
    try:
        return getpass.getpass(prompt)
    except EOFError:
        raise ConfigError("No passphrase given.") from None


def _prepare_credential_store(args: argparse.Namespace, *, create: bool) -> None:
    """Select the OS keyring or the encrypted file, unlocking the file if needed.

    ``create`` says whether this command is about to store a credential, and so
    may ask for a new passphrase when no file exists yet. Commands that only
    read leave a missing file alone: there is nothing in it to read.
    """
    preference = resolve_store_preference(args.config_file)
    if preference is StorePreference.KEYRING or (preference is StorePreference.AUTO and keyring_store.os_keyring_available()):
        keyring_store.use_os_keyring()
        return

    path = keyring_store.credential_file_path()
    if path.exists():
        keyring_store.use_file_store(None, locked_reason=f"{path} is locked: run aps-tui in a terminal to enter its passphrase")
        if _interactive():
            keyring_store.use_file_store(_unlock_credential_file(path))
        return

    keyring_store.use_file_store(None)
    if create:
        _create_credential_file(path, automatic=preference is StorePreference.AUTO)


def _unlock_credential_file(path: Path) -> CredentialFile:
    for attempt in range(1, PASSPHRASE_ATTEMPTS + 1):
        passphrase = _ask(f"Passphrase for {path}: ")
        try:
            return CredentialFile.unlock(path, passphrase)
        except WrongPassphraseError:
            if attempt < PASSPHRASE_ATTEMPTS:
                print("That passphrase does not open it. Try again.", file=sys.stderr)
    raise ConfigError(
        "That passphrase does not open the credential file.",
        hint=f"Forgotten it? Delete {path} and sign in again; what it held is lost.",
    )


def _create_credential_file(path: Path, *, automatic: bool) -> None:
    """Ask for a new passphrase and make the (still unwritten) file active."""
    if not _interactive():
        raise ConfigError(
            "No OS keyring is available, and the encrypted credential file needs a passphrase.",
            hint="Run this from an interactive terminal, or set AGENTCORE_API_KEY instead of signing in.",
        )
    if automatic:
        print("No OS keyring was found on this machine, so aps-tui will keep your")
        print(f"credentials in an encrypted file: {path}")
    print("Choose a passphrase for it. You will be asked for it each time aps-tui starts,")
    print("and it is not saved anywhere, so there is no way to recover it.\n")
    for _ in range(PASSPHRASE_ATTEMPTS):
        first = _ask("New passphrase: ")
        if not first:
            print("The passphrase cannot be empty.", file=sys.stderr)
            continue
        if _ask("Repeat it: ") != first:
            print("Those did not match. Try again.", file=sys.stderr)
            continue
        print()
        keyring_store.use_file_store(CredentialFile.create(path, first))
        return
    raise ConfigError("No passphrase was set, so nothing can be stored.")


def _describe_store() -> str:
    if not keyring_store.using_file_store():
        return "OS keyring"
    path = keyring_store.credential_file_path()
    if keyring_store.file_store_unlocked():
        return f"encrypted file ({path})"
    return f"encrypted file ({path}, {'locked' if path.exists() else 'not created yet'})"


def _command_login(args: argparse.Namespace) -> int:
    if getattr(args, "sso", False):
        return _command_login_sso(args)
    return _command_login_api_key(args)


def _command_login_sso(args: argparse.Namespace) -> int:
    """Sign in through the browser using app-api's device-authorization flow.

    No local HTTP server and no redirect: the client polls. That is what makes
    it work from a container or over SSH, where a loopback redirect cannot be
    received and Cognito would refuse a variable port anyway.
    """
    import asyncio

    from .client.device_auth import DeviceAuthClient

    config = resolve_config(base_url=args.base_url, config_file=args.config_file, use_keyring=False)
    if not config.base_url:
        print(f"error: no base URL. Pass --base-url, or set {ENV_BASE_URL}.", file=sys.stderr)
        return 2

    # Before the browser opens, not after: finding out there is nowhere to keep
    # the session once the user has approved it would waste the sign-in.
    _prepare_credential_store(args, create=True)

    async def run() -> int:
        async with DeviceAuthClient(config.base_url) as client:
            authorization = await client.authorize()

            print(f"Signing in to {config.base_url}\n")
            print(f"  Your code:  {authorization.user_code}")
            print(f"  Open:       {authorization.verification_uri_complete}\n")
            # Printed before any attempt to launch a browser, and
            # unconditionally: launching fails silently on headless hosts, over
            # SSH, and in some WSL setups, and the URL is the only way through.
            if _try_open_browser(authorization.verification_uri_complete):
                print("Opened your browser. ", end="")
            print("Check that the code in your browser matches, then choose Continue.")
            print("Waiting for you to approve the sign-in...")

            try:
                session = await client.poll_for_session(authorization, on_progress=_print_countdown)
            except KeyboardInterrupt:
                # The grant expires on its own, so there is nothing to clean up
                # server-side. Say so rather than leaving the user wondering.
                print("\naborted; the code will expire on its own", file=sys.stderr)
                return 130
            finally:
                _clear_countdown()

        save_session_to_keyring(config.base_url, session.session)
        written = write_config_file({"base_url": config.base_url}, args.config_file)
        who = session.username or session.user_id or "your account"
        print(f"Signed in as {who}.")
        print(f"Session stored in {keyring_store.describe_backend()}; valid for about {session.expires_in // 3600} hours of inactivity.")
        print(f"Wrote base URL to {written}.")
        print("Run `aps-tui` to start chatting.")
        return 0

    return asyncio.run(run())


def _try_open_browser(url: str) -> bool:
    """Best-effort browser launch. Never raises, and never blocks the flow."""
    import webbrowser

    try:
        return webbrowser.open(url)
    except Exception:  # pragma: no cover - platform dependent
        return False


def _print_countdown(_wait_seconds: int, remaining_seconds: int) -> None:
    """Overwrite one line with the time left, so polling is visibly alive."""
    print(f"\r  {remaining_seconds // 60}m {remaining_seconds % 60:02d}s left to approve...  ", end="", flush=True)


def _clear_countdown() -> None:
    print("\r" + " " * 44 + "\r", end="", flush=True)


def _command_login_api_key(args: argparse.Namespace) -> int:
    config = resolve_config(base_url=args.base_url, config_file=args.config_file, use_keyring=False)
    if not config.base_url:
        print(
            f"error: no base URL. Pass --base-url, or set {ENV_BASE_URL}.",
            file=sys.stderr,
        )
        return 2

    api_key = args.api_key
    if not api_key:
        print(f"Paste the API key for {config.base_url} (input hidden).")
        print("Create one in the web app under Settings -> API Keys; it is shown only once.")
        try:
            api_key = getpass.getpass("API key: ")
        except (EOFError, KeyboardInterrupt):
            print("\naborted", file=sys.stderr)
            return 130

    api_key = api_key.strip()
    if not api_key:
        print("error: empty API key", file=sys.stderr)
        return 2

    _prepare_credential_store(args, create=True)
    save_key_to_keyring(config.base_url, api_key)
    written = write_config_file({"base_url": config.base_url}, args.config_file)
    print(f"Stored key for {config.base_url} in {keyring_store.describe_backend()}.")
    print(f"Wrote base URL to {written}.")
    print("Run `aps-tui` to start chatting.")
    return 0


#: How long `logout` waits for the server before removing the local copy anyway.
_LOGOUT_TIMEOUT_SECONDS = 10.0


def _command_logout(args: argparse.Namespace) -> int:
    """End the stored session on the server, then remove every local credential.

    A stored session is first presented to ``POST /auth/logout`` as
    ``Authorization: BFF <sealed>``. app-api deletes the session row behind it
    and revokes its Cognito refresh token, so the session stops working
    everywhere, not only on this machine.

    The server call is best effort. If it cannot be reached or refuses, the
    local copy is still removed and the user is told the server-side session
    will lapse on its own (its idle timeout or absolute lifetime). Logging out
    must never leave the credential on disk because the network was down.

    An API key is only removed locally. Keys are revoked from the web app.
    """
    config = resolve_config(base_url=args.base_url, config_file=args.config_file, use_keyring=False)
    if not config.base_url:
        print(f"error: no base URL. Pass --base-url, or set {ENV_BASE_URL}.", file=sys.stderr)
        return 2

    _prepare_credential_store(args, create=False)
    removed_any = False

    sealed, _unavailable = load_session_from_keyring(config.base_url)
    if sealed:
        _end_server_session(config.base_url, sealed)

    if delete_session_from_keyring(config.base_url):
        print(f"Removed the stored session for {config.base_url}.")
        removed_any = True

    if delete_key_from_keyring(config.base_url):
        print(f"Removed the stored API key for {config.base_url}.")
        removed_any = True

    if not removed_any:
        print(f"Nothing stored for {config.base_url}.")
        return 1
    return 0


def _end_server_session(base_url: str, sealed: str) -> bool:
    """Ask app-api to end the session. Prints the outcome; never raises.

    Redirects are not followed: a redirect would carry the session header to
    wherever it pointed.
    """
    # Lazily, like `login`'s client: the client package imports the whole
    # stream and catalog stack, which `logout` has no use for.
    from .client.endpoints import Endpoints

    url = Endpoints(base_url).auth_logout
    try:
        response = httpx.post(
            url,
            headers={
                "Authorization": f"BFF {sealed}",
                "Accept": "application/json",
                "User-Agent": f"aps-tui/{__version__}",
            },
            timeout=_LOGOUT_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        print(
            f"Could not reach {url} ({type(exc).__name__}); the session will expire on its own.",
            file=sys.stderr,
        )
        return False
    if response.is_success:
        print("Signed out on the server.")
        return True
    print(
        f"The server answered HTTP {response.status_code} to sign-out; the session will expire on its own.",
        file=sys.stderr,
    )
    return False


def _describe_key(config: Config) -> str:
    if not config.api_key:
        return "missing"
    source = "config file (plain text)" if config.api_key_from_plaintext_file else "env or credential store"
    # Never print the key itself, not even partially.
    return f"present ({len(config.api_key)} chars, from {source})"


def _describe_session(base_url: str) -> str:
    """Whether a sealed session is held. Presence only — see the probe's note."""
    sealed, unavailable = load_session_from_keyring(base_url)
    if sealed:
        return f"present ({len(sealed)} chars, in {keyring_store.describe_backend()})"
    return f"none ({unavailable})" if unavailable else "none"


def _describe_updates(config: Config) -> str:
    """One line on whether a newer release exists. Uses the day-old cache."""
    import asyncio

    from . import update

    if not config.update_check:
        return "not checked (update_check = false)"
    repo = update.resolve_repo(config.update_repo, update.detect_installation())
    if repo is None:
        return "unknown source (not a `uv tool install` from a release; see update_repo)"
    result = asyncio.run(update.check(repo))
    if result.latest is None:
        return f"could not check ({result.error})"
    newer = result.newer_than(__version__)
    if newer is None:
        return f"up to date (latest release in {repo} is {result.latest.version})"
    return f"{newer.version} available from {repo}; `/update` in chat installs it"


def _command_status(args: argparse.Namespace) -> int:
    _prepare_credential_store(args, create=False)
    config = resolve_config(base_url=args.base_url, model_id=args.model_id, config_file=args.config_file)
    print(f"aps-tui {__version__}")
    print(f"config file : {args.config_file or config_path()}")
    print(f"base URL    : {config.base_url or 'missing'}")
    print(f"credential  : {config.credential_source.label}")
    print(f"stored in   : {_describe_store()}")
    print(f"API key     : {_describe_key(config)}")
    print(f"session     : {_describe_session(config.base_url) if config.base_url else 'none'}")
    print(f"model       : {config.model_id}")
    print(f"max tokens  : {config.max_tokens:,}")
    print(f"log file    : {log_path(args.log_file)}")
    print(f"log content : {'yes' if content_logging_enabled() else f'no (set {ENV_LOG_CONTENT}=1)'}")
    if config.keyring_unavailable_reason:
        print(f"keyring     : unavailable ({config.keyring_unavailable_reason})")
        if not keyring_store.using_file_store():
            # The variable's NAME (config.ENV_API_KEY), never a key value.
            print("              set AGENTCORE_API_KEY in your environment instead")

    print(f"updates     : {_describe_updates(config)}")

    if not config.base_url:
        return 1

    url = f"{config.base_url.rstrip('/')}{HEALTH_PATH}"
    try:
        response = httpx.get(url, timeout=10.0, follow_redirects=True)
        print(f"health      : HTTP {response.status_code} from {url}")
    except httpx.HTTPError as exc:
        print(f"health      : unreachable ({type(exc).__name__}: {exc})")
        return 1

    return 0 if config.is_complete else 1


def _command_chat(args: argparse.Namespace) -> int:
    # Imported lazily so `login`/`status` do not pay Textual's import cost.
    from .app import ChatApp

    # `--banner` both enables and forces: asking for it implies wanting to see
    # it now, not "enable it for the next version bump".
    banner = getattr(args, "banner", None)
    from .screens.setup import RESTART

    force_banner = banner is True
    _prepare_credential_store(args, create=False)
    while True:
        config = resolve_config(
            base_url=args.base_url,
            model_id=args.model_id,
            config_file=args.config_file,
            banner=banner,
            force_banner=force_banner,
            local_tools=getattr(args, "local_tools", None),
        )
        if (
            not config.is_complete
            and keyring_store.using_file_store()
            and not keyring_store.file_store_unlocked()
            and not keyring_store.credential_file_path().exists()
        ):
            # First-run setup is about to collect a credential and has nowhere
            # to put it. Ask for the passphrase now, while the terminal is
            # still ours; inside the app there is no way to.
            _create_credential_file(keyring_store.credential_file_path(), automatic=True)
        result = ChatApp(config, config_file=args.config_file).run()
        if isinstance(result, UpdateRequest):
            return _install_update(result)
        if result != RESTART:
            return 0
        # First-run setup stored a base URL and a credential; start again from
        # them. The banner was already shown (or already seen), so not again.
        force_banner = False


def _install_update(request: UpdateRequest) -> int:
    """Run uv to install ``request``, then start the new version in this terminal.

    Done here, after the app has exited, so uv's output reaches a normal
    terminal and the new code is loaded by a fresh process: a running Python
    cannot swap its own modules.
    """
    import subprocess

    print(f"Updating aps-tui {__version__} -> {request.release.version}\n  {' '.join(request.command)}\n", flush=True)
    try:
        completed = subprocess.run(list(request.command), check=False)
    except OSError as exc:
        print(f"error: could not run uv: {exc}", file=sys.stderr)
        return 1
    if completed.returncode != 0:
        print(f"error: uv exited with status {completed.returncode}; aps-tui was not updated.", file=sys.stderr)
        print(f"  Release notes and the wheel: {request.release.page_url}", file=sys.stderr)
        return 1

    print(f"\nUpdated to {request.release.version}. Notes: {request.release.page_url}")
    entrypoint = Path(sys.argv[0])
    if sys.platform == "win32" or not entrypoint.is_file():
        # Windows has no exec that replaces the process in place, and without
        # a real entrypoint path there is nothing safe to exec.
        print("Start aps-tui again to use it.")
        return 0
    print("Restarting...\n", flush=True)
    # The same command line, so flags such as --base-url survive the restart.
    os.execv(str(entrypoint), [str(entrypoint), *sys.argv[1:]])
    return 0  # pragma: no cover - execv does not return


def _read_piped_stdin() -> str | None:
    """Whatever was piped in, or None when stdin is a terminal.

    Read as bytes and decoded leniently: piped input is often a log or a build
    output, and one stray byte should not fail the whole run.
    """
    if sys.stdin is None or sys.stdin.isatty():
        return None
    return sys.stdin.buffer.read().decode("utf-8", errors="replace")


def _command_print(args: argparse.Namespace) -> int:
    """Pipe mode: one turn, the answer on stdout, then exit."""
    import asyncio
    import os

    from . import pipe

    if args.command is not None:
        print(f"error: -p/--print cannot be combined with `{args.command}`.", file=sys.stderr)
        return pipe.EXIT_USAGE
    if args.local_tools is True:
        print("error: --local-tools is not available with -p/--print.", file=sys.stderr)
        print("  Nothing in pipe mode can approve a local tool call. Use `aps-tui` for those.", file=sys.stderr)
        return pipe.EXIT_USAGE

    prompt = pipe.compose_prompt(args.print_prompt, _read_piped_stdin())
    if not prompt:
        print('error: no prompt. Pass one (`aps-tui -p "..."`) or pipe text on stdin.', file=sys.stderr)
        return pipe.EXIT_USAGE

    _prepare_credential_store(args, create=False)
    config = resolve_config(base_url=args.base_url, model_id=args.model_id, config_file=args.config_file, local_tools=False)
    if not config.is_complete:
        print(f"error: not configured: no {' and '.join(config.missing())}.", file=sys.stderr)
        if config.keyring_unavailable_reason:
            print(f"  {config.keyring_unavailable_reason}", file=sys.stderr)
        print("  Run `aps-tui login --sso --base-url https://your-host/api`, or set AGENTCORE_API_KEY.", file=sys.stderr)
        return pipe.EXIT_USAGE

    code = asyncio.run(pipe.run_pipe(config, prompt, out=sys.stdout, err=sys.stderr))
    if code == pipe.EXIT_BROKEN_PIPE:
        # The reader is gone. Point stdout at /dev/null so the interpreter's
        # final flush does not print a BrokenPipeError traceback on exit.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)
    return code


def _normalise(args: argparse.Namespace) -> argparse.Namespace:
    """Fill in attributes that ``argparse.SUPPRESS`` left unset.

    Shared flags default to SUPPRESS so a subcommand cannot overwrite a value
    given before it; the cost is that absent flags have no attribute at all.
    """
    for name in ("base_url", "model_id", "config_file", "api_key", "command", "log_level", "log_file", "banner", "local_tools", "print_prompt"):
        if not hasattr(args, name):
            setattr(args, name, None)
    return args


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``aps-tui`` console script."""
    parser = _build_parser()
    args = _normalise(parser.parse_args(argv))

    # Configure before anything else so startup failures are captured. Logging
    # goes to a file, never the terminal — this is a full-screen app.
    configure_logging(level=args.log_level, path=args.log_file)

    handlers = {
        "login": _command_login,
        "logout": _command_logout,
        "status": _command_status,
        None: _command_chat,
    }
    handler = _command_print if args.print_prompt is not None else handlers[args.command]

    try:
        return handler(args)
    except AgentCoreTuiError as exc:
        _print_error(exc)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
