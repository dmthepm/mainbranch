"""``mb ads`` read-only account summaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from typer.testing import CliRunner

from mb import connect as connect_mod
from mb.cli import app

runner = CliRunner()


def _local_secret_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "local-file")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    for provider in connect_mod.PROVIDERS:
        for env_var in provider.env_vars:
            monkeypatch.delenv(env_var, raising=False)


def _ready_meta_repo(tmp_path: Path, monkeypatch, *, include_business_id: bool = True) -> Path:
    _local_secret_env(monkeypatch, tmp_path)
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")
    repo = tmp_path / "biz"
    repo.mkdir()
    metadata_pairs = ["ad_account_id=act_123456789"]
    if include_business_id:
        metadata_pairs.append("business_id=biz_987654321")
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        account_label="Primary Meta",
        metadata_pairs=metadata_pairs,
    )
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    meta = config["providers"]["meta"]
    # A verified-ready Meta connection: the read-only smoke actually ran and
    # passed. `mb ads` reads live account facts only from that, so the fixture
    # has to record the provider call, not just the word "ready".
    meta["validation"] = {
        "state": "ready",
        "checked_at": "2026-05-13T00:00:00Z",
        "provider_verified": True,
        "verified_at": "2026-05-13T00:00:00Z",
        "summary": "Meta read-only account smoke passed.",
        "safe_to_share": True,
    }
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return repo


def test_ads_meta_summary_refuses_live_data_when_meta_is_unverified(
    tmp_path: Path, monkeypatch
) -> None:
    """An unverified Meta credential must not yield live ad account facts.

    The repair points at the agent vault route, never at the retired `mb connect`.
    """
    repo = _ready_meta_repo(tmp_path, monkeypatch)
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    # Metadata shaped the way releases through 0.5.2 wrote it: "ready", with no
    # record of a provider call.
    config["providers"]["meta"]["validation"] = {
        "state": "ready",
        "checked_at": "2026-05-13T00:00:00Z",
        "summary": "Meta read-only account smoke passed.",
        "safe_to_share": True,
    }
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["state"] == connect_mod.UNVERIFIED_STATE
    assert "op-exec run" in payload["next_actions"][0]
    assert "mb connect " not in json.dumps(payload["next_actions"])
    # No live account read happened.
    assert calls == []


def _fake_meta_runner(calls: list[list[str]]):
    def fake_run(
        args: list[str],
        cwd: Path | None = None,
        timeout: float = 5.0,
        *,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        calls.append(args)
        assert env is not None
        # Read only the checked keys so a failure never prints the whole environment.
        access_token = env.get("ACCESS_TOKEN")
        ad_account_id = env.get("AD_ACCOUNT_ID")
        business_id = env.get("BUSINESS_ID")
        assert access_token == "meta-secret-token"
        assert ad_account_id == "act_123456789"
        if business_id is not None:
            assert business_id == "biz_987654321"
        if args[:4] == ["meta", "-o", "json", "ads"] and args[4:6] == [
            "adaccount",
            "list",
        ]:
            stdout = json.dumps(
                {
                    "data": [
                        {
                            "id": "act_123456789",
                            "name": "Private account name",
                            "currency": "USD",
                            "timezone_name": "America/Los_Angeles",
                        }
                    ]
                }
            )
        elif args[:4] == ["meta", "-o", "json", "ads"] and args[4:6] == [
            "campaign",
            "list",
        ]:
            stdout = json.dumps(
                {
                    "data": [
                        {
                            "id": "111",
                            "name": "Spring private campaign",
                            "effective_status": "ACTIVE",
                        },
                        {
                            "id": "222",
                            "name": "Old private campaign",
                            "effective_status": "PAUSED",
                        },
                    ]
                }
            )
        elif args[:4] == ["meta", "-o", "json", "ads"] and args[4:6] == [
            "insights",
            "get",
        ]:
            stdout = json.dumps({"data": [{"spend": "123.45"}]})
        elif args[:4] == ["meta", "-o", "json", "ads"] and args[4:6] == [
            "dataset",
            "list",
        ]:
            stdout = json.dumps({"data": [{"id": "dataset-private"}]})
        else:
            raise AssertionError(f"unexpected Meta command: {args}")
        return {"ok": True, "returncode": 0, "stdout": stdout, "stderr": ""}

    return fake_run


def _repo_snapshot(repo: Path) -> dict[str, str]:
    return {
        str(path.relative_to(repo)): path.read_text(encoding="utf-8")
        for path in repo.rglob("*")
        if path.is_file()
    }


def test_ads_meta_summary_command_exists_and_reports_not_ready_without_probe(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")
    repo = tmp_path / "biz"
    repo.mkdir()
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["result_schema"]["name"] == "mainbranch.ads.meta.summary.v1"
    assert payload["mb_command"] == "mb ads meta summary --window 7d"
    assert payload["provider"] == "meta"
    assert payload["state"] == "not_connected"
    assert payload["readiness"]["repair_command"] == ""
    assert "op-exec run" in payload["readiness"]["repair"]
    assert payload["safe_to_share"] is False
    assert calls == []


def test_ads_meta_summary_ready_uses_read_only_commands_and_redacts_defaults(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _ready_meta_repo(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert [call[:6] for call in calls] == [
        ["meta", "-o", "json", "ads", "adaccount", "list"],
        ["meta", "-o", "json", "ads", "campaign", "list"],
        ["meta", "-o", "json", "ads", "insights", "get"],
        ["meta", "-o", "json", "ads", "dataset", "list"],
    ]
    assert all("create" not in " ".join(call).lower() for call in calls)
    assert all("update" not in " ".join(call).lower() for call in calls)
    assert all("delete" not in " ".join(call).lower() for call in calls)
    assert payload["ok"] is True
    assert payload["safe_to_share"] is False
    assert payload["privacy"]["raw_payload_written"] is False
    assert payload["privacy"]["tracked_files_written"] is False
    assert payload["privacy"]["account_ids_redacted"] is True
    assert payload["privacy"]["business_ids_redacted"] is True
    assert payload["account"]["ad_account_id"] == "<redacted>"
    assert payload["account"]["business_id"] == "<redacted>"
    assert payload["account"]["label"] == "Primary Meta"
    assert payload["account"]["currency"] == "USD"
    assert payload["account"]["timezone"] == "America/Los_Angeles"
    assert payload["campaigns"]["active_count"] == 1
    assert payload["campaigns"]["names"] == []
    assert payload["campaigns"]["names_redacted"] is True
    assert payload["spend"]["amount"] == "redacted"
    assert payload["spend"]["range_label"] == "recent spend 100-999"
    assert payload["datasets"]["state"] == "readable"
    assert "act_123456789" not in result.stdout
    assert "biz_987654321" not in result.stdout
    assert "Spring private campaign" not in result.stdout
    assert "123.45" not in result.stdout
    assert "meta-secret-token" not in result.stdout


def test_ads_meta_summary_skips_datasets_without_business_id(tmp_path: Path, monkeypatch) -> None:
    repo = _ready_meta_repo(tmp_path, monkeypatch, include_business_id=False)
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert [call[:6] for call in calls] == [
        ["meta", "-o", "json", "ads", "adaccount", "list"],
        ["meta", "-o", "json", "ads", "campaign", "list"],
        ["meta", "-o", "json", "ads", "insights", "get"],
    ]
    assert all(call[4:6] != ["dataset", "list"] for call in calls)
    assert payload["state"] == "ready"
    assert payload["datasets"] == {"state": "not_configured", "count": None}
    assert payload["campaigns"]["active_count"] == 1
    assert payload["spend"]["amount"] == "redacted"


def test_ads_meta_summary_includes_campaign_names_and_exact_spend_only_with_flags(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _ready_meta_repo(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(
        app,
        [
            "ads",
            "meta",
            "summary",
            "--repo",
            str(repo),
            "--include-campaign-names",
            "--include-exact-spend",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["privacy"]["campaign_names_included"] is True
    assert payload["privacy"]["exact_spend_included"] is True
    assert payload["safe_to_share"] is False
    assert payload["campaigns"]["names"] == ["Spring private campaign"]
    assert payload["campaigns"]["names_redacted"] is False
    assert payload["spend"]["amount"] == "123.45"
    assert "act_123456789" not in result.stdout
    assert "biz_987654321" not in result.stdout


def test_ads_meta_summary_supports_since_until_and_validates_windows(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _ready_meta_repo(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(
        app,
        [
            "ads",
            "meta",
            "summary",
            "--repo",
            str(repo),
            "--since",
            "2026-05-01",
            "--until",
            "2026-05-08",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["window"] == {
        "label": "2026-05-01..2026-05-08",
        "since": "2026-05-01",
        "until": "2026-05-08",
    }
    insights_call = next(call for call in calls if call[4:6] == ["insights", "get"])
    assert "--since" in insights_call
    assert "2026-05-01" in insights_call
    assert "--until" in insights_call
    assert "2026-05-08" in insights_call

    invalid = runner.invoke(
        app,
        [
            "ads",
            "meta",
            "summary",
            "--repo",
            str(repo),
            "--window",
            "365d",
            "--json",
        ],
    )

    assert invalid.exit_code == 2
    invalid_payload = json.loads(invalid.stdout)
    assert invalid_payload["state"] == "invalid_arguments"
    assert invalid_payload["result_status"] == "error"


def test_ads_meta_summary_does_not_write_raw_payloads_or_cache_files(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _ready_meta_repo(tmp_path, monkeypatch)
    before = _repo_snapshot(repo)
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 0
    assert _repo_snapshot(repo) == before
    assert not (repo / ".mb" / "ads").exists()
    assert not (repo / ".mb" / "cache").exists()


def _meta_env_route(monkeypatch, *, ad_account: str = "act_123456789") -> None:
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")
    monkeypatch.setenv("META_ACCESS_TOKEN", "meta-secret-token")
    if ad_account:
        monkeypatch.setenv("META_AD_ACCOUNT_ID", ad_account)
    else:
        monkeypatch.delenv("META_AD_ACCOUNT_ID", raising=False)
    monkeypatch.setenv("META_BUSINESS_ID", "biz_987654321")


def test_ads_meta_summary_reads_the_token_from_the_environment(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    _meta_env_route(monkeypatch)
    repo = tmp_path / "biz"
    repo.mkdir()
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["state"] == "ready"
    assert payload["readiness"]["command_source"] == "Meta Ads CLI (token from the environment)"
    assert calls and all(call[0] == "meta" for call in calls)
    # The token reaches the CLI only through its environment, never its arguments.
    assert all("meta-secret-token" not in " ".join(call) for call in calls)
    assert "meta-secret-token" not in result.stdout
    assert not (repo / ".mb").exists()


def test_ads_meta_summary_env_route_needs_the_ad_account(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    _meta_env_route(monkeypatch, ad_account="")
    repo = tmp_path / "biz"
    repo.mkdir()
    calls: list[list[str]] = []
    monkeypatch.setattr(connect_mod, "_run_command", _fake_meta_runner(calls))

    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["state"] == "missing_metadata"
    assert "META_AD_ACCOUNT_ID" in payload["readiness"]["repair"]
    assert calls == []


def test_ads_meta_summary_never_names_mb_connect(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    outputs = []
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")
    outputs.append(runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"]))
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "missing_cli")
    outputs.append(runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"]))
    _meta_env_route(monkeypatch)

    def failing_run(args: list[str], *rest: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "returncode": 1, "stdout": "", "stderr": "denied"}

    monkeypatch.setattr(connect_mod, "_run_command", failing_run)
    outputs.append(runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"]))

    states = [json.loads(out.stdout)["state"] for out in outputs]
    assert states == ["not_connected", "missing_cli", "read_failed"]
    for out in outputs:
        assert "mb connect" not in out.stdout.replace("`mb connect` is retired", "")


def test_ads_meta_summary_env_route_passes_a_minimal_environment(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    _meta_env_route(monkeypatch)
    monkeypatch.setenv("UNRELATED_CANARY", "must-not-reach-meta")
    repo = tmp_path / "biz"
    repo.mkdir()
    seen: list[set[str]] = []
    tokens: list[str | None] = []
    canary_keys: list[list[str]] = []
    token_keys: list[list[str]] = []

    def capture(args: list[str], *rest: Any, env: dict[str, str] | None = None, **kw: Any):
        assert env is not None
        seen.append(set(env))
        tokens.append(env.get("ACCESS_TOKEN"))
        # Record, never assert here: an assert inside the stub could be swallowed.
        canary_keys.append(sorted(k for k, v in env.items() if v == "must-not-reach-meta"))
        token_keys.append(sorted(k for k, v in env.items() if v == "meta-secret-token"))
        return {"ok": True, "returncode": 0, "stdout": json.dumps({"data": []}), "stderr": ""}

    monkeypatch.setattr(connect_mod, "_run_command", capture)
    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    assert result.exit_code == 0, result.stdout
    assert json.loads(result.stdout)["state"] == "ready"
    assert seen
    # No call saw the unrelated value under any key; the token sat only under ACCESS_TOKEN.
    assert canary_keys and all(keys == [] for keys in canary_keys)
    assert token_keys and all(keys == ["ACCESS_TOKEN"] for keys in token_keys)
    allowed = {"PATH", "HOME", "LANG", "LC_ALL", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"}
    allowed |= {"ACCESS_TOKEN", "AD_ACCOUNT_ID", "BUSINESS_ID"}
    # Every read-only call got the token, under the CLI's own variable name.
    assert tokens and all(token == "meta-secret-token" for token in tokens)
    for keys in seen:
        assert "UNRELATED_CANARY" not in keys
        assert "META_ACCESS_TOKEN" not in keys
        assert keys <= allowed


def test_ads_meta_summary_never_echoes_a_token_from_cli_errors(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    _meta_env_route(monkeypatch)
    repo = tmp_path / "biz"
    repo.mkdir()

    def leaky(args: list[str], *rest: Any, **kw: Any) -> dict[str, Any]:
        return {
            "ok": False,
            "returncode": 1,
            "stdout": "token meta-secret-token rejected",
            "stderr": "invalid meta-secret-token",
        }

    monkeypatch.setattr(connect_mod, "_run_command", leaky)
    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    payload = json.loads(result.stdout)
    assert payload["state"] == "read_failed"
    # The failure names only which calls failed, never the CLI's own text.
    assert payload["errors"] == [
        "Meta Ads read-only summary failed for: account, campaigns, insights, datasets"
    ]
    assert "meta-secret-token" not in result.output


def test_ads_meta_summary_env_route_checks_the_business_folder(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    _meta_env_route(monkeypatch)
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "missing_cli")
    repo = tmp_path / "biz"
    repo.mkdir()
    folders: list[Path] = []
    real = connect_mod.status_provider

    def spy(provider: str, folder: Path, *a: Any, **kw: Any) -> dict[str, Any]:
        folders.append(Path(folder).resolve())
        return real(provider, folder, *a, **kw)

    monkeypatch.setattr(connect_mod, "status_provider", spy)
    result = runner.invoke(app, ["ads", "meta", "summary", "--repo", str(repo), "--json"])

    payload = json.loads(result.stdout)
    assert payload["state"] == "missing_cli"
    assert folders == [repo.resolve()]
    assert "mb connect " not in result.stdout
