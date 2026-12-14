"""Log the podcast episodes Thomas listens to on Spotify.

Spotify's "recently played" endpoint skips podcasts, so this script asks Spotify what is
playing right now and keeps a running list. A GitHub workflow runs it every 10 minutes;
episodes started and finished between two checks can be missed.

Once an hour it also looks through the latest episodes of the shows Thomas follows (and his saved
episodes) and lists the ones Spotify marks as fully played ("finished"). Spotify gives no date for
that, so each finished episode carries the time it was first noticed; episodes already finished
when the list was first built have no such time. This needs the scopes user-library-read and
user-read-playback-position (run local_runner/spotify_get_token.py again if the token is older).

Needs three repository secrets (see README, "Podcasts column"):
  SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, SPOTIFY_REFRESH_TOKEN

Usage: python scripts/update_podcasts.py <path to podcasts.json>
Only the standard library is used, so the workflow needs no pip install.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

KEEP = 40                 # episodes kept in the file
KEEP_FINISHED = 60        # finished episodes kept
FINISHED_EVERY_MIN = 55   # how often the followed shows are checked for finished episodes
EPISODES_PER_SHOW = 20    # newest episodes looked at per show
PROGRESS_STEP = 0.05      # save progress changes only in 5 % steps, so the repo isn't flooded with commits


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def access_token():
    cid, secret, refresh = (os.environ.get(k, "").strip() for k in
                            ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REFRESH_TOKEN"))
    if not (cid and secret and refresh):
        print("::warning::Spotify secrets are missing, so no podcasts were logged. See README, 'Podcasts column'.")
        sys.exit(0)
    body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": refresh}).encode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=body, headers={
        "Authorization": "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode(),
        "Content-Type": "application/x-www-form-urlencoded",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        print(f"::error::Spotify refused the refresh token ({e.code}): {e.read().decode(errors='replace')[:300]}")
        print("Run local_runner/spotify_get_token.py again and replace the SPOTIFY_REFRESH_TOKEN secret.")
        sys.exit(1)
    if data.get("refresh_token") and data["refresh_token"] != refresh:
        print("::warning::Spotify issued a new refresh token. The old one keeps working for now, "
              "but if runs start failing, create a fresh one with local_runner/spotify_get_token.py.")
    return data["access_token"]


def api_get(token, url):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def paged(token, url, limit=200):
    out = []
    while url and len(out) < limit:
        page = api_get(token, url)
        out += page.get("items") or []
        url = page.get("next")
    return out


def finished_episodes(token):
    """Episodes Spotify marks as fully played, from the followed shows and saved episodes.

    Returns (list of episode dicts, scope_ok)."""
    eps = {}
    scope_ok = True
    try:
        shows = paged(token, "https://api.spotify.com/v1/me/shows?limit=50")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return [], False
        raise
    for it in shows:
        show = it.get("show") or {}
        if not show.get("id"):
            continue
        try:
            page = api_get(token, f"https://api.spotify.com/v1/shows/{show['id']}/episodes?limit={EPISODES_PER_SHOW}")
        except urllib.error.HTTPError as e:
            print(f"  {show.get('name')}: {e.code}")
            continue
        for ep in page.get("items") or []:
            if ep:
                ep.setdefault("show", show)
                eps[ep["id"]] = ep
    try:
        for it in paged(token, "https://api.spotify.com/v1/me/episodes?limit=50", limit=100):
            ep = it.get("episode")
            if ep:
                eps[ep["id"]] = ep
    except urllib.error.HTTPError as e:
        print(f"  saved episodes: {e.code}")
    if eps and not any("resume_point" in e for e in eps.values()):
        scope_ok = False       # Spotify leaves out the playback position without user-read-playback-position
    done = [e for e in eps.values() if (e.get("resume_point") or {}).get("fully_played")]
    print(f"Checked {len(shows)} followed shows and saved episodes: {len(eps)} episodes, {len(done)} finished.")
    return done, scope_ok


def currently_playing(token):
    url = "https://api.spotify.com/v1/me/player/currently-playing?additional_types=episode"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            if r.status == 204:
                return None
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        if e.code == 429:
            print("Spotify rate limit hit; skipping this check.")
            sys.exit(0)
        print(f"::error::Spotify player request failed ({e.code}): {e.read().decode(errors='replace')[:300]}")
        sys.exit(1)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"episodes": []}


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: update_podcasts.py <podcasts.json>")
    path = sys.argv[1]
    state = load(path)
    episodes = state.get("episodes", [])

    token = access_token()
    changed = update_finished(token, state)
    playing = currently_playing(token)
    item = (playing or {}).get("item")
    if not playing or playing.get("currently_playing_type") != "episode" or not item:
        what = "nothing" if not playing else playing.get("currently_playing_type", "something else")
        print(f"Spotify is playing {what}; no podcast to log.")
        if changed:
            save(path, state, episodes)
        return

    show = item.get("show") or {}
    images = item.get("images") or show.get("images") or []
    duration = item.get("duration_ms") or 0
    progress = playing.get("progress_ms") or 0
    ts = now_iso()
    entry = next((e for e in episodes if e.get("id") == item["id"]), None)

    if entry is None:
        entry = {
            "id": item["id"],
            "name": item.get("name", ""),
            "show": show.get("name", ""),
            "show_url": (show.get("external_urls") or {}).get("spotify", ""),
            "url": (item.get("external_urls") or {}).get("spotify", ""),
            "image": (images[-2] if len(images) > 1 else images[0])["url"] if images else "",
            "release_date": item.get("release_date", ""),
            "duration_ms": duration,
            "progress_ms": progress,
            "first_seen": ts,
            "last_seen": ts,
        }
        episodes.insert(0, entry)
        changed = True
        print(f"New episode: {entry['show']} – {entry['name']}")
    else:
        old_step = int((entry.get("progress_ms", 0) / duration) / PROGRESS_STEP) if duration else 0
        new_step = int((progress / duration) / PROGRESS_STEP) if duration else 0
        moved_to_top = episodes[0] is not entry
        if new_step != old_step or moved_to_top:
            entry["progress_ms"] = progress
            entry["last_seen"] = ts
            episodes.remove(entry)
            episodes.insert(0, entry)
            changed = True
        print(f"Still on: {entry['show']} – {entry['name']} ({progress / max(duration, 1):.0%})")

    if changed:
        entry["playing"] = bool(playing.get("is_playing"))
        for e in episodes[1:]:
            e.pop("playing", None)
        save(path, state, episodes)
    else:
        print("No change worth saving.")


def save(path, state, episodes):
    state["updated"] = now_iso()
    state["episodes"] = episodes[:KEEP]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"Saved {path}")


def update_finished(token, state):
    """Refresh state["finished"] about once an hour. Returns True if it changed."""
    last = state.get("finished_checked")
    if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() < FINISHED_EVERY_MIN * 60:
        return False
    try:
        done, scope_ok = finished_episodes(token)
    except Exception as e:  # noqa: BLE001 - the "now playing" log must go on
        print(f"::warning::Could not check finished episodes: {e}")
        return False
    first_build = "finished" not in state
    state["finished_checked"] = now_iso()
    if not scope_ok:
        print("::warning::The Spotify token lacks the scopes user-library-read / user-read-playback-position. "
              "Run local_runner/spotify_get_token.py again and replace the SPOTIFY_REFRESH_TOKEN secret.")
        was = state.get("finished_scope_missing")
        state["finished_scope_missing"] = True
        return not was
    state.pop("finished_scope_missing", None)
    old = {e["id"]: e for e in state.get("finished", [])}
    ts = now_iso()
    new = []
    for ep in done:
        if ep["id"] in old:
            continue
        show = ep.get("show") or {}
        images = ep.get("images") or show.get("images") or []
        new.append({
            "id": ep["id"], "name": ep.get("name", ""), "show": show.get("name", ""),
            "show_url": (show.get("external_urls") or {}).get("spotify", ""),
            "url": (ep.get("external_urls") or {}).get("spotify", ""),
            "image": (images[-2] if len(images) > 1 else images[0])["url"] if images else "",
            "release_date": ep.get("release_date", ""), "duration_ms": ep.get("duration_ms") or 0,
            "noticed": None if first_build else ts,     # unknown for episodes finished before the first check
        })
    if not new and not first_build:
        return False
    items = new + list(old.values())
    items.sort(key=lambda e: (e.get("noticed") or "", e.get("release_date") or ""), reverse=True)
    state["finished"] = items[:KEEP_FINISHED]
    print(f"{len(new)} newly finished episode(s).")
    return True


if __name__ == "__main__":
    main()
