import json
import os
import random
import re
import tempfile
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

DEFAULT_DRIVE_FOLDER_ID = "1kW_h4LeGRlihB73Ce_OFsbCGMv5_PhQV"
STATE_FILE = Path("uploaded.json")
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/drive.readonly",
]
RETRIABLE_STATUS_CODES = [500, 502, 503, 504]


def get_credentials() -> Credentials:
    client_id = os.environ["YT_CLIENT_ID"].strip()
    client_secret = os.environ["YT_CLIENT_SECRET"].strip()
    refresh_token = os.environ["YT_REFRESH_TOKEN"].strip()

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )
    creds.refresh(Request())
    return creds


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"uploaded": []}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def list_folder_children(drive_service, folder_id: str) -> list[dict]:
    items = []
    page_token = None
    query = f"'{folder_id}' in parents and trashed = false"

    while True:
        response = (
            drive_service.files()
            .list(
                q=query,
                corpora="allDrives",
                fields="nextPageToken, files(id, name, mimeType, size, shortcutDetails)",
                orderBy="name_natural",
                pageSize=1000,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        items.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return items


def list_all_videos_recursive(drive_service, root_folder_id: str) -> list[dict]:
    videos = []
    visited_folders = set()
    queue = deque([(root_folder_id, "")])

    while queue:
        current_id, prefix = queue.popleft()
        if current_id in visited_folders:
            continue
        visited_folders.add(current_id)

        children = list_folder_children(drive_service, current_id)
        for item in children:
            mime = item.get("mimeType", "")
            name = item.get("name", "Untitled")

            if mime == SHORTCUT_MIME:
                details = item.get("shortcutDetails") or {}
                target_id = details.get("targetId")
                target_mime = details.get("targetMimeType", "")
                if not target_id:
                    continue
                if target_mime == FOLDER_MIME:
                    queue.append((target_id, f"{prefix}{name}/"))
                elif target_mime.startswith("video/"):
                    videos.append(
                        {
                            "id": target_id,
                            "name": name,
                            "path": f"{prefix}{name}",
                            "folder": prefix.strip("/"),
                            "mimeType": target_mime,
                        }
                    )
            elif mime == FOLDER_MIME:
                queue.append((item["id"], f"{prefix}{name}/"))
            elif mime.startswith("video/"):
                videos.append(
                    {
                        "id": item["id"],
                        "name": name,
                        "path": f"{prefix}{name}",
                        "folder": prefix.strip("/"),
                        "mimeType": mime,
                    }
                )

    print(f"Scanned {len(visited_folders)} folder(s), found {len(videos)} video(s).")
    return videos


def build_title_and_description(video: dict, upload_number: int) -> tuple[str, str, list[str]]:
    stem = Path(video["name"]).stem
    folder_name = video.get("folder", "").split("/")[-1].strip()

    # Clean up raw auto-generated names like gemini_generated_video_0b92f25b or VID_2026...
    is_auto_name = bool(
        re.match(r"^(gemini_generated_video|vid|img|pxl|screen_recording|video)[_-]?[a-f0-9_-]*$", stem, re.I)
    )

    if is_auto_name:
        if folder_name:
            base_title = f"{folder_name} #{upload_number}"
        else:
            base_title = f"Watch Till The End! #{upload_number}"
    else:
        cleaned = re.sub(r"[_-]+", " ", stem).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        base_title = cleaned.title()

    title = f"{base_title} #Shorts"[:100]

    topic_line = f"Category: {folder_name}\n\n" if folder_name else ""
    description = (
        f"{base_title}\n\n"
        f"{topic_line}"
        "Enjoyed this video? Hit Like, Share with friends, and Subscribe for a brand new video every day at 6 PM!\n\n"
        "#Shorts #Trending #Viral #DailyVideo"
    )
    tags = ["Shorts", "Trending", "Viral", "DailyVideo"]
    if folder_name:
        tags.append(folder_name)

    return title, description, tags


def download_drive_file(drive_service, file_id: str, dest_path: Path) -> None:
    request = drive_service.files().get_media(fileId=file_id, supportsAllDrives=True)
    with open(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=10 * 1024 * 1024)
        done = False
        while not done:
            status, done = downloader.next_chunk()
            if status:
                print(f"Downloading: {int(status.progress() * 100)}%")



def generate_ai_metadata(file_path, fallback_title, fallback_desc, fallback_tags):
    import base64, json, urllib.request
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return fallback_title, fallback_desc, fallback_tags
    try:
        data = Path(file_path).read_bytes()
        if len(data) > 18 * 1024 * 1024:
            return fallback_title, fallback_desc, fallback_tags
        b64 = base64.b64encode(data).decode("utf-8")
        prompt = (
            "Watch this short video carefully. Write a catchy, funny, viral Hinglish/Hindi "
            "YouTube Shorts title (max 85 chars, include #Shorts), an engaging 2-line Hinglish "
            "description with hashtags, and 6-8 relevant tags. Return ONLY valid JSON with keys: "
            "title, description, tags (array of strings)."
        )
        payload = json.dumps({
            "contents": [{"parts": [
                {"inline_data": {"mime_type": "video/mp4", "data": b64}},
                {"text": prompt}
            ]}]
        }).encode("utf-8")
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=90) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        txt = res["candidates"][0]["content"]["parts"][0]["text"].strip()
        if txt.startswith("```"):
            txt = txt.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        meta = json.loads(txt)
        return (
            meta.get("title") or fallback_title,
            meta.get("description") or fallback_desc,
            meta.get("tags") or fallback_tags,
        )
    except Exception as e:
        print(f"AI metadata fallback: {e}")
        return fallback_title, fallback_desc, fallback_tags

def upload_to_youtube(
    youtube_service,
    file_path: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "unlisted",
) -> str:
    category_id = os.environ.get("YT_CATEGORY_ID", "22")

    title, description, tags = generate_ai_metadata(file_path, title, description, tags)
    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags,
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(file_path), chunksize=10 * 1024 * 1024, resumable=True)
    request = youtube_service.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
        notifySubscribers=False,
    )

    response = None
    retry = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"Uploading to YouTube: {int(status.progress() * 100)}%")
        except HttpError as err:
            if err.resp.status in RETRIABLE_STATUS_CODES and retry < 5:
                retry += 1
                sleep_seconds = random.uniform(1, 2**retry)
                print(f"Retriable error {err.resp.status}, retrying in {sleep_seconds:.1f}s...")
                time.sleep(sleep_seconds)
            else:
                raise

    return response["id"]


