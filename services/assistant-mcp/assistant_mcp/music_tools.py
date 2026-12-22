"""music tools"""

import asyncio
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from difflib import SequenceMatcher
import cyrtranslit
import httpx
from dateutil import parser as dtparse
from metaphone import doublemetaphone
from rapidfuzz import fuzz

from .config import JELLYFIN_WATCH_ENABLED, JELLYFIN_WATCH_INTERVAL, JELLYFIN_WATCH_PASSWORD, JELLYFIN_WATCH_SETTLE, JELLYFIN_WATCH_STATE, JELLYFIN_WATCH_URL, JELLYFIN_WATCH_USERNAME, MUSIC_ASSISTANT_PROVIDER, MUSIC_ASSISTANT_TOKEN, MUSIC_ASSISTANT_URL, MUSIC_CONFIG_ENTRY, MUSIC_DB_DIR, MUSIC_PLAYER, MUSIC_RANDOM_LIMIT, _MUSIC_INDEX_DIR, _MUSIC_INDEX_PATH, _MUSIC_INDEX_REFRESH, _MUSIC_INDEX_TTL
from .ha import ha_service, ha_state, music_message_for, music_ready
from .runtime import mcp


async def _music_search_results(query: str, media_type: str = "", limit: int = 10) -> dict:
    types = [media_type] if media_type else ["artist", "album", "track", "playlist"]
    return await ha_service(
        "music_assistant/search",
        {
            "config_entry_id": MUSIC_CONFIG_ENTRY,
            "name": query,
            "media_type": types,
            "limit": limit,
            "library_only": True,
        },
        return_response=True,
    )

def _music_flat_results(results: dict) -> list[dict]:
    out = []
    for key in ("artists", "albums", "tracks", "playlists"):
        for item in results.get(key) or []:
            album = item.get("album") if isinstance(item.get("album"), dict) else {}
            version = str(item.get("version") or "")
            album_name = str(album.get("name") or "")
            out.append(
                {
                    "type": item.get("media_type") or key[:-1],
                    "name": item.get("name") or "",
                    "uri": item.get("uri") or "",
                    "version": version,
                    "album": album_name,
                    "alternate": _music_alternate_text(
                        item.get("name"), version, album_name
                    ),
                    "artists": [
                        artist.get("name")
                        for artist in (item.get("artists") or [])
                        if isinstance(artist, dict) and artist.get("name")
                    ],
                }
            )
    return out

_MUSIC_STOPWORDS = {
    "the", "a", "an", "on", "my", "of", "and", "with", "for", "to", "in",
    "me", "i", "you", "it", "is", "at", "by", "from", "feat", "ft",
}

def _music_norm(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"[^0-9a-zа-яё]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()

_MUSIC_ALTERNATE_WORDS = (
    "remix", "remixed", "rmx", "edit", "sped up", "slowed",
    "instrumental", "karaoke", "live", "acoustic", "cover",
    "nightcore", "rework", "bootleg", "mashup", "extended", "demo",
)

def _music_contains_alternate(text: str) -> bool:
    words = set(_music_norm(text).split())
    return any(
        all(part in words for part in phrase.split())
        for phrase in _MUSIC_ALTERNATE_WORDS
    )

def _music_wants_alternate(query: str) -> bool:
    return _music_contains_alternate(query)

def _music_alternate_text(*parts: str) -> bool:
    return _music_contains_alternate(" ".join(str(part or "") for part in parts))

def _music_title_compact(text: str) -> str:
    """Join punctuation-split titles: FE!N -> fein, K-POP -> kpop."""
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"[!?.,'’&+\-/:;()\[\]{}\"]+", "", text)
    return re.sub(r"\s+", " ", text).strip()

def _music_same_song_name(left: str, right: str) -> bool:
    a = _music_norm(_music_title_compact(left))
    b = _music_norm(_music_title_compact(right))
    if not a or not b:
        return False
    return a == b or fuzz.ratio(a, b) >= 90

def _music_prefer_normal(
    pairs: list[tuple[float, dict]], query: str, margin: float = 0.15
) -> list[tuple[float, dict]]:
    """Move an original version of the same song ahead of a remix/live/etc."""
    if _music_wants_alternate(query) or not pairs:
        return pairs
    best = max(score for score, _ in pairs)
    alternate_names = [
        entry.get("name") or ""
        for score, entry in pairs
        if entry.get("alternate") and score >= best - 0.05
    ]
    if not alternate_names:
        return pairs
    normal = [
        pair
        for pair in pairs
        if not pair[1].get("alternate")
        and pair[0] >= best - margin
        and any(
            _music_same_song_name(pair[1].get("name") or "", name)
            for name in alternate_names
        )
    ]
    if not normal:
        return pairs
    normal_ids = {id(pair[1]) for pair in normal}
    return normal + [pair for pair in pairs if id(pair[1]) not in normal_ids]

_MUSIC_COMMAND_PREFIXES = (
    "включи", "включите", "включить", "поставь", "поставьте", "поставить",
    "запусти", "запустите", "запустить", "вруби", "врубите", "врубить",
    "сыграй", "сыграйте", "сыграть", "воспроизведи", "воспроизведите",
    "воспроизвести", "play", "put on", "start playing",
)

_MUSIC_MEDIA_WORDS = (
    "трек", "треки", "песню", "песня", "песни", "композицию", "альбом",
    "музыку", "пожалуйста", "please",
)

def _music_strip_prefix(query: str) -> str:
    """Drop leading command verbs so 'включи X' and 'X' search the same."""
    text = (query or "").strip().strip("\"'«»“”").strip()
    for _ in range(3):
        low = text.lower()
        for prefix in sorted(_MUSIC_COMMAND_PREFIXES + _MUSIC_MEDIA_WORDS, key=len, reverse=True):
            if low.startswith(prefix + " "):
                rest = text[len(prefix):].lstrip(" ,.:;-")
                if len(rest.split()) >= 2:
                    text = rest
                    break
        else:
            break
    return text

def _music_tokens(query: str, limit: int = 4) -> list[str]:
    words = [
        word
        for word in _music_norm(query).split()
        if len(word) >= 4 and word not in _MUSIC_STOPWORDS
    ]
    return sorted(dict.fromkeys(words), key=len, reverse=True)[:limit]

def _music_similarity(query: str, item: dict, media_type: str = "") -> float:
    query_norm = _music_norm(query)
    name_norm = _music_norm(item.get("name"))
    score = SequenceMatcher(None, query_norm, name_norm).ratio()
    artists = [_music_norm(artist) for artist in (item.get("artists") or [])]
    if any(artist and artist in query_norm for artist in artists):
        score += 0.15
    query_words = set(query_norm.split())
    name_words = set(name_norm.split())
    if query_words and name_words:
        score += 0.2 * len(query_words & name_words) / len(query_words | name_words)
    distinctive = {
        word
        for word in name_words
        if len(word) >= 4 and word not in _MUSIC_STOPWORDS
    }
    if len(distinctive) >= 2:
        score += 0.25 * len(distinctive & query_words) / len(distinctive)
    if item.get("type") == "artist":
        # "Tyler The Creator <track words>" means a track, not the whole artist.
        extras = {
            word
            for word in query_words
            if len(word) >= 4
            and word not in _MUSIC_STOPWORDS
            and word not in name_words
        }
        score -= 0.15 * len(extras)
    if media_type and item.get("type") == media_type:
        score += 0.1
    return max(0.0, min(score, 1.0))

_MUSIC_INDEX_STOPWORDS = _MUSIC_STOPWORDS | {
    "maj", "moy", "moya", "moe", "eto", "ona", "oni", "kak", "chto",
    "kto", "gde", "kogda", "skolko", "v", "na", "ya",
}

