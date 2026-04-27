import os
from dataclasses import dataclass


@dataclass
class Settings:
    flask_secret_key: str
    google_client_id: str
    google_client_secret: str
    oauth_redirect_uri: str
    admin_username: str
    admin_password: str
    allowed_email_domain: str
    azdo_org: str
    azdo_pat: str
    azdo_api_version: str
    max_work_items: int



def get_settings() -> Settings:
    return Settings(
        flask_secret_key=os.getenv("FLASK_SECRET_KEY", "dev-secret-key"),
        google_client_id=os.getenv("GOOGLE_CLIENT_ID", ""),
        google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET", ""),
        oauth_redirect_uri=os.getenv("OAUTH_REDIRECT_URI", "").strip(),
        admin_username=os.getenv("ADMIN_USERNAME", "admin").strip(),
        admin_password=os.getenv("ADMIN_PASSWORD", "adm!n"),
        allowed_email_domain=os.getenv("ALLOWED_EMAIL_DOMAIN", "").strip(),
        azdo_org=os.getenv("AZDO_ORG", "").strip(),
        azdo_pat=os.getenv("AZDO_PAT", "").strip(),
        azdo_api_version=os.getenv("AZDO_API_VERSION", "7.1").strip(),
        max_work_items=int(os.getenv("MAX_WORK_ITEMS", "200")),
    )
