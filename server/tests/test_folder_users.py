import dataclasses
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from syncbaton.config import ConfigError, FolderConfig, parse_config
from syncbaton.store import Store

PRIVATE = "/folders/private/projects/Mine.logicx"


@pytest.fixture
def config(config, tmp_path: Path):
    (tmp_path / "private" / "Mine.logicx").mkdir(parents=True)
    private = FolderConfig(
        id="private", path=tmp_path / "private", patterns=("*.logicx",), users=("alex",)
    )
    return dataclasses.replace(config, folders=(*config.folders, private))


def test_info_lists_only_folders_the_user_may_use(api):
    assert [f["id"] for f in api.get("/info", user="alex")[1]["folders"]] == ["music", "private"]
    assert [f["id"] for f in api.get("/info", user="sam")[1]["folders"]] == ["music"]


def test_other_users_get_404_for_every_route_of_the_folder(api):
    assert api.get("/folders/private/projects", user="sam")[0] == 404
    for action in ("checkout", "heartbeat", "checkin"):
        assert api.post(f"{PRIVATE}/{action}", user="sam") == (404, {"error": "not_found"})
    assert api.get("/folders/private/projects", user="alex")[0] == 200


def test_events_of_the_folder_reach_only_its_users(api):
    api.post(f"{PRIVATE}/checkout", user="alex")
    api.post("/folders/music/projects/Song%20B.logicx/checkout", user="alex")
    alex = api.get("/events?since=0&wait=0", user="alex")[1]
    sam = api.get("/events?since=0&wait=0", user="sam")[1]
    assert [e["folder"] for e in alex["events"]] == ["private", "music"]
    assert [e["folder"] for e in sam["events"]] == ["music"]
    assert sam["last_id"] == 2


@pytest.mark.parametrize("query", ["wait=0", "since=999999&wait=0"])
def test_last_id_does_not_count_events_the_user_may_not_see(api, query):
    for action in ("checkout", "checkin", "checkout"):
        api.post(f"{PRIVATE}/{action}", user="alex")
    assert api.get(f"/events?{query}", user="sam")[1] == {"events": [], "last_id": 0}
    assert api.get(f"/events?{query}", user="alex")[1]["last_id"] == 3


def test_long_poll_ignores_events_the_user_may_not_see(api):
    api.post(f"{PRIVATE}/checkout", user="alex")
    assert api.get("/events?since=0&wait=1", user="sam")[1] == {"events": [], "last_id": 0}


def raw_config(tmp_path: Path, folder_users) -> dict:
    (tmp_path / "m").mkdir(exist_ok=True)
    folder = {"id": "m", "path": str(tmp_path / "m"), "patterns": ["*.logicx"]}
    if folder_users is not None:
        folder["users"] = folder_users
    return {
        "syncthing": {"url": "http://127.0.0.1:8384", "api_key_file": "/k"},
        "folder": [folder],
        "users": {"alex": "c" * 64, "sam": "d" * 64},
    }


def test_config_users_default_to_everyone(tmp_path):
    folder = parse_config(raw_config(tmp_path, None)).folders[0]
    assert folder.allows("alex")
    assert folder.allows("sam")


def test_config_users_limit_the_folder(tmp_path):
    folder = parse_config(raw_config(tmp_path, ["alex"])).folders[0]
    assert folder.allows("alex")
    assert not folder.allows("sam")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ([], "non-empty list"),
        ("alex", "non-empty list"),
        ([""], "non-empty list"),
        (["alex", "nobody"], "unknown user 'nobody'"),
    ],
)
def test_config_users_rejects_bad_values(tmp_path, value, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(raw_config(tmp_path, value))


def test_config_rejects_two_users_with_one_token(tmp_path):
    raw = raw_config(tmp_path, None)
    raw["users"]["sam"] = raw["users"]["alex"]
    with pytest.raises(ConfigError, match="same token"):
        parse_config(raw)


FOLDERS = ("a", "b", "c")


@settings(max_examples=50)
@given(
    st.lists(st.sampled_from(FOLDERS), max_size=30),
    st.sets(st.sampled_from(FOLDERS)),
    st.integers(min_value=0, max_value=35),
)
def test_property_filtered_events_are_exactly_the_allowed_ones(added, allowed, since):
    store = Store(":memory:")
    try:
        for folder in added:
            store.add_event("checkout", folder, "A.logicx", "alex", "2026-01-01T00:00:00Z")
        every = store.events_after(since)
        assert store.events_after(since, folders=allowed) == [
            e for e in every if e["folder"] in allowed
        ]
    finally:
        store.close()
