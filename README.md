# digger

> **Educational and personal use only.** digger is a study project demonstrating API
> integration, fuzzy matching, and local media management. The author does not host,
> store, or distribute any copyrighted content and accepts no liability for how you use
> this tool. You are solely responsible for ensuring your use complies with the laws of
> your jurisdiction and the Terms of Service of any platform you connect to.
> **Only use digger to access content you are legally entitled to access.**
> See [DISCLAIMER.md](DISCLAIMER.md) for the full legal notice.

Match your **Spotify** or **SoundCloud** playlists against your local audio files, then
fill the gaps by downloading the missing tracks from
[Soulseek](https://www.slsknet.org/) via [**slskd**](https://github.com/slskd/slskd)
or directly from [SoundCloud](https://soundcloud.com/) via
[yt-dlp](https://github.com/yt-dlp/yt-dlp).

The idea in one line: *"Here's everything I have saved — which of these do I already
own as real audio files, and which am I missing? Go grab the rest."*

Use it from the **command line**, or run `digger serve` for a **local web app** that
opens in your browser — no terminal knowledge required.

---

## How it works

```
Spotify or SoundCloud playlists ──┐
                                  ├──► fuzzy matcher ──► matched / uncertain / unmatched
Local audio files (SQLite index) ─┘                            │
                                                               └──► Soulseek (slskd)
                                                                    SoundCloud (yt-dlp)
```

1. **Scan** — Walk your music directories, read tags with [mutagen](https://mutagen.readthedocs.io/),
   and store everything in a local SQLite index (`~/.digger/index.db`). Scanning is
   *incremental*: only changed files (by modification time) are re-read. Duplicate
   tracks are detected and the lower-quality copies are flagged
   (`flac > wav = aiff > m4a > mp3 > ogg`).
2. **Fetch** — Pull tracks from Spotify playlists / Liked Songs via the Spotify Web API,
   or from any public SoundCloud set/user URL via yt-dlp.
3. **Match** — Normalize both sides (strip `(feat. …)`, `(Remastered)`, punctuation,
   accents, case) and fuzzy-compare with [rapidfuzz](https://github.com/rapidfuzz/RapidFuzz).
   Title and artist are weighted separately; track **duration** is used as a tiebreaker
   (length off by more than ~20 s is demoted to *uncertain*). Each track is classified as:
   - **matched** — score ≥ threshold (default 85)
   - **uncertain** — within 15 points below threshold or duration mismatch; review manually
   - **unmatched** — not found locally
4. **Download** — For unmatched tracks, search slskd or SoundCloud, rank candidates,
   and queue/download — interactively or fully automatically.
5. **Recap** — After a bulk download, a per-track summary shows exactly which files were
   queued, downloaded, or not found.

---

## Requirements

- **Python 3.11+**
- A **Spotify developer app** (free) for Spotify playlists —
  [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard).
  Not required for SoundCloud-only use.
- **[slskd](https://github.com/slskd/slskd)** for Soulseek downloading. digger can
  **manage it for you** — downloading the binary and running it automatically — so you
  only need a free **Soulseek account**.
  > slskd is a separate **AGPL-3.0** program. digger never bundles it; it's downloaded
  > on demand from the official GitHub releases.
- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)** *(included in the `web` extra)*
  for SoundCloud playlist fetching and direct SoundCloud downloads.
  > SoundCloud downloads may require **FFmpeg** for audio format conversion. Install via
  > your system package manager; digger falls back gracefully without it when "Any" format
  > is selected.

---

## Installation

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -e .                 # core CLI + dependencies
pip install -e '.[web]'          # …plus the web UI (FastAPI + uvicorn + yt-dlp)
pip install -e '.[web,dev]'      # …plus dev tooling (pytest, ruff, httpx)
```

---

## Configuration

Settings are stored in `~/.digger/config.toml` (readable only by you). Change them in the
web UI, or edit the file: one `KEY = "value"` line per setting, using the names below. A real
environment variable with the same name overrides the file.

Upgrading from a `.env` setup: run `digger` once from the folder holding your `.env`. It is
imported into `config.toml` if that file doesn't exist yet, and left where it is.

### Key variables

| Variable | Purpose | Default |
|---|---|---|
| `SPOTIPY_CLIENT_ID` | Spotify app client ID | *(required for Spotify)* |
| `SPOTIPY_CLIENT_SECRET` | Spotify app client secret | *(required for Spotify)* |
| `SPOTIPY_REDIRECT_URI` | OAuth redirect URI (must match your Spotify app) | `http://127.0.0.1:8888/callback` |
| `LIBRARY_DIRS` | Comma-separated directories to scan | *(none)* |
| `DB_PATH` | SQLite index location | `~/.digger/index.db` |
| `MATCH_THRESHOLD` | Fuzzy match threshold (0–100) | `85` |
| `SLSKD_URL` | slskd web API base URL | `http://localhost:5030` |
| `SLSKD_USERNAME` / `SLSKD_PASSWORD` | slskd **web-API** login (local) | `slskd` / `slskd` |
| `SLSK_USERNAME` / `SLSK_PASSWORD` | your **Soulseek account** (for managed slskd) | *(required to download)* |
| `SLSKD_MANAGED` | let digger download & run slskd | `true` |
| `SLSKD_DOWNLOADS_DIR` | where downloads are saved | `~/.digger/slskd/downloads` |
| `SLSKD_SHARE_DIRS` | folders to share on Soulseek (comma-sep) | *(none)* |
| `SC_OAUTH_TOKEN` | SoundCloud OAuth token for full playlist metadata | *(optional)* |
| `SC_COOKIES_FILE` | Path to a Netscape-format SoundCloud cookie file | *(optional)* |
| `DOWNLOAD_SOURCE` | `soulseek` \| `soundcloud` \| `both` | `both` |
| `DOWNLOAD_FORMAT_PREF` | `any` \| `flac` \| `mp3` \| `m4a` \| `wav` \| `ogg` | `any` |
| `DOWNLOAD_MIN_BITRATE` | Minimum bitrate filter in kbps (0 = off) | `0` |
| `DOWNLOAD_PLAYLIST_FOLDER` | Group downloads in a folder named after the playlist | `false` |

All of these can also be set directly in the web UI's **Settings** panel — no manual
file editing required.

### SoundCloud auth (optional)

Without auth, digger uses fast flat extraction for playlists. Most public tracks load
fine; private/restricted tracks show as "Unknown track (ID)" in the missing list.

Providing auth enables full metadata resolution for all accessible tracks. Use **one**:

- **OAuth token** (Option A): open SoundCloud in your browser → DevTools →
  Application → Local Storage → `soundcloud.com` → copy the value of `oauth_token`.
  Set `SC_OAUTH_TOKEN=oauth-…` in `config.toml` or paste into Settings.

- **Cookie file** (Option B): export your SoundCloud session cookies as a
  Netscape-format `.txt` file (e.g. using the "Get cookies.txt LOCALLY" browser
  extension). Set `SC_COOKIES_FILE=/path/to/cookies.txt` or browse to it in Settings.

---

## Web UI — `digger serve`

```bash
digger serve                     # → http://127.0.0.1:8765
digger serve --port 9000 --no-open
```

### Features

**Playlist matching**
- Paste any Spotify or SoundCloud playlist URL and click **Go**
- Live progress bar while fetching and matching
- Results split into matched / uncertain / missing with counts

**Downloading missing tracks**
- **Find** button per track opens a Soulseek file picker
- **Download all missing** auto-searches and queues/downloads every gap
- Progress bar updates per-track in real time (searching → queued/downloaded/skipped)
- SoundCloud downloads show speed, percentage, and ETA
- **Download recap** modal after completion — per-track table showing what was queued,
  what was downloaded, and what wasn't found, plus a summary count

**Library viewer**
- Click **Browse** on the Library card to open a searchable table of all scanned tracks
  (artist / title / album / full path, duplicates flagged)
- Search filters across all fields in real time; paginated 200 at a time
- **Export .txt** downloads the full list sorted alphabetically

**Settings panel**
- All fields pre-populated from current config when opened — no need to re-type
- **Folder browser** next to music dirs, download dir, and share dirs — navigate the
  real filesystem, create new folders inline
- **File browser** next to the SoundCloud cookie file field — navigate to and click any file
- Spotify OAuth, Soulseek account, SoundCloud auth, download preferences all in one place
- Changes written to `~/.digger/config.toml` automatically

**Download engine**
- Start / stop managed slskd from the UI
- Live transfer table with state, progress bar, and speed for all active downloads

**Status indicators**
- Spotify connection pill (green = token cached, red = not connected)
- SoundCloud auth pill (green = token or cookie file configured)

### First-time Spotify setup

In your Spotify developer dashboard, add the redirect URI shown in Settings
(e.g. `http://127.0.0.1:8765/api/spotify/callback`) to your app. Click
**Connect Spotify** in the header and authorize once — the token is cached and reused.

---

## CLI usage

### `digger scan [DIRS...]`
```bash
digger scan ~/Music
digger scan                      # uses LIBRARY_DIRS
```

### `digger match`
```bash
digger match --liked-songs
digger match -p https://open.spotify.com/playlist/XXXX --liked-songs
digger match -p <url> -t 90 --show-duplicates
```

### `digger download`
```bash
digger download -p <url> --liked-songs
digger download --liked-songs --auto-download   # pick best result automatically
```

### `digger export`
```bash
digger export                    # → digger-library.csv
digger export --format json      # → digger-library.json
digger export --all              # include duplicate files
```

### `digger run [DIRS...]`
```bash
digger run ~/Music -p <url> --liked-songs
```

### Shared scan options

| Option | Effect |
|---|---|
| `--skip-scan` | Use the existing index without scanning |
| `--force-scan` | Always rescan without prompting |
| `--max-age MINUTES` | Staleness threshold for the rescan prompt (default 60) |

---

## Project layout

```
digger/
├── cli.py              # Click command group
├── core.py             # UI-agnostic orchestration (shared by CLI and web)
├── config.py           # Settings from config.toml / environment
├── spotify/            # Spotify Web API client + track model
├── soundcloud/         # SoundCloud playlist fetcher + yt-dlp downloader
├── library/            # Filesystem scanner, SQLite index, dedup, LocalTrack model
├── matcher/            # Normalizer + rapidfuzz matching engine
├── report/             # rich table renderer (CLI only)
├── slskd/              # slskd REST client + auto/interactive downloaders
└── web/                # FastAPI app + static single-page UI (digger serve)
tests/
```

---

## Development

```bash
pip install -e '.[web,dev]'
pytest
ruff check digger tests
```

---

## Notes & caveats

- **Untagged files:** digger uses the filename stem as the title if no title tag is
  present, and leaves the artist blank. It does not guess `Artist - Title` from
  filenames — a wrong guess hurts matching more than a missing one.
- **Spotify "local files"** in playlists are skipped (no real metadata to match against).
- **SoundCloud private tracks:** tracks that are private or require a paid account to
  stream cannot be resolved even with auth — they surface as "Unknown track (ID)" in the
  missing list.
- **slskd is only required for Soulseek downloading.** `scan`, `match`, and `export` work
  entirely offline. SoundCloud downloads (yt-dlp) also work without slskd.
- Downloads land **flat** inside the download directory (or inside a playlist-named
  subfolder if `DOWNLOAD_PLAYLIST_FOLDER=true`) — no artist/uploader subfolders.
