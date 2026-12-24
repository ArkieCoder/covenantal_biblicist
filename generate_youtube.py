#!/usr/bin/env python3
"""Generate YouTube activity and content pages from youtube_export.json.

Reads youtube_export.json (exported from the flatio repo via yt_export.py) and
produces two static HTML pages:

  youtube-activity.html   sortable/searchable table of recent uploads
  youtube-content.html    expandable top-level playlists with videos in order

Only public videos are surfaced; private/unlisted videos are omitted.
Chapter-level playlists (e.g. "I Timothy 1") are excluded from the content
page; only top-level playlists (e.g. "I Timothy") are shown.
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from jinja2 import Environment, FileSystemLoader

SCRIPT_DIR = Path(__file__).parent
JSON_PATH = SCRIPT_DIR / "youtube_export.json"

CHAPTER_RE = re.compile(r"^(.+) (\d+)$")


def is_chapter_playlist(title, playlist_titles):
    """True if <title> looks like '<parent> <n>' where <parent> is also a playlist."""
    m = CHAPTER_RE.match(title.strip())
    if not m:
        return False
    return m.group(1).strip() in playlist_titles


def fmt_date_only(iso):
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%B %d, %Y")
    except Exception:
        return iso[:10]


def fmt_datetime_utc(iso):
    try:
        dt = datetime.fromisoformat(iso)
        return dt.strftime("%B %d, %Y · %H:%M UTC")
    except Exception:
        return iso


def fmt_dur(seconds):
    s = int(seconds or 0)
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def esc(s):
    return html_escape(s or "")


def html_escape(s):
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def load_data():
    with open(JSON_PATH, encoding="utf-8") as f:
        return json.load(f)


def build_video_details(uploads):
    """Key video details by videoId from the uploads list."""
    details = {}
    for u in uploads:
        v = u["video"]
        details[v["videoId"]] = {
            "videoId": v["videoId"],
            "url": v["url"],
            "title": v["title"],
            "privacyStatus": v.get("privacyStatus", ""),
            "description": v.get("description", ""),
            "publishedAt": v.get("publishedAt", ""),
            "durationSeconds": int(v.get("durationSeconds") or 0),
            "viewCount": int(v.get("viewCount") or 0),
            "likeCount": int(v.get("likeCount") or 0),
            "internetArchiveLinks": v.get("internetArchiveLinks") or [],
        }
    return details


def build_playlist_data(playlists, video_details):
    """Return (top_level_playlists, unfiled_videos).

    top_level_playlists: list of dicts with playlist info + ordered public videos.
    unfiled_videos: list of public video dicts not in any top-level playlist.
    """
    playlist_titles = {p["title"] for p in playlists}

    top_level = [p for p in playlists if not is_chapter_playlist(p["title"], playlist_titles)]
    top_ids = {p["id"] for p in top_level}

    pl_ordered = {}
    for p in top_level:
        pid = p["id"]
        ordered = []
        for item in p.get("items", []):
            vid = item.get("videoId")
            if vid and vid in video_details:
                vd = video_details[vid]
                # Only surface public videos
                if vd.get("privacyStatus") != "public":
                    continue
                v = dict(vd)
                v["position"] = item.get("position", 0)
                ordered.append(v)
        ordered.sort(key=lambda x: x["position"])
        pl_ordered[pid] = ordered

    filed_ids = set()
    for pid in pl_ordered:
        for v in pl_ordered[pid]:
            filed_ids.add(v["videoId"])

    unfiled = []
    for v in video_details.values():
        if v["videoId"] not in filed_ids and v.get("privacyStatus") == "public":
            unfiled.append(v)
    unfiled.sort(key=lambda x: x["publishedAt"], reverse=True)

    return top_level, pl_ordered, unfiled


def build_activity_rows(activity_events, video_details, playlists):
    """Return list of activity row dicts (uploads only, newest first)."""
    pl_map = {p["id"]: p for p in playlists}
    rows = []
    for a in activity_events:
        if a.get("type") != "upload":
            continue
        vid = a.get("videoId")
        v = video_details.get(vid, {})
        iso = a.get("publishedAt", "")
        plinks = []
        if v:
            for pid in v.get("playlistIds", []):
                pl = pl_map.get(pid)
                if pl:
                    plinks.append(pl["title"])
        rows.append(
            {
                "date_iso": iso,
                "date_display": fmt_datetime_utc(iso),
                "title": v.get("title", a.get("title", "")),
                "url": v.get("url", f"https://youtu.be/{vid}"),
                "playlists": plinks,
                "pdf_url": (v.get("internetArchiveLinks") or [None])[0],
            }
        )
    rows.sort(key=lambda r: r["date_iso"], reverse=True)
    return rows


def generate():
    data = load_data()
    channel = data["channel"]
    uploads = data["uploads"]
    playlists = data["playlists"]

    video_details = build_video_details(uploads)
    top_level, pl_ordered, unfiled = build_playlist_data(playlists, video_details)
    activity_rows = build_activity_rows(data["activity"], video_details, playlists)

    build_id = os.environ.get("BUILD_ID", "")
    site_url = os.environ.get("SITE_URL", "https://covenantalbiblicist.unitedentropy.com")

    env = Environment(loader=FileSystemLoader(str(SCRIPT_DIR)))

    def datefmt(value):
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").strftime("%B %d, %Y")
        except Exception:
            return value
    env.filters["datefmt"] = datefmt

    def fmtdur(seconds):
        return fmt_dur(seconds)
    env.filters["fmtdur"] = fmtdur

    # ---- youtube-activity.html ----
    tmpl = env.get_template("youtube-activity-template.html.j2")
    html = tmpl.render(
        channel=channel,
        activity_rows=activity_rows,
        playlists=playlists,
        build_id=build_id,
        site_url=site_url,
    )
    out_path = SCRIPT_DIR / "youtube-activity.html"
    out_path.write_text(html)
    print(f"Generated {out_path.name} ({len(activity_rows)} uploads)")

    # ---- youtube-content.html ----
    tmpl = env.get_template("youtube-content-template.html.j2")
    html = tmpl.render(
        channel=channel,
        top_level=top_level,
        pl_ordered=pl_ordered,
        unfiled=unfiled,
        build_id=build_id,
        site_url=site_url,
    )
    out_path = SCRIPT_DIR / "youtube-content.html"
    out_path.write_text(html)
    print(f"Generated {out_path.name} ({len(top_level)} playlists, {len(unfiled)} unfiled)")


if __name__ == "__main__":
    generate()
