import os
import time
import unicodedata
import requests
from bs4 import BeautifulSoup

CLIENT_ID = os.environ["SPOTIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["SPOTIFY_REFRESH_TOKEN"]
PLAYLIST_ID = os.environ["SPOTIFY_PLAYLIST_ID"]

# Manually specified preferred track versions
OVERRIDES = {
    ("billie eilish", "lovely"): "0u2P5u6lvoDfwTYjAADbn4",
}

def log(message):
    print(message, flush=True)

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
    "Authorization": "Bearer " + token_response.json()["access_token"],
    "Content-Type": "application/json"
}

log("Spotify authentication successful.")

# Retrieve Kworb rankings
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
    songs.append((artist.strip(), title.strip()))

    if len(songs) == 100:
        break

if len(songs) != 100:
    raise RuntimeError("Could not retrieve 100 songs.")

log(f"Found {len(songs)} songs on Kworb.")

def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if c.isalnum())

def spotify_get(endpoint, params=None):

    for attempt in range(5):

        result = requests.get(
            endpoint,
            headers=headers,
            params=params,
            timeout=30
        )

        if result.status_code == 429:

            wait = int(result.headers.get("Retry-After", "10"))

            log(
                f"Spotify rate limit reached. "
                f"Retry after {wait} seconds."
            )

            if wait > 300:
                raise RuntimeError(
                    f"Spotify requested a wait of {wait} seconds. "
                    "Stopping to protect the existing playlist."
                )

            time.sleep(wait + 1)
            continue

        result.raise_for_status()
        return result.json()

    raise RuntimeError("Spotify rate limit exceeded.")

def search(query):

    result = spotify_get(
        "https://api.spotify.com/v1/search",
        {
            "q": query,
            "type": "track",
            "limit": 10
        }
    )

    return result["tracks"]["items"]

def find_track(artist, title):

    # Use manually selected preferred versions
    override = OVERRIDES.get(
        (artist.casefold(), title.casefold())
    )

    if override:

        log(f"Using manual override for {artist} - {title}")

        return spotify_get(
            f"https://api.spotify.com/v1/tracks/{override}"
        )

    # Prioritize natural Spotify search results
    queries = [
        f"{title} {artist}",
        f"track:{title} artist:{artist}",
        f"{artist} {title}"
    ]

    unwanted_versions = [
        "live",
        "acoustic",
        "karaoke",
        "instrumental",
        "sped up",
        "slowed",
        "nightcore",
        "remix",
        "demo",
        "radio edit"
    ]

    fallback = None

    for query in queries:

        results = search(query)

        for item in results:

            if not item:
                continue

            if item.get("is_playable") is False:
                continue

            # Require correct artist
            artist_match = any(
                normalize(a["name"]) == normalize(artist)
                for a in item["artists"]
            )

            if not artist_match:
                continue

            name = item["name"].casefold()
            base = title.casefold()

            exact = normalize(name) == normalize(base)

            extended = (
                name.startswith(base + " - ")
                or name.startswith(base + " (")
            )

            if not exact and not extended:
                continue

            suffix = name[len(base):] if extended else ""

            # Exclude unwanted versions
            if any(
                word in suffix and word not in base
                for word in unwanted_versions
            ):

                # Allow known charted remix
                if not (
                    normalize(artist) == "eltonjohn"
                    and normalize(title) == "coldheart"
                    and "pnau" in name
                ):
                    continue

            album = item["album"]

            # Exclude compilation albums
            if album.get("album_type") == "compilation":
                continue

            # Require original artist on the album
            album_artists = album.get("artists", [])

            own_release = any(
                normalize(a["name"]) == normalize(artist)
                for a in album_artists
            )

            if not own_release:
                continue

            # Immediately return the first valid exact match
            # Preserve Spotify's natural search ranking
            # Do not penalize deluxe or expanded editions
            if exact:
                return item

            # Save the first valid extended-title version
            if fallback is None:
                fallback = item

        # Only perform another search if necessary
        time.sleep(0.5)

    return fallback

tracks = []
unmatched = []

log("Matching songs against Spotify...")

for rank, (artist, title) in enumerate(songs, 1):

    log(f"Searching #{rank}/100: {artist} - {title}")

    item = find_track(artist, title)

    if item is None:

        unmatched.append(f"#{rank}: {artist} - {title}")

        log(
            f"WARNING: No valid release for "
            f"#{rank}: {artist} - {title}"
        )

        continue

    uri = item["uri"]

    if uri in tracks:

        unmatched.append(f"#{rank}: Duplicate track")

        log(f"WARNING: Duplicate track at #{rank}")

        continue

    tracks.append(uri)

    log(
        f"MATCHED #{rank}: {artist} - {title}"
        f" | Album: {item['album']['name']}"
        f" | Released: {item['album'].get('release_date', 'Unknown')}"
        f" | Track ID: {item['id']}"
    )

    time.sleep(0.5)

# Protect existing playlist if any tracks are missing
if unmatched or len(tracks) != 100:

    log("\nUnmatched songs:")

    for song in unmatched:
        log(song)

    raise RuntimeError(
        f"Matched {len(tracks)}/100 songs. Playlist unchanged."
    )

# Replace playlist in ranking order
log("All 100 songs matched. Updating playlist...")

result = requests.put(
    f"https://api.spotify.com/v1/playlists/{PLAYLIST_ID}/items",
    headers=headers,
    json={"uris": tracks},
    timeout=60
)

result.raise_for_status()

log("Successfully updated Spotify playlist with 100 preferred releases.")
