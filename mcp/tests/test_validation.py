from reverse_proxy_mcp.validation import normalize_hostname, normalize_path


def test_normalize_hostname_accepts_and_normalizes_fqdn():
    assert normalize_hostname(" App.Lab.Test. ") == ("app.lab.test", None)


def test_normalize_hostname_rejects_invalid_values():
    for value in ("", "localhost", "127.0.0.1", "single", "-bad.lab.test", "a..lab.test"):
        hostname, error = normalize_hostname(value)
        assert hostname is None
        assert error


def test_normalize_path():
    assert normalize_path("") == ("/", None)
    assert normalize_path("/health") == ("/health", None)
    assert normalize_path("health")[0] is None
    assert normalize_path("/bad\npath")[0] is None
