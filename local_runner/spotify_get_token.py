"""One-time helper: get the Spotify refresh token for the podcasts column.

Run on your own PC (needs only Python):  python spotify_get_token.py
It asks for your app's Client ID and Client Secret, opens Spotify in the browser so you can
approve read access to "what you're playing", your followed shows and your listening
progress, then prints the refresh token to paste into
the GitHub secret SPOTIFY_REFRESH_TOKEN.

In your Spotify app's settings the Redirect URI must be exactly:
    http://127.0.0.1:8888/callback
"""
import base64
import http.server
import json
import secrets
import urllib.parse
import urllib.request
import webbrowser

REDIRECT = "http://127.0.0.1:8888/callback"
# currently playing, plus the shows you follow and how far you got in each episode (for "Finished")
SCOPES = "user-read-currently-playing user-read-playback-state user-library-read user-read-playback-position"


def main():
    cid = input("Spotify Client ID: ").strip()
    secret = input("Spotify Client Secret: ").strip()
    state = secrets.token_urlsafe(16)
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": REDIRECT,
        "scope": SCOPES, "state": state,
    })
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if not self.path.startswith("/callback"):
                self.send_response(404); self.end_headers(); return
            result.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<p>Done. You can close this tab and go back to the window running the script.</p>".encode())

        def log_message(self, *a):
            pass

    print("\nOpening Spotify in your browser. If it doesn't open, paste this address:\n" + url + "\n")
    webbrowser.open(url)
    with http.server.HTTPServer(("127.0.0.1", 8888), Handler) as srv:
        while "code" not in result and "error" not in result:
            srv.handle_request()

    if "error" in result:
        raise SystemExit(f"Spotify said: {result['error']}")
    if result.get("state") != state:
        raise SystemExit("The reply didn't match this request; run the script again.")

    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": result["code"],
                                   "redirect_uri": REDIRECT}).encode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=body, headers={
        "Authorization": "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode(),
        "Content-Type": "application/x-www-form-urlencoded",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        tokens = json.load(r)

    print("Your refresh token (paste it into the GitHub secret SPOTIFY_REFRESH_TOKEN):\n")
    print(tokens["refresh_token"])
    print("\nKeep it private: it lets anyone read what you're playing on Spotify.")
    input("\nPress Enter to close.")


if __name__ == "__main__":
    main()
