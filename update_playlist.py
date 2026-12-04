import os
import time
import json
import re
import unicodedata
from pathlib import Path

import requests
from bs4 import BeautifulSoup

CLIENT_ID = os.environ["SPOTIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["SPOTIFY_REFRESH_TOKEN"]
PLAYLIST_ID = os.environ["SPOTIFY_PLAYLIST_ID"]

CACHE_FILE = Path("spotify_track_cache_v2.json")
TEST_MODE = os.getenv("TEST_MODE", "false").lower() == "true"

OVERRIDES = {
    ("billie eilish", "lovely"): "0u2P5u6lvoDfwTYjAADbn4",
}

TEST_SONGS = [
    ("Journey", "Don't Stop Believin'"),
    ("Eminem", "Lose Yourself"),
    ("Don Omar", "Danza Kuduro"),
    ("Maroon 5", "Payphone"),
    ("Ed Sheeran", "Photograph"),
    ("Billie Eilish", "lovely"),
    ("Elton John", "Cold Heart"),
]

UNWANTED_VERSIONS = [
    "live",
    "acoustic",
    "karaoke",
    "instrumental",
    "sped up",
    "slowed",
    "nightcore",
    "remix",
    "demo",
    "radio edit",
    "re-recorded",
    "rerecorded",
]


def log(message):
    print(message, flush=True)


def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if c.isalnum())


def cache_key(artist, title):
    return f"{normalize(artist)}::{normalize(title)}"


def load_cache():
    if CACHE_FILE.exists():
        try:
            return json.loads(
                CACHE_FILE.read_text(encoding="utf-8")
            )
        except (ValueError, OSError):
            pass

    return {"tracks": {}, "playlists": {}}


cache = load_cache()
track_cache = cache.setdefault("tracks", {})
playlist_cache = cache.setdefault("playlists", {})


