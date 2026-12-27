"""Spotify login state, for the web app's OAuth flow."""

from digger.sources.spotify import build_oauth, is_authenticated

__all__ = ["build_oauth", "is_authenticated"]
