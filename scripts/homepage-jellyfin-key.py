#!/usr/bin/env python3
"""API key of the dashboard in Jellyfin (TASK-040): signs in as the media administrator, creates the key named
"homepage" when Jellyfin has none, and prints HOMEPAGE_JELLYFIN_API_KEY=<key> for `scripts/secrets.py set`.
Never prints anything else of the key. Jellyfin's keys are not scoped: this one can do what an administrator
can, so it lives only in the secret store and in the dashboard's Secret.
Environment: JELLYFIN_URL, MEDIA_ADMIN_USER, MEDIA_ADMIN_PASSWORD (store path /media)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule (scripts/http_json.py)

URL = os.environ.get("JELLYFIN_URL", "http://192.168.0.81:8096").rstrip("/")
CLIENT = 'MediaBrowser Client="homelab-iac", Device="workstation", DeviceId="homelab-iac-homepage-key", Version="1"'
APP = "homepage"


def call(method, path, body=None, token=None):
    try:
        answer = http_json.request(method, URL + path, body=body, auth=CLIENT + (f', Token="{token}"' if token else ""),
                                   timeout=20)
    except http_json.RedirectRefused as error:
        sys.exit(f"jellyfin: {method} {path.split('?')[0]}: {error.reason}")
    return answer.ok(URL + path).json(invalid="raise")


def key_of(token):
    return next((item["AccessToken"] for item in call("GET", "/Auth/Keys", token=token)["Items"] if item.get("AppName") == APP), None)


def main():
    session = call("POST", "/Users/AuthenticateByName", {"Username": os.environ["MEDIA_ADMIN_USER"], "Pw": os.environ["MEDIA_ADMIN_PASSWORD"]})["AccessToken"]
    try:
        key = key_of(session)
        if key is None:
            call("POST", f"/Auth/Keys?app={APP}", token=session)
            key = key_of(session)
            print("jellyfin: API key 'homepage' created", file=sys.stderr)
        else:
            print("jellyfin: API key 'homepage' exists already", file=sys.stderr)
    finally:
        call("POST", "/Sessions/Logout", token=session)
    if not key:
        sys.exit("jellyfin: the key was not found after its creation")
    print(f"HOMEPAGE_JELLYFIN_API_KEY={key}")


if __name__ == "__main__":
    main()
