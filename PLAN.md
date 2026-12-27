# Digger v2 plan: from downloader to crate tool

One phase = one Claude Code session = one branch. Start each session fresh, paste the prompt,
and merge only when "Done when" passes. Digger stays usable after every phase.

| Phase | What you get | Model | Effort |
|---|---|---|---|
| 0. Repair | Green tests, Spotify works again | Sonnet 5.6 | low |
| 1. Matcher | Remixes and Arabic titles handled | Opus 5.6 | high |
| 2. Structure | `app.py` split, shared services | Opus 5.6 to plan, Sonnet 5.6 to build (`opusplan`) | medium |
| 3. BPM and key | Every track analysed | Sonnet 5.6 | medium |
| 4. Crates and mixing | "What mixes with this?" and Rekordbox export | Opus 5.6 | medium |
| 5. Buy list | Missing tracks with shop links | Sonnet 5.6 | low |
| 6. New UI | A proper crate view | Opus 5.6 | medium |

If you run short of time, phases 0, 1, 3 and 4 give you most of the value.

---

## Phase 0: Repair

- Fix `test_download_auto_falls_back_to_soundcloud`: its fake `_safe_best_match` lacks the
  `allowed_formats` argument.
- `_track_from_item`: accept both `item` (new Spotify shape) and `track` (old shape).
  Skip podcast episodes, null entries and local files.
- Replace the deprecated `playlist_tracks` call with `playlist_items`.
- Fix the ruff error. Add a GitHub Action running pytest and ruff.
- `digger serve` creates two `SlskdManager` objects, so the UI treats its own engine as
  external and hides Stop. Share one instance.

**Done when:** tests and ruff pass, and one real Spotify playlist loads.

> Read CLAUDE.md and Phase 0 of PLAN.md. Do Phase 0 only. Write a failing test before each fix.

---

## Phase 1: Matcher

- Rename `SpotifyTrack` to a neutral `Track` with `source`, `isrc` and `version`.
- `parse_title()` returns (base title, version, featured artists). It handles brackets and
  the " - Dimension Remix" style.
- Normalize: strip accents and Arabic vowel marks, unify alef forms (أ إ آ -> ا), ى -> ي,
  ة -> ه, and drop tatweel.
- Consonant skeleton for Arabic, Latin and Arabizi (7 = ح, 3 = ع, 5 = خ, 2 = ء).
- Match in stages: saved manual decision, ISRC, exact title + artist + version, fuzzy,
  then skeleton. Keep the top 3 candidates, each with a reason
  ("same title, different remix").
- Dedup groups by title + artist + version.
- Store manual decisions in SQLite.

Test cases that must exist:

| Playlist track | Local file | Expected |
|---|---|---|
| Strobe (Dimension Remix) | Strobe (Original Mix) | not matched |
| Strobe | Strobe (Original Mix) | matched |
| Strobe (Club Edit) | both Strobe and Strobe (Club Edit) | picks Club Edit |
| Beyoncé | Beyonce | score 100 |
| أنا / فيروز | انا / فيروز | matched |
| Habibi Ya Eini | حبيبي يا عيني | uncertain, offered as a candidate |
| Nour | نار | never matched |
| Original in FLAC + remix in MP3 | - | neither is a duplicate |

A quick prototype of the skeleton scored 82-100 on ten real title and artist pairs, with no
mix-ups among those ten. But all four unrelated short words tried also scored 100. That is
why it may only suggest.

**Done when:** every case above passes, plus 20 real tracks from your own library.

> Read CLAUDE.md and Phase 1 of PLAN.md. Write the table as failing tests first and show them
> to me. After I confirm, implement until they pass. Do not touch web/ beyond imports.

---

## Phase 2: Structure

- Move code to the layout in CLAUDE.md, one package per commit, behaviour unchanged.
- One acquisition service used by both CLI and web. Today each has its own.
- Split `web/app.py` into route files. Use Pydantic models instead of `body: dict`.
- Save jobs and progress events in SQLite, so a page refresh or restart can pick them up.
- Move settings from the current folder's `.env` to `~/.digger/config.toml`, importing the
  old file once.
- Apply the security rules in CLAUDE.md. `GET /api/settings` currently returns every
  password and token in plain text.

**Done when:** no web file is over 200 lines, `web/` and `cli/` contain no logic, and a job
survives a restart as finished or interrupted.

> Read CLAUDE.md and Phase 2 of PLAN.md. Use plan mode: propose the commit sequence and wait
> for my approval. Then do one commit at a time, running tests after each.

---

## Phase 3: BPM and key

- Read existing BPM and key tags first. Rekordbox and Mixed In Key may already have written them.
- Analyse only what is missing, in the background, in an optional `analysis` extra.
- Save value, source (tag / analysed / manual) and confidence. Store results in Digger's
  database and never write them to your files.
- Show keys in Camelot notation (8A, 9B).
- Add a free `mode` field and tags for maqam.

**Maqam caveat:** key detectors only know major and minor. Maqamat with quarter tones, such as
Rast, Bayati and Sikah, will get a confident but wrong key. So a manual maqam overrides the
detected key, and low-confidence keys are shown as unknown.

**Library choice:** compare `essentia` and `librosa` on 20 of your own tracks. Essentia has
key detection built in, but it is AGPL while Digger is MIT, so check the licence implications
before publishing with it. librosa has a permissive licence but needs its own key step.

**Done when:** on 20 tracks whose BPM you know, at least 18 are right, counting half and
double tempo as errors to flag.

> Read CLAUDE.md and Phase 3 of PLAN.md. Start with a throwaway script comparing essentia and
> librosa on the folder I give you. Show me the table before building anything.

---

## Phase 4: Crates and mixing

- Crates: ordered lists with notes, stored in SQLite.
- "What mixes with this?" ranks owned tracks by BPM distance (including half and double time),
  Camelot neighbours, maqam and shared tags. Show the reason for each suggestion.
- Unknown key never excludes a track.
- Export a crate as Rekordbox XML and m3u8. Import playlists from Rekordbox XML.

**Done when:** you build a one-hour set from a playlist and open it in Rekordbox with the
order, BPM and file paths intact, including Arabic file names.

> Read CLAUDE.md and Phase 4 of PLAN.md. Build scoring as pure functions with tests first,
> then crates, then export. Ask me for a real Rekordbox XML export to use as a fixture.

---

## Phase 5: Buy list

- For each missing track, build search links for Bandcamp and Beatport.
- Status per track: wanted, bought, skipped. A "bought" track is ticked off once a scan
  finds the file.
- Export the list as csv.
- Soulseek and SoundCloud become opt-in plugins, off by default. Fix auto-pick so it must
  match title and version before it compares formats.

**Done when:** match, buy, drop the file in the folder, scan, and the track moves to owned
by itself.

> Read CLAUDE.md and Phase 5 of PLAN.md. Do Phase 5 only.

---

## Phase 6: New UI

Design it yourself in Figma first; this is where your eye beats a generated layout.

- Three views: Match (owned / check / missing), Crate, Buy list.
- A fast review screen for uncertain matches: hear the local file, press a key for yes or no.
- Keyboard first, dark, readable in a booth. Arabic titles render right to left.

**Done when:** you can review 50 uncertain matches in under 5 minutes.

> Read CLAUDE.md and Phase 6 of PLAN.md. Here is my Figma link. Propose the component list
> and whether plain JS is still enough before writing code.
