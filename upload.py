import io
import json
import os
import random
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

DEFAULT_DRIVE_FOLDER_ID = "1RlPLcTKe4NUapchOEZd1J3nGBWpEyIs3"
STATE_FILE = Path("uploaded.json")
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/drive.readonly",
]
RETRIABLE_STATUS_CODES = [500, 502, 503, 504]


def get_credentials() -> Credentials:
    client_id = os.environ["YT_CLIENT_ID"]
    client_secret = os.environ["YT_CLIENT_SECRET"]
    refresh_token = os.environ["YT_REFRESH_TOKEN"]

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


def list_drive_videos(drive_service, folder_id: str) -> list[dict]:
    files = []
    page_token = None
    query = f"'{folder_id}' in parents and mimeType contains 'video/' and trashed = false"

    while True:
        response = (
            drive_service.files()
            .list(
                q=query,
                spaces="drive",
                fields="nextPageToken, files(id, name, mimeType, size)",
                orderBy="name_natural",
                pageSize=1000,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        files.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return files


def download_drive_file(drive_service, file_id: str, dest_path: Path) -> None:
    request = drive_service.files().get_media(fileId=file_id, supportsAllDrives=True)
    with open(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=10 * 1024 * 1024)
        done = False
        while not done:
            status, done = downloader.next_chunk()
            if status:
                print(f"Downloading: {int(status.progress() * 100)}%")


def upload_to_youtube(youtube_service, file_path: Path, title: str, privacy_status: str = "unlisted") -> str:
    clean_title = Path(title).stem[:100] or "Uploaded Video"
    category_id = os.environ.get("YT_CATEGORY_ID", "22")

    body = {
        "snippet": {
            "title": clean_title,
            "description": f"Uploaded automatically from Google Drive ({title}).",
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
    uploaded_ids = {item["drive_id"] for item in state.get("uploaded", [])}

    videos = list_drive_videos(drive_service, folder_id)
    print(f"Found {len(videos)} video(s) in Drive folder {folder_id}.")

    next_video = next((v for v in videos if v["id"] not in uploaded_ids), None)
    if not next_video:
        print("All videos in the folder have already been uploaded. Nothing to do today.")
        return

    print(f"Next video to upload: {next_video['name']} (ID: {next_video['id']})")

    with tempfile.TemporaryDirectory() as tmpdir:
        local_path = Path(tmpdir) / next_video["name"]
        download_drive_file(drive_service, next_video["id"], local_path)
        video_id = upload_to_youtube(youtube_service, local_path, next_video["name"], privacy_status)

    yt_url = f"https://youtu.be/{video_id}"
    print(f"Successfully uploaded! YouTube URL: {yt_url}")

    state.setdefault("uploaded", []).append(
        {
            "drive_id": next_video["id"],
            "name": next_video["name"],
            "youtube_id": video_id,
            "youtube_url": yt_url,
            "privacy_status": privacy_status,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    save_state(state)


if __name__ == "__main__":
    main()
