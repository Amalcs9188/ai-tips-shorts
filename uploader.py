import os
import pickle
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
import config

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = os.path.join(HERE, "token.pickle")

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def _service():
    creds = None
    if os.path.exists(TOKEN):
        with open(TOKEN, "rb") as f:
            creds = pickle.load(f)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if os.environ.get("CI"):
                raise RuntimeError("YouTube login expired: run  python main.py login  on your PC, "
                                   "then update the YT_TOKEN_B64 secret on GitHub")
            flow = InstalledAppFlow.from_client_secrets_file(os.path.join(HERE, config.CLIENT_SECRETS), SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN, "wb") as f:
            pickle.dump(creds, f)
    return build("youtube", "v3", credentials=creds)


def upload(path, title, description, tags=None, category_id="24", privacy=None, publish_at=None):
    """publish_at: ISO-8601 UTC time ("2026-12-08T12:30:00Z") to schedule; the video stays private until then."""
    if "#shorts" not in title.lower():
        title = title[:90] + " #Shorts"
    status = {"privacyStatus": privacy or config.PRIVACY, "selfDeclaredMadeForKids": False}
    if publish_at:
        status.update(privacyStatus="private", publishAt=publish_at)
    body = {"snippet": {"title": title[:100], "description": description[:4900],
                        "tags": tags or [], "categoryId": category_id},
            "status": status}
    req = _service().videos().insert(part="snippet,status", body=body,
                                     media_body=MediaFileUpload(path, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]
