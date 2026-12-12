import string

from app.slug import ALPHABET, generate, is_valid


def test_generate_returns_the_requested_length():
    assert len(generate(7)) == 7
    assert len(generate()) == 6


def test_generate_is_url_safe():
    slug = generate(200)
    assert set(slug) <= set(ALPHABET)
    assert set(ALPHABET) <= set(string.ascii_letters + string.digits)


def test_is_valid_rejects_anything_that_is_not_a_slug():
    assert is_valid("abc123") is True
    assert is_valid("ab-c") is False
    assert is_valid("") is False
    assert is_valid(None) is False
