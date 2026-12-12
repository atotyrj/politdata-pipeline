from politdata.github import releases_to_prune


def _release(tag, published="2026-12-01", draft=False):
    return {"tag_name": tag, "published_at": None if draft else published, "draft": draft}


RELEASES = [
    _release("politdata-data-weekly-41411287668-1", "2026-11-02"),
    _release("politdata-data-weekly-38212529289-1", draft=True),
    _release("raw-store", "2026-12-12"),
    _release("data-2026-12-14-0337", "2026-12-14"),
    _release("data-2026-12-07-0337", "2026-12-07"),
    _release("data-2026-11-30-0337", "2026-11-30"),
]


def _tags(items):
    return sorted(item["tag_name"] for item in items)


def test_nothing_is_pruned_while_a_legacy_release_is_latest():
    assert releases_to_prune(RELEASES, keep=2, latest_tag="politdata-data-weekly-41411287668-1") == []
    assert releases_to_prune(RELEASES, keep=2, latest_tag=None) == []


def test_legacy_releases_and_surplus_new_ones_go_once_a_new_release_is_latest():
    doomed = releases_to_prune(RELEASES, keep=2, latest_tag="data-2026-12-14-0337")
    assert _tags(doomed) == [
        "data-2026-11-30-0337",
        "politdata-data-weekly-38212529289-1",
        "politdata-data-weekly-41411287668-1",
    ]


def test_raw_store_and_latest_are_never_pruned():
    doomed = _tags(releases_to_prune(RELEASES, keep=1, latest_tag="data-2026-12-14-0337"))
    assert "raw-store" not in doomed
    assert "data-2026-12-14-0337" not in doomed
