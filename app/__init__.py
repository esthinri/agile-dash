from flask import Flask
from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv

from app.config import get_settings

oauth = OAuth()



def create_app() -> Flask:
    load_dotenv()
    settings = get_settings()

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=settings.flask_secret_key,
        GOOGLE_CLIENT_ID=settings.google_client_id,
        GOOGLE_CLIENT_SECRET=settings.google_client_secret,
        OAUTH_REDIRECT_URI=settings.oauth_redirect_uri,
        ADMIN_USERNAME=settings.admin_username,
        ADMIN_PASSWORD=settings.admin_password,
        ALLOWED_EMAIL_DOMAIN=settings.allowed_email_domain,
        AZDO_ORG=settings.azdo_org,
        AZDO_PAT=settings.azdo_pat,
        AZDO_API_VERSION=settings.azdo_api_version,
        MAX_WORK_ITEMS=settings.max_work_items,
    )

    oauth.init_app(app)
    oauth.register(
        name="google",
        client_id=app.config["GOOGLE_CLIENT_ID"],
        client_secret=app.config["GOOGLE_CLIENT_SECRET"],
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )

    from app.routes import bp as routes_bp

    app.register_blueprint(routes_bp)
    return app