_music_index_lock = asyncio.Lock()

_music_index_entries: list[dict] = []

_music_index_built_at = 0.0

_music_index_loaded = False

_music_index_task: asyncio.Task | None = None

_music_index_rebuilding = False

_music_index_last_attempt = 0.0

def _music_strip_possessive(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    return re.sub(r"\b([a-zа-я]+)'s\b", r"\1", text)

def _music_latin(text: str) -> str:
    text = _music_norm(_music_strip_possessive(text))
    if re.search(r"[а-яё]", text):
        text = _music_norm(cyrtranslit.to_latin(text, "ru"))
    return text

def _music_phonetic(text: str) -> tuple[str, ...]:
    return tuple(key for key in doublemetaphone(_music_latin(text)) if key)

def _music_latin_en(text: str) -> str:
    """English-oriented transliteration for Russian phonetic renderings."""
    value = cyrtranslit.to_latin((text or "").lower().replace("’", "'"), "ru")
    value = _music_norm(value)
    value = re.sub(r"ej", "ay", value)
    value = re.sub(r"oj", "oy", value)
    value = re.sub(r"aj", "ay", value)
    value = re.sub(r"ij", "iy", value)
    value = re.sub(r"\bze\b", "the", value)
    value = re.sub(r"\bsv", "sw", value)
    value = re.sub(r"\bui", "wi", value)
    return _music_norm(value)

def _music_phonetic_en(text: str) -> tuple[str, ...]:
    return tuple(key for key in doublemetaphone(_music_latin_en(text)) if key)

def _music_title_tokens_latin(lat: str) -> list[str]:
    return [word for word in (lat or "").split() if len(word) >= 4 or word.isdigit()]

def _music_compact_title_tokens_latin(lat: str) -> list[str]:
    return [word for word in (lat or "").split() if len(word) >= 3 or word.isdigit()]

def _music_index_tokens(text: str) -> list[str]:
    return [
        word
        for word in _music_latin(text).split()
        if len(word) >= 2 and word not in _MUSIC_INDEX_STOPWORDS
    ]

def _music_index_tokens_keep_digits(text: str) -> list[str]:
    return [
        word
        for word in _music_latin(text).split()
        if (len(word) >= 2 or word.isdigit())
        and word not in _MUSIC_INDEX_STOPWORDS
    ]

def _music_index_title_tokens(text: str) -> list[str]:
    return [
        word
        for word in _music_index_tokens(text)
        if len(word) >= 4 or word.isdigit()
    ]

def _music_index_compact_title_tokens(text: str) -> list[str]:
    return [
        word
        for word in _music_latin(_music_title_compact(text)).split()
        if len(word) >= 3 or word.isdigit()
    ]

def _music_index_token_match(left: str, right: str) -> bool:
    if left == right:
        return True
    orthographic = fuzz.ratio(left, right)
    left_phon = "|".join(_music_phonetic(left))
    right_phon = "|".join(_music_phonetic(right))
    if left_phon and right_phon:
        if left_phon == right_phon:
            # Accept phonetic equality only with enough spelling evidence.
            if orthographic >= 85:
                return True
            if min(len(left), len(right)) >= 5 and orthographic >= 60:
                return True
            if (
                min(len(left), len(right)) >= 4
                and orthographic >= 75
                and left[:1] == right[:1]
            ):
                return True
        elif fuzz.ratio(left_phon, right_phon) >= 88 and orthographic >= 80:
            return True
    return orthographic >= 88

def _music_pair_score(
    query_lat: str, query_phon: str, name_lat: str, name_phon: str
) -> float:
    latin_score = max(
        fuzz.ratio(query_lat, name_lat),
        fuzz.token_sort_ratio(query_lat, name_lat),
    ) / 100
    score = latin_score
    if query_phon and name_phon:
        if query_phon == name_phon:
            score = max(score, 0.97)
        else:
            phon_ratio = fuzz.ratio(query_phon, name_phon)
            if phon_ratio >= 85 and latin_score >= 0.7:
                score = max(score, 0.85 + 0.15 * (phon_ratio - 85) / 15)
    return min(score, 1.0)

def _music_full_score(
    query: str,
    name_lat: str,
    name_phon: str,
    name_lat_en: str = "",
    name_phon_en: str = "",
) -> float:
    query_lat = _music_latin(query)
    query_lat_en = _music_latin_en(query)
    query_phon = "|".join(_music_phonetic(query))
    query_phon_en = "|".join(_music_phonetic_en(query))
    scores = [
        _music_pair_score(query_lat, query_phon, name_lat or "", name_phon or "")
    ]
    if name_lat_en or name_phon_en:
        scores.append(
            _music_pair_score(
                query_lat,
                query_phon,
                name_lat_en or "",
                name_phon_en or "",
            )
        )
    if query_lat_en:
        scores.append(
            _music_pair_score(
                query_lat_en,
                query_phon_en,
                name_lat or "",
                name_phon or "",
            )
        )
        if name_lat_en or name_phon_en:
            scores.append(
                _music_pair_score(
                    query_lat_en,
                    query_phon_en,
                    name_lat_en or "",
                    name_phon_en or "",
                )
            )
    return max(scores)

def _music_token_f1(tokens: list[str], title_tokens: set[str]) -> float:
    if not tokens or not title_tokens:
        return 0.0
    used: set[str] = set()
    matched = 0
    for token in tokens:
        for other in title_tokens:
            if other in used:
                continue
            if _music_index_token_match(token, other):
                used.add(other)
                matched += 1
                break
    query_cov = matched / len(tokens)
    item_cov = matched / max(1, len(title_tokens))
    if not query_cov + item_cov:
        return 0.0
    f1 = 2 * query_cov * item_cov / (query_cov + item_cov)
    return 0.55 + 0.4 * f1

def _music_title_score(query: str, entry: dict) -> float:
    wants_alternate = _music_wants_alternate(query)
    if wants_alternate:
        normal_lat = entry.get("title_match_lat") or entry.get("title_lat") or ""
        normal_phon = entry.get("title_match_phon") or entry.get("title_phon") or ""
        normal_lat_en = (
            entry.get("_title_match_lat_en") or entry.get("_title_lat_en") or ""
        )
        normal_phon_en = (
            entry.get("_title_match_phon_en") or entry.get("_title_phon_en") or ""
        )
        compact_lat = (
            entry.get("title_match_compact_lat")
            or entry.get("title_compact_lat")
            or ""
        )
        compact_phon = (
            entry.get("title_match_compact_phon")
            or entry.get("title_compact_phon")
            or ""
        )
        compact_lat_en = (
            entry.get("_title_match_compact_lat_en")
            or entry.get("_title_compact_lat_en")
            or ""
        )
        compact_phon_en = (
            entry.get("_title_match_compact_phon_en")
            or entry.get("_title_compact_phon_en")
            or ""
        )
        compact_title_tokens = entry.get("_title_match_compact_set") or set()
        compact_title_tokens_en = entry.get("_title_match_compact_set_en") or set()
    else:
        normal_lat = entry.get("title_lat") or ""
        normal_phon = entry.get("title_phon") or ""
        normal_lat_en = entry.get("_title_lat_en") or ""
        normal_phon_en = entry.get("_title_phon_en") or ""
        compact_lat = entry.get("title_compact_lat") or ""
        compact_phon = entry.get("title_compact_phon") or ""
        compact_lat_en = entry.get("_title_compact_lat_en") or ""
        compact_phon_en = entry.get("_title_compact_phon_en") or ""
        compact_title_tokens = entry.get("_title_compact_set") or set()
        compact_title_tokens_en = entry.get("_title_compact_set_en") or set()

    score = _music_full_score(
        query,
        normal_lat,
        normal_phon,
        normal_lat_en,
        normal_phon_en,
    )

    compact_query = _music_title_compact(query)
    if compact_lat:
        score = max(
            score,
            _music_full_score(
                compact_query,
                compact_lat,
                compact_phon,
                compact_lat_en,
                compact_phon_en,
            ),
        )

    token_bonus = 0.0
    query_tokens = _music_index_title_tokens(query)
    compact_query_tokens = _music_index_compact_title_tokens(compact_query)
    if compact_title_tokens:
        token_bonus = max(
            token_bonus,
            _music_token_f1(compact_query_tokens, compact_title_tokens),
        )
    else:
        title_tokens = (
            entry.get("_title_set") or set(entry.get("title_tokens") or [])
        )
        token_bonus = max(token_bonus, _music_token_f1(query_tokens, title_tokens))

    compact_query_en = _music_latin_en(compact_query)
    compact_query_tokens_en = _music_compact_title_tokens_latin(compact_query_en)
    if compact_title_tokens_en:
        token_bonus = max(
            token_bonus,
            _music_token_f1(compact_query_tokens_en, compact_title_tokens_en),
        )
    elif compact_title_tokens:
        token_bonus = max(
            token_bonus,
            _music_token_f1(compact_query_tokens_en, compact_title_tokens),
        )
    score = max(score, token_bonus)
    if token_bonus >= 0.9:
        score = min(1.0, score + 0.02)
    return min(score, 1.0)

def _music_artist_score(query: str, entry: dict) -> float:
    score = 0.0
    lats = entry.get("artist_lats") or []
    phons = entry.get("artist_phons") or []
    lats_en = entry.get("_artist_lats_en") or []
    phons_en = entry.get("_artist_phons_en") or []
    for index, (name_lat, name_phon) in enumerate(zip(lats, phons)):
        name_lat_en = lats_en[index] if index < len(lats_en) else ""
        name_phon_en = phons_en[index] if index < len(phons_en) else ""
        score = max(
            score,
            _music_full_score(
                query,
                name_lat,
                name_phon,
                name_lat_en,
                name_phon_en,
            ),
        )
    query_tokens = _music_index_tokens(query)
    artist_tokens = entry.get("_artist_set") or set(entry.get("artist_tokens") or [])
    score = max(score, _music_token_f1(query_tokens, artist_tokens))
    artist_tokens_en = entry.get("_artist_set_en") or set()
    if artist_tokens_en:
        query_tokens_en = _music_index_tokens(_music_latin_en(query))
        score = max(score, _music_token_f1(query_tokens_en, artist_tokens_en))
    return min(score, 1.0)

def _music_index_entry(media_type: str, item: dict) -> dict:
    title = item.get("name") or ""
    version = str(item.get("version") or "")
    album = item.get("album") if isinstance(item.get("album"), dict) else {}
    album_name = str(album.get("name") or "")
    match_title = f"{title} {version}".strip()
    compact_title = _music_title_compact(title)
    compact_match = f"{compact_title} {version}".strip()
    artists = [
        artist.get("name")
        for artist in (item.get("artists") or [])
        if isinstance(artist, dict) and artist.get("name")
    ]
    artist_uris = [
        artist.get("uri")
        for artist in (item.get("artists") or [])
        if isinstance(artist, dict) and artist.get("uri")
    ]
    entry_type = item.get("media_type") or media_type
    artist_names = artists if entry_type != "artist" else []
    return {
        "type": entry_type,
        "name": title,
        "uri": item.get("uri") or "",
        "version": version,
        "album": album_name,
        "alternate": (
            False
            if entry_type == "artist"
            else _music_alternate_text(title, version, album_name)
        ),
        "artists": artist_names,
        "artist_uris": artist_uris if entry_type != "artist" else [item.get("uri") or ""],
        "title_lat": _music_latin(title),
        "title_phon": "|".join(_music_phonetic(title)),
        "title_match_lat": _music_latin(match_title),
        "title_match_phon": "|".join(_music_phonetic(match_title)),
        "title_compact_lat": _music_latin(compact_title),
        "title_compact_phon": "|".join(_music_phonetic(compact_title)),
        "title_match_compact_lat": _music_latin(compact_match),
        "title_match_compact_phon": "|".join(_music_phonetic(compact_match)),
        "artist_lats": [_music_latin(name) for name in artist_names],
        "artist_phons": ["|".join(_music_phonetic(name)) for name in artist_names],
        "title_tokens": sorted(set(_music_index_title_tokens(title))),
        "title_compact_tokens": sorted(
            set(_music_index_compact_title_tokens(compact_title))
        ),
        "title_match_tokens": sorted(set(_music_index_title_tokens(match_title))),
        "title_match_compact_tokens": sorted(
            set(_music_index_compact_title_tokens(compact_match))
        ),
        "artist_tokens": sorted(
            {token for name in artist_names for token in _music_index_tokens(name)}
        ),
    }

def _music_index_item(entry: dict) -> dict:
    return {
        "type": entry.get("type") or "",
        "name": entry.get("name") or "",
        "uri": entry.get("uri") or "",
        "version": entry.get("version") or "",
        "album": entry.get("album") or "",
        "alternate": bool(entry.get("alternate")),
        "artists": entry.get("artists") or [],
    }

def _music_index_prepare(entries: list[dict]) -> list[dict]:
    for entry in entries:
        entry["_title_set"] = set(entry.get("title_tokens") or [])
        entry["_title_compact_set"] = set(entry.get("title_compact_tokens") or [])
        entry["_title_match_set"] = set(
            entry.get("title_match_tokens") or entry.get("title_tokens") or []
        )
        entry["_title_match_compact_set"] = set(
            entry.get("title_match_compact_tokens")
            or entry.get("title_match_tokens")
            or entry.get("title_tokens")
            or []
        )
        entry["_artist_set"] = set(entry.get("artist_tokens") or [])

        title = entry.get("name") or ""
        version = entry.get("version") or ""
        match_title = f"{title} {version}".strip()
        compact_title = _music_title_compact(title)
        compact_match = f"{compact_title} {version}".strip()
        title_lat_en = _music_latin_en(title)
        match_lat_en = _music_latin_en(match_title)
        compact_lat_en = _music_latin_en(compact_title)
        compact_match_lat_en = _music_latin_en(compact_match)
        entry["_title_lat_en"] = title_lat_en
        entry["_title_phon_en"] = "|".join(_music_phonetic_en(title))
        entry["_title_match_lat_en"] = match_lat_en
        entry["_title_match_phon_en"] = "|".join(_music_phonetic_en(match_title))
        entry["_title_compact_lat_en"] = compact_lat_en
        entry["_title_compact_phon_en"] = "|".join(_music_phonetic_en(compact_title))
        entry["_title_match_compact_lat_en"] = compact_match_lat_en
        entry["_title_match_compact_phon_en"] = "|".join(
            _music_phonetic_en(compact_match)
        )
        entry["_title_set_en"] = set(_music_title_tokens_latin(title_lat_en))
        entry["_title_compact_set_en"] = set(
            _music_compact_title_tokens_latin(compact_lat_en)
        )
        entry["_title_match_set_en"] = set(_music_title_tokens_latin(match_lat_en))
        entry["_title_match_compact_set_en"] = set(
            _music_compact_title_tokens_latin(compact_match_lat_en)
        )

        artist_names = [
            str(name) for name in (entry.get("artists") or []) if name
        ]
        artist_lats_en = [_music_latin_en(name) for name in artist_names]
        entry["_artist_lats_en"] = artist_lats_en
        entry["_artist_phons_en"] = [
            "|".join(_music_phonetic_en(name)) for name in artist_names
        ]
        entry["_artist_set_en"] = {
            token
            for name in artist_lats_en
            for token in name.split()
            if len(token) >= 2
        }

        # Recompute from version/album so old index files get the fixed
        # word-boundary logic too ("Deluxe Edition" is not an "edit").
        if entry.get("type") != "artist":
            entry["alternate"] = _music_alternate_text(
                entry.get("name"), entry.get("version"), entry.get("album")
            )
        # Artist entries are also searched by their own name.
        if entry.get("type") == "artist":
            entry["artist_tokens"] = sorted(set(_music_index_tokens(entry.get("name") or "")))
            entry["_artist_set"] = set(entry["artist_tokens"])
            entry["_artist_set_en"] = set(
                _music_index_tokens(_music_latin_en(entry.get("name") or ""))
            )
    return entries

def _music_index_load() -> tuple[list[dict], float]:
    try:
        with open(_MUSIC_INDEX_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get("items") or [], float(data.get("ts") or 0)
    except Exception:
        return [], 0.0

def _music_index_save(entries: list[dict]) -> None:
    try:
        os.makedirs(_MUSIC_INDEX_DIR, exist_ok=True)
        serializable = [
            {key: value for key, value in entry.items() if not key.startswith("_")}
            for entry in entries
        ]
        temp_path = _MUSIC_INDEX_PATH + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump({"ts": time.time(), "items": serializable}, handle, ensure_ascii=False)
        os.replace(temp_path, _MUSIC_INDEX_PATH)
    except Exception as exc:
        print(f"music index save error={exc!r}", flush=True)

async def _music_index_fetch(media_type: str) -> list[dict]:
    page = 500
    offset = 0
    items: list[dict] = []
    while True:
        response = await ha_service(
            "music_assistant/get_library",
            {
                "config_entry_id": MUSIC_CONFIG_ENTRY,
                "media_type": media_type,
                "limit": page,
                "offset": offset,
            },
            return_response=True,
        )
        batch = response.get("items") or []
        items.extend(batch)
        if len(batch) < page:
            break
        offset += page
    return items

async def _music_index_rebuild(reason: str) -> bool:
    global _music_index_entries, _music_index_built_at
    global _music_index_rebuilding, _music_index_last_attempt
    if _music_index_rebuilding:
        print(f"music index rebuild skipped ({reason}, already running)", flush=True)
        return False
    _music_index_rebuilding = True
    _music_index_last_attempt = time.time()
    started = time.time()
    try:
        async with _music_index_lock:
            built: list[dict] = []
            for media_type in ("artist", "album", "track"):
                try:
                    raw = await _music_index_fetch(media_type)
                except Exception as exc:
                    print(
                        f"music index fetch error {media_type}={exc!r}; keeping old index",
                        flush=True,
                    )
                    return False
                built.extend(_music_index_entry(media_type, item) for item in raw)
                print(f"music index {media_type}={len(raw)}", flush=True)
            if not built:
                print("music index rebuild produced no entries; keeping old index", flush=True)
                return False
            prepared = _music_index_prepare(built)
            _music_index_entries = prepared
            _music_index_built_at = time.time()
            _music_index_save(prepared)
            print(
                f"music index rebuilt reason={reason} items={len(prepared)} "
                f"seconds={time.time() - started:.1f}",
                flush=True,
            )
            return True
    except Exception as exc:
        print(f"music index rebuild error={exc!r}; keeping old index", flush=True)
        return False
    finally:
        _music_index_rebuilding = False

async def _music_index_refresher(initial_delay: float) -> None:
    try:
        if initial_delay > 0:
            await asyncio.sleep(initial_delay)
        while True:
            await _music_index_rebuild("scheduled")
            await asyncio.sleep(max(60, _MUSIC_INDEX_REFRESH))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"music index refresher error={exc!r}", flush=True)

def _music_index_ensure_task(initial_delay: float) -> None:
    global _music_index_task
    if _music_index_task is not None and not _music_index_task.done():
        return
    try:
        _music_index_task = asyncio.create_task(_music_index_refresher(initial_delay))
        print(
            f"music index refresher started first_delay={initial_delay:.0f}s "
            f"interval={_MUSIC_INDEX_REFRESH}s",
            flush=True,
        )
    except RuntimeError as exc:
        print(f"music index refresher start error={exc!r}", flush=True)

async def _music_index_start() -> list[dict]:
    global _music_index_entries, _music_index_built_at, _music_index_loaded
    if _music_index_loaded:
        _music_index_ensure_task(0)
        return _music_index_entries
    _music_index_loaded = True
    items, timestamp = _music_index_load()
    delay = 0.0
    if items:
        _music_index_entries = _music_index_prepare(items)
        _music_index_built_at = timestamp
        age = max(0.0, time.time() - timestamp)
        delay = max(0.0, min(_MUSIC_INDEX_REFRESH, _MUSIC_INDEX_TTL - age))
        print(
            f"music index loaded items={len(_music_index_entries)} age={age:.0f}s",
            flush=True,
        )
    else:
        print("music index cache missing; building in background", flush=True)
    _music_index_ensure_task(delay)
    return _music_index_entries

async def _music_get_index() -> list[dict]:
    await _music_index_start()
    return _music_index_entries

_jellyfin_watch_task: asyncio.Task | None = None

_jellyfin_watch_sync_task: asyncio.Task | None = None

_jellyfin_watch_state: dict = {}

_jellyfin_watch_last_result: dict = {}

_jellyfin_watch_wake = asyncio.Event()

def _jellyfin_auth_header(token: str = "") -> str:
    parts = [
        'Client="assistant-mcp"',
        'Device="music-sync-watcher"',
        'DeviceId="assistant-mcp-sync-watcher"',
        'Version="1.0"',
    ]
    if token:
        parts.append(f'Token="{token}"')
    return "MediaBrowser " + ", ".join(parts)

def _jellyfin_credentials() -> tuple[str, str, str] | None:
    if JELLYFIN_WATCH_URL and JELLYFIN_WATCH_USERNAME:
        return (
            JELLYFIN_WATCH_URL,
            JELLYFIN_WATCH_USERNAME,
            JELLYFIN_WATCH_PASSWORD,
        )
    try:
        with open(
            "/music-assistant-data/settings.json", encoding="utf-8"
        ) as handle:
            settings = json.load(handle)
        provider = (settings.get("providers") or {}).get(
            MUSIC_ASSISTANT_PROVIDER
        ) or {}
        setup = provider.get("setup_data") or {}
        key = settings.get("encryption_key") or ""
        if not key:
            return None
        from cryptography.fernet import Fernet

        fernet = Fernet(key.encode())

        def decrypt(value: object) -> str:
            if not isinstance(value, str):
                return ""
            if value.startswith("_encrypted_"):
                return fernet.decrypt(
                    value.replace("_encrypted_", "", 1).encode()
                ).decode()
            return value

        url = decrypt(setup.get("url")).rstrip("/")
        username = decrypt(setup.get("username"))
        password = decrypt(setup.get("password"))
        if url and username:
            return url, username, password
    except Exception as exc:
        print(f"jellyfin watch credentials error={exc!r}", flush=True)
    return None

def _jellyfin_load_state() -> dict:
    try:
        with open(JELLYFIN_WATCH_STATE, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            _jellyfin_watch_state.update(data)
    except Exception:
        pass
    return _jellyfin_watch_state

def _jellyfin_save_state(item: dict) -> None:
    _jellyfin_watch_state.clear()
    _jellyfin_watch_state.update(
        {
            "date_created": item.get("DateCreated") or "",
            "item_id": item.get("Id") or "",
            "name": item.get("Name") or "",
            "path": item.get("Path") or "",
            "updated_at": time.time(),
        }
    )
    try:
        os.makedirs(os.path.dirname(JELLYFIN_WATCH_STATE) or ".", exist_ok=True)
        temp_path = JELLYFIN_WATCH_STATE + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(_jellyfin_watch_state, handle, ensure_ascii=False)
        os.replace(temp_path, JELLYFIN_WATCH_STATE)
    except Exception as exc:
        print(f"jellyfin watch state save error={exc!r}", flush=True)

def _jellyfin_newer(created: str, previous: str) -> bool:
    if not previous:
        return False
    try:
        return dtparse.isoparse(created) > dtparse.isoparse(previous)
    except Exception:
        return created > previous

async def _jellyfin_login(
    client: httpx.AsyncClient, url: str, username: str, password: str
) -> tuple[str, str]:
    response = await client.post(
        f"{url}/Users/AuthenticateByName",
        json={"Username": username, "Pw": password},
        headers={
            "Content-Type": "application/json",
            "Authorization": _jellyfin_auth_header(),
        },
    )
    response.raise_for_status()
    data = response.json()
    return data["AccessToken"], (data.get("User") or {}).get("Id") or ""

async def _jellyfin_latest_audio(
    client: httpx.AsyncClient, url: str, token: str
) -> dict | None:
    response = await client.get(
        f"{url}/Items",
        params={
            "IncludeItemTypes": "Audio",
            "Recursive": "true",
            "SortBy": "DateCreated",
            "SortOrder": "Descending",
            "Limit": 1,
            "Fields": "DateCreated,Path",
            "ImageTypeLimit": 0,
        },
        headers={"Authorization": _jellyfin_auth_header(token)},
    )
    response.raise_for_status()
    items = response.json().get("Items") or []
    return items[0] if items else None

async def _music_assistant_api(
    command: str, args: dict | None = None, timeout: float = 60
) -> object:
    if not MUSIC_ASSISTANT_URL or not MUSIC_ASSISTANT_TOKEN:
        raise RuntimeError("Music Assistant API is not configured")
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{MUSIC_ASSISTANT_URL}/api",
            json={"command": command, "args": args or {}},
            headers={"Authorization": f"Bearer {MUSIC_ASSISTANT_TOKEN}"},
        )
        response.raise_for_status()
        return response.json()

async def _music_sync_and_refresh(reason: str, item: dict | None = None) -> dict:
    global _jellyfin_watch_last_result
    if item:
        print(
            "jellyfin new media "
            f"name={item.get('Name')!r} date={item.get('DateCreated')} "
            f"id={item.get('Id')} reason={reason}",
            flush=True,
        )
    result: dict = {"ok": False, "reason": reason, "started_at": time.time()}
    try:
        if not MUSIC_ASSISTANT_PROVIDER:
            raise RuntimeError("MUSIC_ASSISTANT_PROVIDER is not configured")
        if JELLYFIN_WATCH_SETTLE:
            await asyncio.sleep(JELLYFIN_WATCH_SETTLE)
        tasks = await _music_assistant_api(
            "music/sync", {"providers": [MUSIC_ASSISTANT_PROVIDER]}
        )
        task_ids = [
            task.get("id") or task.get("task_id")
            for task in tasks or []
            if isinstance(task, dict) and (task.get("id") or task.get("task_id"))
        ]
        print(
            f"music assistant sync started provider={MUSIC_ASSISTANT_PROVIDER} "
            f"tasks={task_ids}",
            flush=True,
        )
        result["tasks"] = task_ids
        deadline = time.monotonic() + 900
        pending = list(task_ids)
        while pending and time.monotonic() < deadline:
            await asyncio.sleep(10)
            still_pending = []
            for task_id in pending:
                try:
                    task = await _music_assistant_api(
                        "tasks/get", {"task_id": task_id}, timeout=30
                    )
                except Exception:
                    still_pending.append(task_id)
                    continue
                status = (task or {}).get("status")
                if status in ("pending", "running", "idle", None):
                    still_pending.append(task_id)
            pending = still_pending
        if task_ids and pending:
            print(f"music assistant sync still running tasks={pending}", flush=True)
        await asyncio.sleep(5)
        rebuilt = await _music_index_rebuild("jellyfin-new-media")
        # Persist the new watermark only after the library sync and index
        # rebuild have run.  If the container restarts mid-sync the item is
        # detected again and the (idempotent) sync is retried.
        if item:
            _jellyfin_save_state(item)
        result.update({"ok": True, "pending": pending, "index_rebuilt": rebuilt})
    except Exception as exc:
        result["error"] = repr(exc)
        print(f"jellyfin music sync error reason={reason} error={exc!r}", flush=True)
    finally:
        result["finished_at"] = time.time()
        _jellyfin_watch_last_result = result
    return result

def _jellyfin_sync_start(reason: str, item: dict | None = None) -> bool:
    global _jellyfin_watch_sync_task
    if _jellyfin_watch_sync_task is not None and not _jellyfin_watch_sync_task.done():
        print(f"jellyfin sync skipped ({reason}, already running)", flush=True)
        return False
    _jellyfin_watch_sync_task = asyncio.create_task(
        _music_sync_and_refresh(reason, item)
    )
    return True

async def _jellyfin_watch_pause() -> None:
    try:
        await asyncio.wait_for(
            _jellyfin_watch_wake.wait(), timeout=JELLYFIN_WATCH_INTERVAL
        )
    except asyncio.TimeoutError:
        pass
    _jellyfin_watch_wake.clear()

async def _jellyfin_watch_loop() -> None:
    state = _jellyfin_load_state()
    client = httpx.AsyncClient(timeout=30)
    token = ""
    print(
        "jellyfin watch started "
        f"interval={JELLYFIN_WATCH_INTERVAL}s settle={JELLYFIN_WATCH_SETTLE}s "
        f"state={JELLYFIN_WATCH_STATE}",
        flush=True,
    )
    try:
        while True:
            try:
                credentials = _jellyfin_credentials()
                if not credentials:
                    print(
                        "jellyfin watch waiting for credentials",
                        flush=True,
                    )
                    await _jellyfin_watch_pause()
                    continue
                url, username, password = credentials
                if not token:
                    token, _ = await _jellyfin_login(
                        client, url, username, password
                    )
                try:
                    item = await _jellyfin_latest_audio(client, url, token)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code not in (401, 403):
                        raise
                    token, _ = await _jellyfin_login(
                        client, url, username, password
                    )
                    item = await _jellyfin_latest_audio(client, url, token)
                if item:
                    created = item.get("DateCreated") or ""
                    item_id = item.get("Id") or ""
                    previous_created = state.get("date_created") or ""
                    previous_id = state.get("item_id") or ""
                    if not previous_created:
                        _jellyfin_save_state(item)
                        print(
                            "jellyfin watch baseline "
                            f"name={item.get('Name')!r} date={created}",
                            flush=True,
                        )
                    elif _jellyfin_newer(created, previous_created) or (
                        created == previous_created and item_id != previous_id
                    ):
                        _jellyfin_sync_start("jellyfin-item-added", item)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"jellyfin watch error={exc!r}", flush=True)
            await _jellyfin_watch_pause()
    finally:
        await client.aclose()

