
import os
import time
import unicodedata
import requests
from bs4 import BeautifulSoup

CLIENT_ID = os.environ["SPOTIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["SPOTIFY_REFRESH_TOKEN"]
PLAYLIST_ID = os.environ["SPOTIFY_PLAYLIST_ID"]

# Get Spotify access token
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
access_token = token_response.json()["access_token"]

headers = {
    "Authorization": f"Bearer {access_token}",
    "Content-Type": "application/json"
}

# Get Kworb rankings
response = requests.get(
    "https://kworb.net/spotify/songs.html",
    headers={"User-Agent": "Mozilla/5.0"},
    timeout=60
)
response.raise_for_status()

soup = BeautifulSoup(response.text, "html.parser")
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
    raise RuntimeError(
        f"Found only {len(songs)} songs. Playlist unchanged."
    )

print(f"Found {len(songs)} songs on Kworb.")

def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if c.isalnum())

# Search Spotify
tracks = []

for rank, (artist, title) in enumerate(songs, 1):

    for attempt in range(5):
        result = requests.get(
            "https://api.spotify.com/v1/search",
            headers=headers,
            params={
                "q": f"track:{title} artist:{artist}",
                "type": "track",
                "limit": 10
            },
            timeout=30
        )

        if result.status_code == 429:
            wait = int(result.headers.get("Retry-After", "10"))
            time.sleep(wait + 1)
            continue

        result.raise_for_status()
        break
    else:
        raise RuntimeError("Spotify search rate limit exceeded.")

    items = result.json()["tracks"]["items"]

        artist_matches = [
        item for item in items
        if any(
            normalize(a["name"]) == normalize(artist)
            for a in item["artists"]
        )
    ]

    # Prefer exact song titles
    matches = [
        item for item in artist_matches
        if normalize(item["name"]) == normalize(title)
    ]

    # Allow additional soundtrack or featured artist text
    if not matches:
        matches = [
            item for item in artist_matches
            if item["name"].casefold().startswith(
                title.casefold() + " - "
            )
            or item["name"].casefold().startswith(
                title.casefold() + " ("
            )
        ]

    if not matches:
        raise RuntimeError(
            f"No exact match for #{rank}: {artist} - {title}. "
            "Playlist unchanged."
        )

    uri = matches[0]["uri"]

    if uri in tracks:
        raise RuntimeError("Duplicate track found. Playlist unchanged.")

    tracks.append(uri)
    print(f"#{rank}: {artist} - {title}")

    time.sleep(0.5)

# Safety check
if len(tracks) != 100:
    raise RuntimeError("Incomplete track list. Playlist unchanged.")

# Replace playlist in ranking order
result = requests.put(
    f"https://api.spotify.com/v1/playlists/{PLAYLIST_ID}/items",
    headers=headers,
    json={"uris": tracks},
    timeout=60
)

result.raise_for_status()

print("Successfully updated Spotify playlist with 100 songs.")
