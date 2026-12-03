
import os
import time
import unicodedata
import requests
from bs4 import BeautifulSoup

CLIENT_ID = os.environ["SPOTIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["SPOTIFY_REFRESH_TOKEN"]
PLAYLIST_ID = os.environ["SPOTIFY_PLAYLIST_ID"]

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

# Retrieve Kworb rankings
response = requests.get(
    "https://kworb.net/spotify/songs.html",
    headers={"User-Agent": "Mozilla/5.0"},
    timeout=60
)
response.raise_for_status()

soup = BeautifulSoup(response.content, "html.parser", from_encoding="utf-8")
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

print(f"Found {len(songs)} songs on Kworb.")

def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if c.isalnum())

def search(query):
    for attempt in range(5):
        result = requests.get(
            "https://api.spotify.com/v1/search",
            headers=headers,
            params={
                "q": query,
                "type": "track",
                "limit": 10
            },
            timeout=30
        )

        if result.status_code == 429:
            time.sleep(int(result.headers.get("Retry-After", "10")) + 1)
            continue

        result.raise_for_status()
        return result.json()["tracks"]["items"]

    raise RuntimeError("Spotify rate limit exceeded.")

def find_track(artist, title):
    queries = [
        f"track:{title} artist:{artist}",
        f"{artist} {title}"
    ]

    for query in queries:
        items = search(query)

        artist_matches = [
            item for item in items
            if any(
                normalize(a["name"]) == normalize(artist)
                for a in item["artists"]
            )
        ]

        # Exact title match
        for item in artist_matches:
            if normalize(item["name"]) == normalize(title):
                return item

        # Allow extended titles and soundtrack names
        for item in artist_matches:
            name = item["name"].casefold()
            base = title.casefold()

            if name.startswith(base + " - ") or name.startswith(base + " ("):
                return item

    return None

tracks = []
unmatched = []

for rank, (artist, title) in enumerate(songs, 1):
    item = find_track(artist, title)

    if item is None:
        unmatched.append(f"#{rank}: {artist} - {title}")
        print(f"WARNING: No match for #{rank}: {artist} - {title}")
        continue

    uri = item["uri"]

    if uri in tracks:
        unmatched.append(f"#{rank}: Duplicate track")
        continue

    tracks.append(uri)

    print(f"#{rank}: {artist} - {title} -> {item['name']}")
    time.sleep(0.5)

# Report all unmatched songs before stopping
if unmatched:
    print("\nUnmatched songs:")
    for song in unmatched:
        print(song)

    raise RuntimeError(
        f"Matched {len(tracks)}/100 songs. Playlist unchanged."
    )

if len(tracks) != 100:
    raise RuntimeError("Incomplete track list. Playlist unchanged.")

# Replace playlist with ranked tracks
result = requests.put(
    f"https://api.spotify.com/v1/playlists/{PLAYLIST_ID}/items",
    headers=headers,
    json={"uris": tracks},
    timeout=60
)

result.raise_for_status()

print("Successfully updated Spotify playlist with 100 songs.")