def _jellyfin_watch_start() -> None:
    global _jellyfin_watch_task
    if not JELLYFIN_WATCH_ENABLED:
        return
    if _jellyfin_watch_task is not None and not _jellyfin_watch_task.done():
        return
    try:
        _jellyfin_watch_task = asyncio.create_task(_jellyfin_watch_loop())
        print("jellyfin watch task started", flush=True)
    except RuntimeError as exc:
        print(f"jellyfin watch start error={exc!r}", flush=True)

def _music_find_artist(query: str, entries: list[dict]) -> tuple[float, dict, list[str]] | None:
    query_tokens = _music_index_tokens(query)
    best: tuple[float, dict, list[str]] | None = None
    best_key: tuple[float, int, float] | None = None
    for entry in entries:
        if entry.get("type") != "artist":
            continue
        artist_tokens = entry.get("_artist_set") or set()
        matched = [
            token
            for token in artist_tokens
            if any(_music_index_token_match(token, heard) for heard in query_tokens)
        ]
        positions = [
            index
            for index, heard in enumerate(query_tokens)
            if any(_music_index_token_match(token, heard) for token in artist_tokens)
        ]
        coverage = len(matched) / len(artist_tokens) if artist_tokens else 0.0
        full = _music_full_score(
            query,
            entry.get("title_lat") or "",
            entry.get("title_phon") or "",
            entry.get("_title_lat_en") or "",
            entry.get("_title_phon_en") or "",
        )
        # A whole-name phonetic match is a strong artist signal even when the
        # literal transliteration does not produce an exact token.
        if not matched and full < 0.85:
            continue
        position_rank = (
            -min(positions) if coverage >= 0.999 and positions else 0
        )
        effective = max(coverage, 0.9 if full >= 0.85 else 0.0)
        confidence = effective + 0.1 * full
        key = (effective, position_rank, full)
        if best is None or best_key is None or key > best_key:
            best = (confidence, entry, matched)
            best_key = key
    if best is None or best_key is None or best_key[0] < 0.5:
        return None
    return best

