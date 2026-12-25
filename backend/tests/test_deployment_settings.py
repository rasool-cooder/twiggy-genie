from urllib.parse import parse_qs, urlsplit

from app.config import Settings
from app.services.agent import _format_agent_error, _unwrap_exception_leaves


def test_neon_url_uses_psycopg_and_requires_ssl():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://user:password@ep.example.neon.tech/twiggy",
    )

    parsed = urlsplit(settings.database_url)
    assert parsed.scheme == "postgresql+psycopg"
    assert parse_qs(parsed.query)["sslmode"] == ["require"]


def test_neon_url_preserves_ssl_mode_and_replaces_disabled_ssl():
    secure = Settings(
        _env_file=None,
        database_url="postgresql://user:password@ep.example.neon.tech/twiggy?sslmode=verify-full",
    )
    disabled = Settings(
        _env_file=None,
        database_url="postgresql://user:password@ep.example.neon.tech/twiggy?sslmode=disable",
    )

    assert parse_qs(urlsplit(secure.database_url).query)["sslmode"] == ["verify-full"]
    assert parse_qs(urlsplit(disabled.database_url).query)["sslmode"] == ["require"]


def test_local_postgres_url_does_not_require_ssl():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://twiggy:password@db:5432/twiggy_genie",
    )

    parsed = urlsplit(settings.database_url)
    assert parsed.scheme == "postgresql+psycopg"
    assert not parse_qs(parsed.query)


def test_mcp_default_uses_runtime_port(monkeypatch):
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.delenv("MCP_SERVER_URL", raising=False)

    settings = Settings(_env_file=None)

    assert settings.mcp_server_url == "http://127.0.0.1:10000/mcp"


def test_gemini_model_and_api_version_are_configurable(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_VERSION", raising=False)
    defaults = Settings(_env_file=None)
    assert defaults.gemini_model == "gemini-3.5-flash-lite"
    assert defaults.gemini_api_version == ""

    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash")
    monkeypatch.setenv("GEMINI_API_VERSION", "v1beta")
    configured = Settings(_env_file=None)
    assert configured.gemini_model == "gemini-3.5-flash"
    assert configured.gemini_api_version == "v1beta"


def test_taskgroup_exception_unwrapping_and_secret_redaction():
    fake_api_key = "AIzaSyFAKEKEY1234567890abcdefg"
    fake_bearer = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.fake.sig"
    inner = RuntimeError(
        f"404 NOT_FOUND for ?key={fake_api_key} with Authorization: Bearer {fake_bearer}"
    )
    outer = ExceptionGroup("unhandled errors in a TaskGroup", [ExceptionGroup("nested", [inner])])

    leaves = _unwrap_exception_leaves(outer)
    assert len(leaves) == 1
    assert leaves[0] is inner

    log_detail, user_msg = _format_agent_error(outer, (fake_api_key, fake_bearer))
    assert "TaskGroup" not in log_detail
    assert "TaskGroup" not in user_msg
    assert "RuntimeError: 404 NOT_FOUND" in log_detail
    assert fake_api_key not in log_detail
    assert fake_bearer not in log_detail
    assert fake_api_key not in user_msg
    assert fake_bearer not in user_msg
    assert "[REDACTED]" in log_detail
    assert "[REDACTED]" in user_msg