def save_cache():
    temp_file = CACHE_FILE.with_suffix(".tmp")

    temp_file.write_text(
        json.dumps(cache, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    temp_file.replace(CACHE_FILE)


log("Starting Spotify playlist update...")

# Authenticate with Spotify
token_response = requests.post(
    "https://accounts.spotify.com/api/token",
    auth=(CLIENT_ID, CLIENT_SECRET),
    data={
        "grant_type": "refresh_token",
        "refresh_token": REFRESH_TOKEN
    },
    timeout=30
)

token_response.raise_for_status()

headers = {
    "Authorization": "Bearer "
    + token_response.json()["access_token"],
    "Content-Type": "application/json"
}

log("Spotify authentication successful.")


def spotify_request(method, endpoint, **kwargs):

    for attempt in range(5):

        result = requests.request(
            method,
            endpoint,
            headers=headers,
            timeout=60,
            **kwargs
        )

        if result.status_code == 429:

            wait = int(
                result.headers.get("Retry-After", "10")
            )

            log(
                f"Spotify rate limit reached. "
                f"Retry after {wait} seconds."
            )

            if wait > 300:

                save_cache()

                raise RuntimeError(
                    f"Spotify requested a wait of "
                    f"{wait} seconds. Stopping."
                )

            time.sleep(wait + 1)
            continue

        result.raise_for_status()

        return result.json() if result.content else {}

    raise RuntimeError("Spotify rate limit exceeded.")


def spotify_get(endpoint, params=None):

    return spotify_request(
        "GET",
        endpoint,
        params=params
    )


def get_kworb_songs():

    log("Retrieving Kworb rankings...")

    response = requests.get(
        "https://kworb.net/spotify/songs.html",
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=60
    )

    response.raise_for_status()

    soup = BeautifulSoup(
        response.content,
        "html.parser",
        from_encoding="utf-8"
    )

    songs = []

    for row in soup.select("table tr"):

        cells = row.find_all("td")

        if len(cells) < 3:
            continue

        text = cells[0].get_text(" ", strip=True)

        if " - " not in text:
            continue

        artist, title = text.split(" - ", 1)

        songs.append(
            (artist.strip(), title.strip())
        )

        if len(songs) == 100:
            break

    if len(songs) != 100:
        raise RuntimeError(
            "Could not retrieve 100 songs."
        )

    log(f"Found {len(songs)} songs on Kworb.")

    return songs


def search(query):

    log(f"Spotify search: {query}")

    result = spotify_get(
        "https://api.spotify.com/v1/search",
        {
            "q": query,
            "type": "track",
            "limit": 10
        }
    )

    return result["tracks"]["items"]


def contains_unwanted(text):

    return any(
        re.search(
            r"\b" + re.escape(word) + r"\b",
            text.casefold()
        )
        for word in UNWANTED_VERSIONS
    )


def valid_track(item, artist, title):

    if not item:
        return False

    if item.get("is_playable") is False:
        return False

    if not item.get("uri"):
        return False

    # Require the correct performing artist
    artist_match = any(
        normalize(a["name"]) == normalize(artist)
        for a in item["artists"]
    )

    if not artist_match:
        return False

    name = item["name"].casefold()
    base = title.casefold()

    exact = normalize(name) == normalize(base)

    extended = (
        name.startswith(base + " - ")
        or name.startswith(base + " (")
        or name.startswith(base + " [")
    )

    if not exact and not extended:
        return False

    suffix = name[len(base):] if extended else ""

    album_name = item["album"]["name"].casefold()

    # Allow the known charted Cold Heart remix
    allowed_remix = (
        normalize(artist) == "eltonjohn"
        and normalize(title) == "coldheart"
        and (
            "pnau" in name
            or "pnau" in album_name
        )
    )

    # Respect explicitly ranked versions
    explicit_version = contains_unwanted(base)

    if not allowed_remix and not explicit_version:

        if contains_unwanted(suffix):
            return False

        # Catch remixes hidden in album names,
        # e.g. Danza Kuduro 2019 Remix
        if contains_unwanted(album_name):
            return False

    # No compilation album restriction.
    # No album artist restriction.
    # No original album preference.
    # No release date preference.

    return True


def compact_track(item):

    return {
        "id": item["id"],
        "uri": item["uri"],
        "name": item["name"],
        "album": item["album"]["name"],
        "release_date": item["album"].get(
            "release_date", "Unknown"
        )
    }


def find_track(artist, title):

    key = cache_key(artist, title)

    # Manual overrides always take priority
    override = OVERRIDES.get(
        (artist.casefold(), title.casefold())
    )

    if override:

        cached = track_cache.get(key)

        if cached and cached["id"] == override:
            return cached

        log(f"Using manual override: {artist} - {title}")

        item = spotify_get(
            f"https://api.spotify.com/v1/tracks/{override}"
        )

        track = compact_track(item)

        track_cache[key] = track
        save_cache()

        return track

    # Reuse previously matched tracks
    if not TEST_MODE and key in track_cache:

        log(f"Cache hit: {artist} - {title}")

        return track_cache[key]

    queries = [
        f"{title} {artist}",
        f"track:{title} artist:{artist}",
        f"{artist} {title}"
    ]

    for query in queries:

        results = search(query)

        for position, item in enumerate(results, 1):

            if TEST_MODE and item:

                log(
                    f"  Result #{position}: "
                    f"{item['name']} | "
                    f"{item['album']['name']} | "
                    f"{item['id']}"
                )

            if not valid_track(item, artist, title):
                continue

            # Immediately accept the first valid result.
            # Preserve Spotify's returned search order.

            track = compact_track(item)

            log(
                f"Selected Spotify search result "
                f"#{position}"
            )

            if not TEST_MODE:

                track_cache[key] = track
                save_cache()

            return track

        time.sleep(0.5)

    return None


if TEST_MODE:

    log("TEST MODE: Playlist will not be modified.")

    songs = TEST_SONGS

else:

    songs = get_kworb_songs()


tracks = []
unmatched = []

log("Matching songs against Spotify...")

for rank, (artist, title) in enumerate(songs, 1):

    log(
        f"Searching #{rank}/{len(songs)}: "
        f"{artist} - {title}"
    )

    item = find_track(artist, title)

    if item is None:

        unmatched.append(
            f"#{rank}: {artist} - {title}"
        )

        log(f"WARNING: No valid match at #{rank}")

        continue

    uri = item["uri"]

    if uri in tracks:

        unmatched.append(
            f"#{rank}: Duplicate track"
        )

        continue

    tracks.append(uri)

    log(
        f"MATCHED #{rank}: {artist} - {title}"
        f" | Album: {item['album']}"
        f" | Released: {item['release_date']}"
        f" | Track ID: {item['id']}"
    )

    time.sleep(0.5)


if TEST_MODE:

    log("\nTest completed.")
    log(f"Matched {len(tracks)}/{len(songs)} songs.")
    log("Existing Spotify playlist was not modified.")

    if unmatched:

        for song in unmatched:
            log(song)

    raise SystemExit(0)


# Protect existing playlist
if unmatched or len(tracks) != 100:

    log("\nUnmatched songs:")

    for song in unmatched:
        log(song)

    raise RuntimeError(
        f"Matched {len(tracks)}/100 songs. "
        "Playlist unchanged."
    )


# Check whether the playlist has changed
previous = playlist_cache.get(PLAYLIST_ID, {})

if previous.get("uris") == tracks:

    current = spotify_get(
        f"https://api.spotify.com/v1/playlists/{PLAYLIST_ID}",
        params={"fields": "snapshot_id"}
    )

    if (
        previous.get("snapshot_id")
        and current.get("snapshot_id")
        == previous["snapshot_id"]
    ):

        log("Rankings and playlist unchanged.")
        log("No Spotify playlist update required.")

        save_cache()

        raise SystemExit(0)


# Replace playlist in ranking order
log("All 100 songs matched. Updating playlist...")

result = spotify_request(
    "PUT",
    f"https://api.spotify.com/v1/playlists/{PLAYLIST_ID}/items",
    json={"uris": tracks}
)

playlist_cache[PLAYLIST_ID] = {
    "uris": tracks,
    "snapshot_id": result.get("snapshot_id")
}

save_cache()

log(
    "Successfully updated Spotify playlist "
    "with 100 preferred releases."
)