def _music_score_artist_tracks(
    artist_uri: str,
    title_query: str,
    entries: list[dict],
    extra_title_query: str = "",
) -> list[tuple[float, dict]]:
    scored: list[tuple[float, dict]] = []
    for entry in entries:
        if entry.get("type") != "track":
            continue
        if artist_uri not in (entry.get("artist_uris") or []):
            continue
        score = _music_title_score(title_query, entry)
        if extra_title_query and extra_title_query != title_query:
            score = max(score, _music_title_score(extra_title_query, entry))
        scored.append((score, entry))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored

def _music_resolve_artist_tracks(
    query: str, artist_entry: dict, entries: list[dict], limit: int
) -> list[tuple[float, dict]]:
    artist_tokens = artist_entry.get("_artist_set") or set()
    remaining = [
        token
        for token in _music_index_tokens_keep_digits(_music_latin_en(query))
        if not any(_music_index_token_match(token, artist) for artist in artist_tokens)
    ]
    full_title_query = " ".join(remaining)
    title_tokens = _music_index_title_tokens(full_title_query)
    title_query = " ".join(title_tokens)
    had_title = bool(full_title_query)
    artist_uri = artist_entry.get("uri") or ""
    artist_fallback = [
        (max(0.9, min(1.0, 0.9 + 0.1 * len(artist_tokens))), artist_entry)
    ]

    scored = (
        _music_score_artist_tracks(
            artist_uri,
            title_query or full_title_query,
            entries,
            full_title_query,
        )
        if full_title_query
        else []
    )
    top_score = scored[0][0] if scored else 0.0

    # Tokenisation can split the artist ("трэви" -> "tre vi") or drop the
    # punctuation of the title ("fe!n" -> "fe").  Retry with the last spoken
    # word verbatim; it preserves both spelling and punctuation.
    words = (query or "").split()
    last_word = words[-1] if words else ""
    last_is_artist = bool(last_word) and any(
        _music_index_token_match(last_word, artist) for artist in artist_tokens
    )
    if (not scored or top_score < 0.70) and last_word and not last_is_artist:
        fallback = _music_score_artist_tracks(artist_uri, last_word, entries)
        fallback_top = fallback[0][0] if fallback else 0.0
        if fallback_top >= 0.85 and fallback_top > top_score:
            scored = fallback
            top_score = fallback_top

    if not scored:
        return artist_fallback if not had_title else []

    scored = _music_prefer_normal(scored, query)
    unique: list[tuple[float, dict]] = []
    seen: set[str] = set()
    for score, entry in scored:
        key = _music_norm(entry.get("name") or "")
        if key in seen:
            continue
        seen.add(key)
        unique.append((score, entry))
    if not unique:
        return artist_fallback if not had_title else []

    top_score, top_entry = unique[0]
    second_score = unique[1][0] if len(unique) > 1 else 0.0
    if top_score >= 0.70 and top_score - second_score >= 0.08:
        return [(0.90, top_entry)] + unique[1:limit]
    if top_score >= 0.70:
        return [(0.78, top_entry)] + unique[1:limit]
    return [(0.60, top_entry)] + unique[1:limit]

