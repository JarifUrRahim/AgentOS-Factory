from app.store import Store


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_an_expired_slug_is_gone_but_a_fresh_one_is_not():
    clock = Clock()
    store = Store(clock=clock)
    short = store.add("https://example.com/short", ttl=10)
    long = store.add("https://example.com/long", ttl=1000)
    clock.now += 60
    assert store.get(short) is None
    assert store.get(long) == "https://example.com/long"


def test_prune_removes_expired_entries_and_reports_the_count():
    clock = Clock()
    store = Store(clock=clock)
    store.add("https://example.com/a", ttl=5)
    store.add("https://example.com/b", ttl=5)
    keep = store.add("https://example.com/c", ttl=500)
    clock.now += 10
    assert store.prune() == 2
    assert store.get(keep) == "https://example.com/c"
