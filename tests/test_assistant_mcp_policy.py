import asyncio
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "services" / "assistant-mcp"))

from assistant_mcp import music_tools, timers_alarms_tools  # noqa: E402


def test_music_transliteration_and_phonetic_matching():
    assert music_tools._music_latin("Кид Рок") == "kid rok"
    assert (
        music_tools._music_full_score(
            "кид рок",
            "kid rock",
            music_tools._music_phonetic("kid rock"),
        )
        > 0.85
    )
    assert music_tools._music_index_token_match(
        "radiohead", music_tools._music_latin("радиохед")
    )


def test_original_is_preferred_over_remix():
    original = {"name": "Song", "alternate": False}
    remix = {"name": "Song", "alternate": True}
    pairs = [(0.95, remix), (0.90, original)]

    preferred = music_tools._music_prefer_normal(pairs, "Song")
    assert preferred[0][1] is original

    explicit = music_tools._music_prefer_normal(pairs, "Song remix")
    assert explicit == pairs


def _make_library(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE artists (item_id INTEGER, name TEXT);
        CREATE TABLE albums (
            item_id INTEGER, name TEXT, version TEXT, album_type TEXT,
            year INTEGER, timestamp_added REAL
        );
        CREATE TABLE album_artists (album_id INTEGER, artist_id INTEGER);
        CREATE TABLE album_tracks (
            album_id INTEGER, track_id INTEGER,
            disc_number INTEGER, track_number INTEGER
        );
        CREATE TABLE tracks (item_id INTEGER, name TEXT);
        INSERT INTO artists VALUES (1, 'Test Artist');
        INSERT INTO albums VALUES
            (10, 'Full Album', '', 'album', 2020, 10),
            (11, 'Single 2024', '', 'single', 2024, 30),
            (12, 'Maxi 2025', '', 'single', 2025, 40),
            (13, 'EP 2023', '', 'ep', 2023, 20);
        INSERT INTO album_artists VALUES (10, 1), (11, 1), (12, 1), (13, 1);
        INSERT INTO tracks VALUES
            (100, 'Track 1'), (101, 'Track 2'), (102, 'Track 3'),
            (103, 'Final Single Track'), (104, 'Maxi A'), (105, 'Maxi B'),
            (106, 'EP 1'), (107, 'EP 2'), (108, 'EP 3'), (109, 'EP 4');
        INSERT INTO album_tracks VALUES
            (10, 100, 1, 1), (10, 101, 1, 2), (10, 102, 1, 3),
            (11, 103, 1, 1),
            (12, 104, 1, 1), (12, 105, 1, 2),
            (13, 106, 1, 1), (13, 107, 1, 2), (13, 108, 1, 3),
            (13, 109, 1, 4);
        """
    )
    conn.commit()
    conn.close()


def test_latest_release_kinds_do_not_skip_short_releases(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    _make_library(source / "library.db")
    copies = tmp_path / "copies"
    copies.mkdir()

    def fake_copy():
        target_dir = copies / "copy"
        target_dir.mkdir()
        (target_dir / "library.db").write_bytes(
            (source / "library.db").read_bytes()
        )
        return str(target_dir / "library.db")

    monkeypatch.setattr(music_tools, "_music_db_copy", fake_copy)

    async def fake_index():
        return []

    monkeypatch.setattr(music_tools, "_music_get_index", fake_index)
    monkeypatch.setattr(
        music_tools,
        "_music_find_artist",
        lambda query, entries: (
            1.0,
            {"name": "Test Artist", "uri": "library://artist/1"},
            [],
        ),
    )

    album = asyncio.run(music_tools._latest_release("Test Artist", "album"))
    assert album["album"]["name"] == "EP 2023"
    assert album["tracks"] == 4

    maxi = asyncio.run(
        music_tools._latest_release("Test Artist", "maxi_single")
    )
    assert maxi["album"]["name"] == "Maxi 2025"
    assert maxi["tracks"] == 2

    single = asyncio.run(music_tools._latest_release("Test Artist", "single"))
    assert single["album"]["name"] == "Single 2024"
    assert single["track"]["name"] == "Final Single Track"


def test_alarm_time_parses_russian_number_words():
    assert timers_alarms_tools._parse_alarm_time("семь утра") == "07:00:00"
    assert timers_alarms_tools._parse_alarm_time("семь вечера") == "19:00:00"
    assert (
        timers_alarms_tools._parse_alarm_time("двадцать один тридцать")
        == "21:30:00"
    )
    assert timers_alarms_tools._parse_alarm_time("7:30") == "07:30:00"
    assert timers_alarms_tools._parse_alarm_time("непонятно") is None