async def _music_index_resolve(
    query: str, media_type: str = "", limit: int = 10
) -> list[tuple[float, dict]]:
    entries = await _music_get_index()
    artist_tracks: list[tuple[float, dict]] | None = None
    artist_matched: list[str] = []
    if not media_type or media_type == "track":
        artist_hit = _music_find_artist(query, entries)
        if artist_hit is not None:
            _, artist_entry, matched = artist_hit
            artist_matched = matched
            tracks = _music_resolve_artist_tracks(query, artist_entry, entries, limit)
            if tracks:
                # For a track-only lookup, a bare artist name is not an answer.
                if not (media_type == "track" and tracks[0][1].get("type") == "artist"):
                    artist_tracks = tracks

    if artist_tracks:
        top_score, top_entry = artist_tracks[0]
        if top_entry.get("type") == "artist":
            # A true bare artist answer needs token evidence.  A full-score-only
            # false artist must compete with track titles ("f.o.r.e.v.e.r").
            if artist_matched:
                return artist_tracks[:limit]
            artist_tracks = None
        elif top_score >= 0.85 and (
            not media_type or top_entry.get("type") == media_type
        ):
            return artist_tracks[:limit]

    scored: list[tuple[float, dict]] = []
    for entry in entries:
        if media_type and entry.get("type") != media_type:
            continue
        if entry.get("type") == "artist":
            score = _music_title_score(query, entry)
        else:
            title = _music_title_score(query, entry)
            artist = _music_artist_score(query, entry)
            score = max(title, 0.75 * title + 0.25 * artist)
            if artist >= 0.9 and title < 0.4:
                score = min(score, 0.70)
        if media_type and entry.get("type") == media_type:
            score += 0.05
        scored.append((min(score, 1.0), entry))
    # On equal scores a track is a better answer than an album with the same
    # name when the user did not ask for an album.
    scored.sort(
        key=lambda pair: (pair[0], pair[1].get("type") == "track"),
        reverse=True,
    )
    scored = _music_prefer_normal(scored, query)
    if artist_tracks and (not scored or artist_tracks[0][0] >= scored[0][0]):
        return artist_tracks[:limit]
    return scored[:limit]

