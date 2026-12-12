from app.store import Store


def test_add_returns_a_slug_and_get_returns_the_url():
    store = Store()
    slug = store.add("https://example.com/a")
    assert len(slug) == 6
    assert store.get(slug) == "https://example.com/a"


def test_get_returns_none_for_an_unknown_slug():
    assert Store().get("nothing") is None


def test_a_collision_is_retried_until_the_slug_is_free():
    candidates = iter(["dup", "dup", "uniq"])
    store = Store(slugger=lambda length: next(candidates))
    assert store.add("https://example.com/1") == "dup"
    assert store.add("https://example.com/2") == "uniq"
    assert store.get("dup") == "https://example.com/1"
