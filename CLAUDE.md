# Digger

A local-first crate tool for DJs. It answers three questions about a playlist:
1. What do I already own?
2. What am I missing, and where can I buy it?
3. What in my crate mixes with this track?

Single user, runs on the user's own machine. Python 3.11+, SQLite, FastAPI, Click.
`PLAN.md` holds the phases. Work on one phase at a time and stop when its "Done when" list passes.

## Commands

```bash
pip install -e '.[web,dev]'
pytest
ruff check digger tests
digger serve            # http://127.0.0.1:8765
```

## Target structure

```
digger/
  domain/       Track, LocalTrack, MatchResult, Version. Pure dataclasses, no I/O.
  text/         normalize, version parsing, Arabic/Latin skeleton. Pure functions.
  matching/     candidate search, scoring, decisions. Pure functions.
  sources/      PlaylistSource plugins: spotify, soundcloud, rekordbox_xml
  acquire/      Acquirer plugins: buy_links (default), soulseek and soundcloud (opt-in)
  analysis/     BPM and key: tag reader first, audio analyzer second
  export/       rekordbox XML, m3u8, csv
  storage/      SQLite: migrations and repositories. The only place with SQL.
  services/     use cases: scan, match, crate, mix, acquire. Called by CLI and web.
  jobs/         persistent job runner
  cli/          thin
  web/          thin: routes/ split by area, plus static/
```

Dependencies point one way: `cli` and `web` -> `services` -> everything else -> `domain`.

## Rules

- `cli/` and `web/` hold no business logic. If both need it, it belongs in `services/`.
- `domain/`, `text/` and `matching/` never import I/O, FastAPI, Click or Rich.
- Services never print. They report through a progress callback.
- Heavy libraries (audio analysis, yt-dlp) are optional extras, imported lazily.
- Schema changes go through a numbered migration. Never ask the user to delete their database.
- Never modify, move or delete the user's audio files or their tags without an explicit command.
- Tests never touch the network. Use fakes and recorded fixtures.
- Bug fix: write the failing test first.

## Matching rules (easy to break)

- Version is data, not noise. "Strobe (Dimension Remix)" and "Strobe (Original Mix)" are
  different tracks for matching AND for dedup. Parse the version out; never discard it.
- "(feat. X)" and "(Remastered 2011)" are noise. "Remix", "Edit", "Dub", "Live", "Extended",
  "Instrumental", "VIP" and "Bootleg" are versions.
- No version on one side and "Original Mix" on the other counts as the same version.
- The Arabic/Latin consonant skeleton only PROPOSES candidates. It drops vowels, so
  unrelated words collide (Nour / نار both become "nr"). A skeleton-only hit is always
  "uncertain" and never "matched".
- A manual decision by the user always beats the score.

## Security

- Bind to 127.0.0.1 only. Check the Host header and reject cross-origin writes.
- The settings endpoint never returns stored secrets, only whether each one is set.
- Never log tokens, passwords or cookies.

## Out of scope

- Extending the Soulseek or SoundCloud downloaders. Move them behind `Acquirer`, keep their
  behaviour, leave them off by default.
- Scraping stores. Buy links are plain search URLs that open in the browser.
- Accounts, cloud sync, multi-user support.