async def _music_resolve(
    query: str, media_type: str = "", limit: int = 10
) -> tuple[dict | None, list[dict], float]:
    """Find the closest library item, tolerating STT typos in the query."""
    query = _music_strip_prefix(query)
    index_hits: list[tuple[float, dict]] = []
    try:
        index_hits = await _music_index_resolve(query, media_type, limit)
    except Exception as exc:
        print(f"music index resolve error={exc!r}", flush=True)
    play_threshold = 0.65 if _music_wants_alternate(query) else 0.85
    if index_hits and index_hits[0][0] >= play_threshold:
        items = [_music_index_item(entry) for _, entry in index_hits]
        print(
            f"music index match={items[0]['name']!r} score={index_hits[0][0]:.2f}",
            flush=True,
        )
        return items[0], items[:limit], index_hits[0][0]

    exact = _music_flat_results(
        await _music_search_results(query, media_type, limit=limit)
    )
    if exact:
        if not _music_wants_alternate(query):
            scored_exact = [
                (_music_similarity(query, item, media_type), item) for item in exact
            ]
            best_similarity = max(score for score, _ in scored_exact)
            alternate_names = [
                item.get("name") or ""
                for score, item in scored_exact
                if item.get("alternate") and score >= best_similarity - 0.05
            ]
            if alternate_names:
                for index, item in enumerate(exact):
                    if not item.get("alternate") and any(
                        _music_same_song_name(item.get("name") or "", name)
                        for name in alternate_names
                    ):
                        if index:
                            exact.insert(0, exact.pop(index))
                        break
        return exact[0], exact[:limit], 1.0
    if index_hits and index_hits[0][0] >= 0.65:
        items = [_music_index_item(entry) for _, entry in index_hits]
        print(
            f"music index match={items[0]['name']!r} score={index_hits[0][0]:.2f}",
            flush=True,
        )
        return items[0], items[:limit], index_hits[0][0]

    pool: list[dict] = []
    tokens = _music_tokens(query)

    async def collect(media: str) -> list[dict]:
        found: list[dict] = []
        for token in tokens:
            try:
                found.extend(
                    _music_flat_results(
                        await _music_search_results(token, media, limit=25)
                    )
                )
            except Exception:
                continue
        return found

    pool.extend(await collect(media_type))
    if media_type:
        best_typed = max(
            (_music_similarity(query, item, media_type) for item in pool), default=0.0
        )
        if best_typed < 0.75:
            # The caller may have guessed the media type wrong.
            pool.extend(await collect(""))

    deduped: dict[str, dict] = {}
    for item in pool:
        if item.get("uri"):
            deduped.setdefault(item["uri"], item)
    if not deduped:
        return None, [], 0.0

    ranked = sorted(
        ((_music_similarity(query, item, media_type), item) for item in deduped.values()),
        key=lambda pair: pair[0],
        reverse=True,
    )
    ranked = _music_prefer_normal(ranked, query)
    return ranked[0][1], [item for _, item in ranked[:limit]], ranked[0][0]

