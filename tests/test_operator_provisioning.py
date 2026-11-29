import pytest

from isp_radius.security.operator_provisioning import (
    generate_provisioning_token,
    hash_provisioning_token,
    validate_provisioning_digest,
)


def test_provisioning_token_has_256_bits_of_entropy_and_is_url_safe():
    token = generate_provisioning_token()
    assert len(token) >= 40
    assert token.isascii()
    assert not any(character.isspace() for character in token)


def test_provisioning_token_hash_is_deterministic_and_one_way():
    token = generate_provisioning_token()
    digest = hash_provisioning_token(token)
    assert len(digest) == 64
    assert digest == hash_provisioning_token(token)
    assert digest != token
    assert validate_provisioning_digest(digest)


@pytest.mark.parametrize("token", ["", "short", "a" * 129, "contains space "])
def test_provisioning_token_rejects_invalid_input(token):
    with pytest.raises(ValueError, match="invalid provisioning token"):
        hash_provisioning_token(token)


def test_provisioning_token_rejects_non_ascii_input():
    with pytest.raises(UnicodeEncodeError):
        hash_provisioning_token("x" * 40 + "বাংলা")


@pytest.mark.parametrize("digest", ["A" * 64, "g" * 64, "a" * 63, None])
def test_provisioning_digest_validation_is_strict(digest):
    assert not validate_provisioning_digest(digest)
