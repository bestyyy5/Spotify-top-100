
import os
import re
import requests
from bs4 import BeautifulSoup

CLIENT_ID = os.environ["SPOTIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["SPOTIFY_REFRESH_TOKEN"]
PLAYLIST_ID = os.environ["SPOTIFY_PLAYLIST_ID"]

# Retrieve the all-time Spotify rankings
response = requests.get(
    "https://kworb.net/spotify/songs.html",
    headers={"User-Agent": "Mozilla/5.0"},
    timeout=60
)
response.raise_for_status()

soup = BeautifulSoup(response.text, "html.parser")
table = soup.find("table")

if table is None:
    raise RuntimeError("Ranking table not found.")

tracks = []

for row in table.select("tbody tr"):
    for link in row.select("a[href]"):
        href = link["href"]
        match = re.search(
            r"(?:track/|track:)([A-Za-z0-9]{22})(?![A-Za-z0-9])",
            href
        )

        if match:
            uri = "spotify:track:" + match.group(1)
            if uri not in tracks:
                tracks.append(uri)
            break

    if len(tracks) == 100:
        break

# Prevent incomplete rankings from replacing the playlist
if len(tracks) != 100:
    raise RuntimeError(
        f"Found only {len(tracks)} tracks. Playlist unchanged."
    )

# Refresh Spotify access token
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

# Replace playlist with the ranked top 100
result = requests.put(
    f"https://api.spotify.com/v1/playlists/{PLAYLIST_ID}/items",
    headers={
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    },
    json={"uris": tracks},
    timeout=60
)

result.raise_for_status()

print("Successfully updated Spotify playlist with 100 songs.")