async def _music_resolve_with_tail(
    query: str, media_type: str = "", limit: int = 5
) -> tuple[dict | None, list[dict], float]:
    item, candidates, score = await _music_resolve(query, media_type, limit)
    if item is not None and score >= 0.85:
        return item, candidates, score
    if media_type and media_type != "track":
        return item, candidates, score
    words = (query or "").split()
    for count in (3, 2):
        if len(words) <= count:
            continue
        tail = " ".join(words[-count:])
        if tail == query:
            continue
        try:
            alt_item, alt_candidates, alt_score = await _music_resolve(
                tail, media_type, limit
            )
        except Exception:
            continue
        if alt_item is not None and alt_score >= 0.85:
            print(
                f"music_play tail fallback={tail!r} score={alt_score:.2f}",
                flush=True,
            )
            return alt_item, alt_candidates, alt_score
    return item, candidates, score

@mcp.tool()
async def music_play(query: str = "", media_type: str = "") -> dict:
    """Включить музыку из Jellyfin на колонке в гостиной.

    Без query — случайная очередь из 50 треков. С query — исполнитель, альбом,
    трек или плейлист по названию. media_type: artist/album/track/playlist.
    Если пользователь сказал просто «включи музыку», вызывай без query и не
    спрашивай, что включить.
    """
    if err := music_ready():
        return err
    print(f"music_play query={query!r} media_type={media_type!r}", flush=True)
    if not query.strip():
        try:
            response = await ha_service(
                "music_assistant/get_library",
                {
                    "config_entry_id": MUSIC_CONFIG_ENTRY,
                    "media_type": "track",
                    "order_by": "random",
                    "limit": MUSIC_RANDOM_LIMIT,
                    "offset": 0,
                },
                return_response=True,
            )
            uris = [item["uri"] for item in (response.get("items") or []) if item.get("uri")]
            if not uris:
                return {"status": "error", "message": "В библиотеке Jellyfin не нашлось треков."}
            await ha_service(
                "music_assistant/play_media",
                {
                    "entity_id": MUSIC_PLAYER,
                    "media_id": uris,
                    "media_type": "track",
                    "enqueue": "replace",
                },
            )
        except Exception as exc:
            return {"status": "error", "message": f"Не удалось включить музыку: {exc}"}
        return {
            "status": "ok",
            "message": "Включаю случайную музыку из Jellyfin в гостиной.",
            "tracks": len(uris),
        }

    query = _music_strip_prefix(query)
    try:
        item, candidates, score = await _music_resolve_with_tail(
            query, media_type, limit=5
        )
        if item is None or score < 0.65:
            print(f"music_play not_found score={score:.2f}", flush=True)
            return {"status": "not_found", "message": f"Не нашёл «{query}» в Jellyfin."}
        ambiguous_threshold = 0.65 if _music_wants_alternate(query) else 0.85
        if score < ambiguous_threshold:
            names = [c["name"] for c in candidates[:3]]
            print(
                f"music_play ambiguous score={score:.2f} candidates={names!r}",
                flush=True,
            )
            return {
                "status": "ambiguous",
                "message": (
                    f"Не уверен, что включить: {', '.join(names)}. Что поставить?"
                    if names
                    else f"Не уверен, что имелось в виду под «{query}»."
                ),
                "candidates": candidates,
            }
        await ha_service(
            "music_assistant/play_media",
            {
                "entity_id": MUSIC_PLAYER,
                "media_id": item["uri"],
                "media_type": item["type"],
                "enqueue": "replace",
            },
        )
        print(
            f"music_play played={item['name']!r} score={score:.2f}", flush=True
        )
    except Exception as exc:
        print(f"music_play error={exc!r}", flush=True)
        return {"status": "error", "message": f"Не удалось включить «{query}»: {exc}"}
    return {
        "status": "ok",
        "message": f"Включаю «{item['name']}» в гостиной.",
        "played": item,
        "corrected": score < 0.99,
    }

def _music_db_copy() -> str:
    """Copy the Music Assistant library DB and WAL to a writable temp path."""
    source = os.path.join(MUSIC_DB_DIR, "library.db")
    if not os.path.isfile(source):
        raise FileNotFoundError(f"Music Assistant database not found: {source}")
    temp_dir = tempfile.mkdtemp(prefix="ma-db-")
    target = os.path.join(temp_dir, "library.db")
    shutil.copyfile(source, target)
    for suffix in ("-wal", "-shm"):
        extra = source + suffix
        if os.path.isfile(extra):
            shutil.copyfile(extra, target + suffix)
    return target

