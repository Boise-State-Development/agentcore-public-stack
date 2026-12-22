"""Update detection, the `/update` command, and installing after the app exits."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from aps_tui import __version__, cli, update
from aps_tui.config import ENV_UPDATE_CHECK, resolve_config
from aps_tui.errors import ConfigError
from aps_tui.update import CheckResult, Installation, Release, UpdateRequest, is_newer

from .conftest import build_app, make_config, ok_handler, rendered_text

#: Captured at import, before conftest swaps it for an offline stub.
REAL_FETCH = update.fetch_latest

REPO = "some-fork/agentcore-public-stack"
NEWER = "99.0.0"


def release(version: str = NEWER) -> Release:
    return Release(
        version=version,
        wheel_url=f"https://github.com/{REPO}/releases/download/v{version}/aps_tui-{version}-py3-none-any.whl",
        page_url=f"https://github.com/{REPO}/releases/tag/v{version}",
    )


class TestVersions:
    @pytest.mark.parametrize(
        ("candidate", "current", "expected"),
        [
            ("1.42.0", "1.41.0", True),
            ("1.41.1", "1.41.0", True),
            ("2.0.0", "1.99.99", True),
            ("1.10.0", "1.9.0", True),  # numeric, not lexical
            ("1.41.0", "1.41.0", False),
            ("1.40.0", "1.41.0", False),
            ("1.41.0", "1.41.0-rc.1", True),  # a release beats its pre-release
            ("1.41.0-rc.2", "1.41.0-rc.10", False),
            ("v1.42.0", "1.41.0", True),
            ("nightly", "1.41.0", False),  # unparseable is never "newer"
            ("1.42.0", "dev", False),
        ],
    )
    def test_is_newer(self, candidate: str, current: str, expected: bool) -> None:
        assert is_newer(candidate, current) is expected


class TestInstallation:
    def _receipt(self, tmp_path: Path, url: str) -> Path:
        (tmp_path / "uv-receipt.toml").write_text(f'[tool]\nrequirements = [{{ name = "aps-tui", url = "{url}" }}]\n', encoding="utf-8")
        return tmp_path

    def test_repo_comes_from_the_release_url_uv_recorded(self, tmp_path: Path) -> None:
        prefix = self._receipt(tmp_path, f"https://github.com/{REPO}/releases/download/v1.41.0/aps_tui-1.41.0-py3-none-any.whl")
        found = update.detect_installation(prefix, which=lambda _: "/usr/bin/uv")
        assert found.repo == REPO
        assert found.can_self_update

    def test_a_local_wheel_has_a_receipt_but_no_repo(self, tmp_path: Path) -> None:
        prefix = self._receipt(tmp_path, "file:///tmp/aps_tui-1.41.0-py3-none-any.whl")
        found = update.detect_installation(prefix, which=lambda _: "/usr/bin/uv")
        assert found.receipt is not None and found.repo is None

    def test_no_receipt_means_not_a_uv_tool_install(self, tmp_path: Path) -> None:
        found = update.detect_installation(tmp_path, which=lambda _: "/usr/bin/uv")
        assert found.receipt is None and not found.can_self_update

    def test_no_uv_on_path_cannot_self_update(self, tmp_path: Path) -> None:
        prefix = self._receipt(tmp_path, f"https://github.com/{REPO}/releases/download/v1/aps_tui-1-py3-none-any.whl")
        assert not update.detect_installation(prefix, which=lambda _: None).can_self_update

    def test_a_malformed_receipt_is_ignored(self, tmp_path: Path) -> None:
        (tmp_path / "uv-receipt.toml").write_text("not = [toml", encoding="utf-8")
        assert update.detect_installation(tmp_path, which=lambda _: None).receipt is None

    def test_config_overrides_the_receipt(self) -> None:
        installation = Installation(receipt=None, repo=REPO, uv=None)
        assert update.resolve_repo("me/mine", installation) == "me/mine"
        assert update.resolve_repo(None, installation) == REPO


def github(status: int = 200, body: dict[str, Any] | None = None, *, error: Exception | None = None) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/repos/{REPO}/releases/latest"
        if error:
            raise error
        return httpx.Response(status, json=body or {})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def latest_body(tag: str = "v1.42.0", wheel: str | None = "aps_tui-1.42.0-py3-none-any.whl") -> dict[str, Any]:
    assets = [{"name": "SHA256SUMS", "browser_download_url": "https://x/SHA256SUMS"}]
    if wheel:
        assets.append({"name": wheel, "browser_download_url": f"https://github.com/{REPO}/releases/download/{tag}/{wheel}"})
    return {"tag_name": tag, "html_url": f"https://github.com/{REPO}/releases/tag/{tag}", "assets": assets}


class TestFetchLatest:
    async def test_finds_the_wheel(self) -> None:
        result = await REAL_FETCH(REPO, client=github(body=latest_body()))
        assert result.latest == Release(
            version="1.42.0",
            wheel_url=f"https://github.com/{REPO}/releases/download/v1.42.0/aps_tui-1.42.0-py3-none-any.whl",
            page_url=f"https://github.com/{REPO}/releases/tag/v1.42.0",
        )

    @pytest.mark.parametrize(
        ("client", "reason"),
        [
            (lambda: github(404), "no published release"),
            (lambda: github(403), "rate-limiting"),
            (lambda: github(500), "HTTP 500"),
            (lambda: github(body=latest_body(wheel=None)), "has no aps_tui-1.42.0"),
            (lambda: github(body=latest_body(tag="nightly", wheel="aps_tui-nightly-py3-none-any.whl")), "not a version"),
            (lambda: github(body={"assets": []}), "unexpected answer"),
            (lambda: github(error=httpx.ConnectError("no route")), "could not reach GitHub"),
        ],
    )
    async def test_failures_are_reasons_not_exceptions(self, client: Any, reason: str) -> None:
        result = await REAL_FETCH(REPO, client=client())
        assert result.latest is None and result.error and reason in result.error


class TestCache:
    @pytest.fixture
    def calls(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        seen: list[str] = []

        async def fake(repo: str, *, client: object = None) -> CheckResult:
            seen.append(repo)
            return CheckResult(release())

        monkeypatch.setattr(update, "fetch_latest", fake)
        return seen

    async def test_a_second_check_within_a_day_uses_the_cache(self, calls: list[str]) -> None:
        first = await update.check(REPO, now=1000.0)
        second = await update.check(REPO, now=1000.0 + update.CACHE_SECONDS - 1)
        assert first.latest == second.latest == release()
        assert calls == [REPO]

    async def test_stale_forced_or_another_repo_asks_again(self, calls: list[str]) -> None:
        await update.check(REPO, now=1000.0)
        await update.check(REPO, now=1000.0 + update.CACHE_SECONDS + 1)
        await update.check(REPO, now=1000.0 + update.CACHE_SECONDS + 2, force=True)
        await update.check("other/repo", now=1000.0 + update.CACHE_SECONDS + 3)
        assert calls == [REPO, REPO, REPO, "other/repo"]

    async def test_a_failure_is_cached_too(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A host with no route to GitHub tries once a day, not every launch."""
        seen: list[str] = []

        async def failing(repo: str, *, client: object = None) -> CheckResult:
            seen.append(repo)
            return CheckResult(None, "could not reach GitHub (ConnectError)")

        monkeypatch.setattr(update, "fetch_latest", failing)
        await update.check(REPO, now=1000.0)
        cached = await update.check(REPO, now=1001.0)
        assert seen == [REPO]
        assert cached.latest is None and cached.error and "ConnectError" in cached.error