def main():
    folder_id = os.environ.get("DRIVE_FOLDER_ID", DEFAULT_DRIVE_FOLDER_ID).strip() or DEFAULT_DRIVE_FOLDER_ID
    privacy_status = os.environ.get("YT_PRIVACY_STATUS", "unlisted").strip() or "unlisted"

    creds = get_credentials()
    drive_service = build("drive", "v3", credentials=creds)
    youtube_service = build("youtube", "v3", credentials=creds)

    state = load_state()
    uploaded_list = state.get("uploaded", [])
    uploaded_ids = {item["drive_id"] for item in uploaded_list}

    videos = list_all_videos_recursive(drive_service, folder_id)
    next_video = next((v for v in videos if v["id"] not in uploaded_ids), None)
    if not next_video:
        print("All videos in the folder have already been uploaded. Nothing to do today.")
        return

    upload_number = len(uploaded_list) + 1
    title, description, tags = build_title_and_description(next_video, upload_number)
    print(f"Next video: {next_video['path']} -> Title: {title}")

    with tempfile.TemporaryDirectory() as tmpdir:
        local_path = Path(tmpdir) / Path(next_video["name"]).name
        download_drive_file(drive_service, next_video["id"], local_path)
        video_id = upload_to_youtube(
            youtube_service,
            local_path,
            title,
            description,
            tags,
            privacy_status,
        )

    yt_url = f"https://youtu.be/{video_id}"
    print(f"Successfully uploaded! YouTube URL: {yt_url}")

    state.setdefault("uploaded", []).append(
        {
            "drive_id": next_video["id"],
            "name": next_video["name"],
            "path": next_video["path"],
            "youtube_title": title,
            "youtube_id": video_id,
            "youtube_url": yt_url,
            "privacy_status": privacy_status,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    save_state(state)


if __name__ == "__main__":
    main()