async def _latest_release(artist: str, kind: str = "album") -> dict | None:
    """Find the newest release by year for an artist.

    kind:
      album       — >= 3 tracks (album or EP)
      maxi_single — exactly 2 tracks
      single/track— exactly 1 track
    """
    artist_query = (artist or "").strip()
    if not artist_query:
        return None

    entries = await _music_get_index()
    hit = _music_find_artist(artist_query, entries)
    artist_name = hit[1].get("name") if hit else artist_query
    artist_uri = hit[1].get("uri") if hit else ""

    db_path = _music_db_copy()
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            artist_id = None
            if artist_uri.startswith("library://artist/"):
                try:
                    artist_id = int(artist_uri.rsplit("/", 1)[-1])
                except ValueError:
                    artist_id = None

            row = None
            if artist_id is not None:
                row = conn.execute(
                    "SELECT item_id, name FROM artists WHERE item_id = ?",
                    (artist_id,),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT item_id, name FROM artists "
                    "WHERE lower(name) = lower(?) LIMIT 1",
                    (artist_name,),
                ).fetchone()
            if row is None:
                search_name = re.sub(r"[^0-9a-zа-яё]+", "", artist_name.lower())
                row = conn.execute(
                    "SELECT item_id, name FROM artists "
                    "WHERE search_name = ? LIMIT 1",
                    (search_name,),
                ).fetchone()
            if row is None:
                return None
            artist_id = int(row["item_id"])
            artist_name = row["name"]

            rows = conn.execute(
                """
                SELECT a.item_id, a.name, a.version, a.album_type, a.year,
                       (SELECT COUNT(*) FROM album_tracks at
                        WHERE at.album_id = a.item_id) AS track_count,
                       a.timestamp_added
                FROM albums a
                JOIN album_artists aa ON aa.album_id = a.item_id
                WHERE aa.artist_id = ?
                ORDER BY COALESCE(a.year, 0) DESC,
                         COALESCE(a.timestamp_added, 0) DESC,
                         a.name
                """,
                (artist_id,),
            ).fetchall()

            if kind == "album":
                wanted = lambda count: count >= 3
            elif kind == "maxi_single":
                wanted = lambda count: count == 2
            elif kind in ("single", "track"):
                wanted = lambda count: count == 1
            else:
                return None

            for album in rows:
                track_count = int(album["track_count"] or 0)
                if not wanted(track_count):
                    continue
                album_id = int(album["item_id"])
                result = {
                    "kind": kind,
                    "artist": artist_name,
                    "album": {
                        "type": "album",
                        "name": album["name"] or "",
                        "uri": f"library://album/{album_id}",
                        "version": album["version"] or "",
                        "album_type": album["album_type"] or "",
                        "year": album["year"],
                        "artists": [artist_name],
                    },
                    "tracks": track_count,
                    "track": None,
                }
                if kind in ("single", "track"):
                    track = conn.execute(
                        """
                        SELECT t.item_id, t.name
                        FROM tracks t
                        JOIN album_tracks at ON at.track_id = t.item_id
                        WHERE at.album_id = ?
                        ORDER BY at.disc_number, at.track_number, t.name
                        LIMIT 1
                        """,
                        (album_id,),
                    ).fetchone()
                    if track is None:
                        continue
                    result["track"] = {
                        "type": "track",
                        "name": track["name"] or "",
                        "uri": f"library://track/{int(track['item_id'])}",
                    }
                return result
            return None
        finally:
            conn.close()
    finally:
        shutil.rmtree(os.path.dirname(db_path), ignore_errors=True)

@mcp.tool()
async def music_play_latest_album(artist: str = "") -> dict:
    """Включить последний альбом или EP исполнителя (3 и более треков)."""
    if err := music_ready():
        return err
    print(f"music_play_latest_album artist={artist!r}", flush=True)
    try:
        candidate = await _latest_release(artist, "album")
    except Exception as exc:
        print(f"music_play_latest_album error={exc!r}", flush=True)
        return {"status": "error", "message": f"Не удалось найти альбом: {exc}"}
    if not candidate:
        return {
            "status": "not_found",
            "message": f"Не нашёл альбом или EP у «{artist}».",
        }
    album = candidate["album"]
    await ha_service(
        "music_assistant/play_media",
        {
            "entity_id": MUSIC_PLAYER,
            "media_id": album["uri"],
            "media_type": "album",
            "enqueue": "replace",
        },
    )
    return {
        "status": "ok",
        "message": (
            f"Включаю последний альбом {candidate['artist']} — «{album['name']}»."
        ),
        "album": album,
        "tracks": candidate["tracks"],
    }

@mcp.tool()
async def music_play_latest_track(artist: str = "", kind: str = "track") -> dict:
    """Включить последний трек, сингл или макси-сингл исполнителя.

    kind:
      track/single — ровно 1 трек
      maxi_single  — ровно 2 трека
    """
    if err := music_ready():
        return err
    kind = (kind or "track").strip().lower()
    if kind not in ("track", "single", "maxi_single"):
        kind = "track"
    print(
        f"music_play_latest_track artist={artist!r} kind={kind!r}",
        flush=True,
    )
    try:
        candidate = await _latest_release(artist, kind)
    except Exception as exc:
        print(f"music_play_latest_track error={exc!r}", flush=True)
        return {"status": "error", "message": f"Не удалось найти трек: {exc}"}
    if not candidate:
        label = "макси-сингл" if kind == "maxi_single" else "сингл"
        return {
            "status": "not_found",
            "message": f"Не нашёл {label} у «{artist}».",
        }
    album = candidate["album"]
    if kind == "maxi_single":
        await ha_service(
            "music_assistant/play_media",
            {
                "entity_id": MUSIC_PLAYER,
                "media_id": album["uri"],
                "media_type": "album",
                "enqueue": "replace",
            },
        )
        message = (
            f"Включаю последний макси-сингл {candidate['artist']} — "
            f"«{album['name']}»."
        )
        track = None
    else:
        track = candidate["track"]
        await ha_service(
            "music_assistant/play_media",
            {
                "entity_id": MUSIC_PLAYER,
                "media_id": track["uri"],
                "media_type": "track",
                "enqueue": "replace",
            },
        )
        label = "трек" if kind == "track" else "сингл"
        message = (
            f"Включаю последний {label} {candidate['artist']} — "
            f"«{track['name']}»."
        )
    return {
        "status": "ok",
        "message": message,
        "album": album,
        "track": track,
        "tracks": candidate["tracks"],
    }

@mcp.tool()
async def music_search(query: str, media_type: str = "") -> dict:
    """Найти музыку в Jellyfin по названию (исполнитель/альбом/трек/плейлист)."""
    if err := music_ready():
        return err
    print(f"music_search query={query!r} media_type={media_type!r}", flush=True)
    if not query.strip():
        return {"status": "error", "message": "Укажите название."}
    try:
        best, candidates, score = await _music_resolve(query, media_type, limit=10)
    except Exception as exc:
        return {"status": "error", "message": f"Поиск не удался: {exc}"}
    if best is None:
        return {"status": "not_found", "message": f"В Jellyfin ничего не найдено по «{query}»."}
    return {
        "status": "ok",
        "count": len(candidates),
        "results": candidates,
        "corrected": score < 0.99,
        "message": "; ".join(f"{x['name']} ({x['type']})" for x in candidates[:5]),
    }

@mcp.tool()
async def music_status() -> dict:
    """Что сейчас играет на колонке в гостиной."""
    if err := music_ready():
        return err
    try:
        state = await ha_state(MUSIC_PLAYER)
    except Exception as exc:
        return {"status": "error", "message": f"Не удалось получить состояние: {exc}"}
    attrs = state.get("attributes") or {}
    return {
        "status": "ok",
        "state": state.get("state"),
        "title": attrs.get("media_title"),
        "artist": attrs.get("media_artist"),
        "album": attrs.get("media_album_name"),
        "volume": attrs.get("volume_level"),
        "message": music_message_for(state),
    }

@mcp.tool()
async def music_pause() -> dict:
    """Поставить музыку в гостиной на паузу."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_pause", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Пауза."}

@mcp.tool()
async def music_resume() -> dict:
    """Продолжить музыку в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_play", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Продолжаю."}

@mcp.tool()
async def music_stop() -> dict:
    """Остановить музыку в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_stop", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Музыка остановлена."}

@mcp.tool()
async def music_next() -> dict:
    """Следующий трек в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_next_track", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Следующий трек."}

@mcp.tool()
async def music_previous() -> dict:
    """Предыдущий трек в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_previous_track", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Предыдущий трек."}
