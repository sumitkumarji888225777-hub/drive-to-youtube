# Daily Google Drive to YouTube Unlisted Uploader

Automatically picks **1 new video per day** from Google Drive folder `1kW_h4LeGRlihB73Ce_OFsbCGMv5_PhQV`, uploads it to YouTube as **Unlisted**, and logs the upload in `uploaded.json` so no video is uploaded twice.

## Setup Steps

### 1. Google Cloud Console Setup
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a new project.
2. Enable both APIs:
   - **YouTube Data API v3**
   - **Google Drive API**
3. Go to **APIs & Services -> OAuth consent screen**:
   - Choose **External**, fill in app name & email.
   - Add scopes: `.../auth/youtube.upload` and `.../auth/drive.readonly`.
   - Click **Publish App** ("In Production") so your refresh token does not expire after 7 days.
4. Go to **APIs & Services -> Credentials -> Create Credentials -> OAuth client ID**:
   - Application type: **Desktop app**.
   - Copy the **Client ID** and **Client Secret**.

### 2. Generate Your Refresh Token (Run Once)
On your computer, run:
```bash
pip install -r requirements.txt
python get_refresh_token.py
```
Log in with the Google account that owns the YouTube channel (and has access to the Drive folder), approve permissions, and copy the printed `YT_REFRESH_TOKEN`.

### 3. Create GitHub Repo & Add Secrets
1. Create a new repository on GitHub (public or private) and upload all files from this folder (including `.github/workflows/daily_upload.yml`).
2. Go to your repo **Settings -> Secrets and variables -> Actions -> New repository secret** and add:
   - `YT_CLIENT_ID`
   - `YT_CLIENT_SECRET`
   - `YT_REFRESH_TOKEN`

### 4. Test & Schedule
- Go to the **Actions** tab -> **Daily Drive to YouTube Upload** -> click **Run workflow** to test immediately.
- After that, it runs automatically every day at **9:00 AM IST** (`03:30 UTC`).
