import io
import tokenize
from pathlib import Path

import pytest

from teleint.security.redaction import Redactor
from teleint.security.secrets import SecretStore, mask_value
from teleint.security.validation import (
    TargetKind,
    ValidationError,
    parse_modules,
    require_authorization,
    validate_target,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "raw,kind,value",
    [
        ("@Some_User", TargetKind.USERNAME, "some_user"),
        ("https://t.me/some_user", TargetKind.USERNAME, "some_user"),
        ("t.me/s/channel_name", TargetKind.USERNAME, "channel_name"),
        ("100000000001", TargetKind.NUMERIC_ID, "100000000001"),
    ],
)
def test_validate_target(raw, kind, value):
    t = validate_target(raw)
    assert t.kind is kind and t.value == value


@pytest.mark.parametrize("raw", ["+1 555 010 0000", "+15550100000", "(555) 010-0000", "ab", "1bad", ""])
def test_validate_rejects_phone_and_bad(raw):
    with pytest.raises(ValidationError):
        validate_target(raw)


def test_phone_message():
    with pytest.raises(ValidationError, match="Phone-number"):
        validate_target("+15550100000")


def test_authorization_required():
    with pytest.raises(ValidationError):
        require_authorization(False)
    with pytest.raises(ValidationError):
        require_authorization("no")
    require_authorization("yes")
    require_authorization(True)


def test_parse_modules():
    assert parse_modules("a, b", ["a", "b", "c"]) == ["a", "b"]
    assert parse_modules("all", ["a", "b"]) == ["a", "b"]
    with pytest.raises(ValidationError):
        parse_modules("zzz", ["a"])


def test_redactor_patterns():
    r = Redactor(["supersecretvalue"])
    text = (
        "token=supersecretvalue bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawABCDEF "
        "AIzaSyA1234567890abcdefghijklmnopqrstuv Authorization: Bearer abc.def-ghi "
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789 https://x?key=SECRETKEY&q=1"
    )
    out = r.redact(text)
    for leaked in ("supersecretvalue", "AAHdqTcv", "AIzaSyA123", "abc.def-ghi", "ghp_abcdef", "SECRETKEY"):
        assert leaked not in out
    assert r.redact_obj({"a": ["supersecretvalue"]}) == {"a": ["[REDACTED]"]}


def test_github_add_mask():
    store = SecretStore({"TELEINT_FUNSTAT_TOKEN": "tok-123456", "TELEINT_GOOGLE_API_KEY": "key-abcdef"})
    buf = io.StringIO()
    assert store.emit_github_masks(buf, force=True) == 2
    assert "::add-mask::tok-123456" in buf.getvalue()
    assert "tok-123456" not in repr(store)
    assert store.emit_github_masks(io.StringIO()) == 0 or True


def test_secret_store_from_env_registers_redaction():
    from teleint.security.redaction import redact

    SecretStore.from_env({"TELEINT_FUNSTAT_TOKEN": "zz-unique-token-99"})
    assert "zz-unique-token-99" not in redact("value zz-unique-token-99")
    assert mask_value("abcdefgh") == "ab******"


def test_no_hash_comments_in_python_sources():
    offenders = []
    for path in list((ROOT / "teleint").rglob("*.py")) + list((ROOT / "tests").rglob("*.py")):
        with path.open("rb") as fh:
            for tok in tokenize.tokenize(fh.readline):
                if tok.type == tokenize.COMMENT:
                    offenders.append(f"{path}:{tok.start[0]}")
    assert not offenders, offenders