class TestConfig:
    def test_on_by_default_and_off_by_env_or_file(self, tmp_path: Path) -> None:
        config_file = tmp_path / "c.toml"
        assert resolve_config(config_file=config_file, env={}, use_keyring=False, session_probe=lambda _: False).update_check
        assert not resolve_config(config_file=config_file, env={ENV_UPDATE_CHECK: "0"}, use_keyring=False, session_probe=lambda _: False).update_check
        config_file.write_text('update_check = false\nupdate_repo = "me/fork"\n', encoding="utf-8")
        resolved = resolve_config(config_file=config_file, env={}, use_keyring=False, session_probe=lambda _: False)
        assert not resolved.update_check and resolved.update_repo == "me/fork"

    def test_a_malformed_repo_is_an_error(self, tmp_path: Path) -> None:
        config_file = tmp_path / "c.toml"
        config_file.write_text('update_repo = "https://github.com/me/fork"\n', encoding="utf-8")
        with pytest.raises(ConfigError):
            resolve_config(config_file=config_file, env={}, use_keyring=False, session_probe=lambda _: False)


# ---------------------------------------------------------------------------
# The chat screen
# ---------------------------------------------------------------------------


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A uv tool install from REPO, and a controllable answer from GitHub."""
    state: dict[str, Any] = {
        "installation": Installation(receipt=Path("/tools/aps-tui/uv-receipt.toml"), repo=REPO, uv="/usr/bin/uv"),
        "result": CheckResult(release()),
        "forced": [],
    }
    monkeypatch.setattr(update, "detect_installation", lambda: state["installation"])

    async def fake_check(repo: str, *, force: bool = False, now: float | None = None) -> CheckResult:
        state["forced"].append(force)
        return state["result"]

    monkeypatch.setattr(update, "check", fake_check)
    return state


async def settle(pilot: Any, app: Any) -> None:
    for _ in range(5):
        await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()


class TestStartupCheck:
    async def test_a_newer_release_is_announced_once(self, installed: dict[str, Any]) -> None:
        app = build_app(ok_handler(), config=make_config(update_check=True))
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, app)
            frame = rendered_text(app)
            assert f"aps-tui {NEWER} is available; you have {__version__}." in frame
            assert "/update installs it" in frame
        assert installed["forced"] == [False]  # the cached check, not a forced one

    async def test_up_to_date_says_nothing(self, installed: dict[str, Any]) -> None:
        installed["result"] = CheckResult(release(__version__))
        app = build_app(ok_handler(), config=make_config(update_check=True))
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, app)
            assert "is available" not in rendered_text(app)

    async def test_switched_off_never_checks(self, installed: dict[str, Any]) -> None:
        app = build_app(ok_handler(), config=make_config(update_check=False))
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, app)
        assert installed["forced"] == []


class TestUpdateCommand:
    async def test_installs_by_exiting_with_a_request(self, installed: dict[str, Any]) -> None:
        app = build_app(ok_handler())
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await app.chat._run_slash_command("update")
            await settle(pilot, app)
        assert installed["forced"] == [True]
        assert isinstance(app.return_value, UpdateRequest)
        assert app.return_value.command == ("/usr/bin/uv", "tool", "install", "--force", release().wheel_url)

    async def test_up_to_date(self, installed: dict[str, Any]) -> None:
        installed["result"] = CheckResult(release(__version__))
        app = build_app(ok_handler())
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await app.chat._run_slash_command("update")
            await settle(pilot, app)
            assert app.is_running
            assert any("is the latest release" in str(n.message) for n in app._notifications)

    async def test_not_a_uv_install_shows_the_command_instead(self, installed: dict[str, Any]) -> None:
        installed["installation"] = Installation(receipt=None, repo=None, uv=None)
        app = build_app(ok_handler(), config=make_config(update_repo=REPO))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await app.chat._run_slash_command("update")
            await settle(pilot, app)
            assert app.is_running
            frame = rendered_text(app).replace("\n", "")
            assert "uv tool install --force" in frame and f"aps_tui-{NEWER}-py3-none-any.whl" in frame

    async def test_no_known_source_says_how_to_fix_it(self, installed: dict[str, Any]) -> None:
        installed["installation"] = Installation(receipt=None, repo=None, uv="/usr/bin/uv")
        app = build_app(ok_handler())
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await app.chat._run_slash_command("update")
            await settle(pilot, app)
            assert "update_repo" in rendered_text(app)
        assert installed["forced"] == []

    async def test_a_failed_check_is_reported(self, installed: dict[str, Any]) -> None:
        installed["result"] = CheckResult(None, "could not reach GitHub (ConnectError)")
        app = build_app(ok_handler())
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await app.chat._run_slash_command("update")
            await settle(pilot, app)
            assert app.is_running
            assert any("ConnectError" in str(n.message) for n in app._notifications)


# ---------------------------------------------------------------------------
# Installing, after the app has exited
# ---------------------------------------------------------------------------


class TestInstall:
    @pytest.fixture
    def request_(self) -> UpdateRequest:
        return UpdateRequest(release=release(), command=("uv", "tool", "install", "--force", release().wheel_url))

    def test_success_restarts_with_the_same_arguments(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request_: UpdateRequest) -> None:
        import subprocess

        entry = tmp_path / "aps-tui"
        entry.write_text("#!/bin/sh\n", encoding="utf-8")
        ran: list[list[str]] = []
        execed: list[tuple[str, list[str]]] = []
        monkeypatch.setattr(subprocess, "run", lambda cmd, check: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0))
        monkeypatch.setattr(cli.os, "execv", lambda path, argv: execed.append((path, argv)))
        monkeypatch.setattr(sys, "argv", [str(entry), "--base-url", "https://h/api"])
        monkeypatch.setattr(sys, "platform", "linux")

        assert cli._install_update(request_) == 0
        assert ran == [list(request_.command)]
        assert execed == [(str(entry), [str(entry), "--base-url", "https://h/api"])]

    def test_failure_does_not_restart(self, monkeypatch: pytest.MonkeyPatch, request_: UpdateRequest, capsys: pytest.CaptureFixture[str]) -> None:
        import subprocess

        monkeypatch.setattr(subprocess, "run", lambda cmd, check: subprocess.CompletedProcess(cmd, 2))
        monkeypatch.setattr(cli.os, "execv", lambda *a: pytest.fail("must not restart after a failed install"))
        assert cli._install_update(request_) == 1
        assert "was not updated" in capsys.readouterr().err

    def test_windows_asks_for_a_manual_restart(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request_: UpdateRequest, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import subprocess

        entry = tmp_path / "aps-tui.exe"
        entry.write_text("", encoding="utf-8")
        monkeypatch.setattr(subprocess, "run", lambda cmd, check: subprocess.CompletedProcess(cmd, 0))
        monkeypatch.setattr(cli.os, "execv", lambda *a: pytest.fail("no exec on Windows"))
        monkeypatch.setattr(sys, "argv", [str(entry)])
        monkeypatch.setattr(sys, "platform", "win32")
        assert cli._install_update(request_) == 0
        assert "Start aps-tui again" in capsys.readouterr().out

    def test_the_chat_loop_hands_the_request_to_the_installer(self, monkeypatch: pytest.MonkeyPatch, request_: UpdateRequest) -> None:
        import aps_tui.app as app_module

        class FakeApp:
            def __init__(self, config: object, **kw: object) -> None:
                pass

            def run(self) -> UpdateRequest:
                return request_

        handed: list[UpdateRequest] = []
        monkeypatch.setattr(app_module, "ChatApp", FakeApp)
        monkeypatch.setattr(cli, "resolve_config", lambda **kw: make_config())
        monkeypatch.setattr(cli, "_install_update", lambda request: handed.append(request) or 0)
        assert cli.main([]) == 0
        assert handed == [request_]


class TestStatusLine:
    def test_reports_a_newer_release(self, installed: dict[str, Any]) -> None:
        line = cli._describe_updates(make_config(update_check=True))
        assert NEWER in line and "/update" in line

    def test_reports_switched_off(self) -> None:
        assert "update_check = false" in cli._describe_updates(make_config(update_check=False))
