"""

app/core/config.py

"""


from pydantic_settings import BaseSettings
from typing import List, Optional
import os

class Settings(BaseSettings):

    #Doppler
    DOPPLER_CONFIG: str
    DOPPLER_ENVIRONMENT: str
    DOPPLER_PROJECT: str


    # Atlas Search for video/comment search (create the indexes first:
    # python -m scripts.create_search_indexes --apply). Off: word match.
    ATLAS_SEARCH: bool = False
    # Wano points monthly cash pool (points.py): max(floor, percent of revenue).
    POINTS_POOL_FLOOR_USD: float = 200
    POINTS_POOL_PERCENT: float = 20
    POINTS_CASH_MIN_USD: float = 5
    # A pool above this needs confirm: true (typo guard); no creator gets more
    # than POINTS_MAX_SHARE of a month's pool.
    POINTS_POOL_MAX_USD: float = 5000
    POINTS_MAX_SHARE: float = 0.25
    # Wano Creators (who can share the cash pool) and real-viewer rules.
    CREATOR_MIN_AGE: int = 18
    CREATOR_ACCOUNT_DAYS: int = 30
    CREATOR_MIN_FOLLOWERS: int = 100
    CREATOR_MIN_VIEWS_28D: int = 1000
    CREATOR_MIN_VIEWERS_28D: int = 50
    CREATOR_STRIKE_DAYS: int = 90
    POINTS_USD_PER_CREATOR: float = 10
    POINTS_VIEWER_NEEDS_PHONE: bool = True
    POINTS_DEVICE_ACCOUNTS: int = 3
    POINTS_IP_ACCOUNTS: int = 50

    # Database
    MONGODB_URI: str
    # App
    APP_NAME: str = "WanoApp"
    DEBUG: bool = False
    SECRET_KEY: str
    
    # Database
    MONGODB_URL: str
    DATABASE_NAME: str
    
    # CORS
    CORS_ORIGINS: List[str] = [
            "http://localhost:3000",
            "http://localhost:3001", 
            "https://devbe.wanoafrica.com",
            "https://wano-web.vercel.app"
            # Add any other origins you need
        ]    
    # Auth
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 259200
    ALGORITHM: str = "HS256"
    
    # File Upload
    MAX_UPLOAD_SIZE: int = 104857600  # 100MB


    BACKEND_URL: str = "https://devbe.wanoafrica.com"

    # Share links (/v/{id}), link previews and app deep links.
    # SHARE_BASE_URL is the public origin the share pages are served from.
    SHARE_BASE_URL: str = "https://devbe.wanoafrica.com"

    # For You feed A/B test: percent of viewers who get the mixed feed
    # (personal + fresh + trending + following); the rest get Recombee only.
    # 100 from 28 Dec 2026: over 7 days the mix beat Recombee-only on every
    # measure (watched 15.0% vs 11.4%, finished 26.6% vs 20.7%, skipped 59.6% vs 66.9%).
    FOR_YOU_MIX_ROLLOUT: int = 100
    # Test inside the mix (Dec 2026): percent of mix viewers who get "mix_plus",
    # with more trending posts and Wano Picks and fewer personal picks.
    FOR_YOU_PLUS_ROLLOUT: int = 50

    # How many proxies/load balancers sit in front of the API and append to
    # X-Forwarded-For. The client's real IP is that many entries from the right.
    TRUSTED_PROXY_HOPS: int = 1
    APP_SCHEME: str = "wano"                  # custom scheme, e.g. wano://v/{id}
    IOS_APP_IDS: str = "8BY222TD3Q.com.wano.app"                     # comma-separated "TEAMID.bundle.id"
    IOS_APP_STORE_ID: str = "6753104927"                # numeric App Store id (Smart App Banner)
    IOS_APP_STORE_URL: str = "https://apps.apple.com/app/id6753104927"
    ANDROID_PACKAGE: str = "com.wano.app"                 # e.g. com.wanoafrica.app
    ANDROID_SHA256_FINGERPRINTS: str = "03:25:27:8D:05:1F:4D:DA:46:75:1C:76:9F:15:15:B9:25:AA:33:3B:E7:91:A3:4A:7A:D5:B8:F4:1A:4D:62:39"     # comma-separated signing cert fingerprints
    ANDROID_PLAY_STORE_URL: str = "https://play.google.com/store/apps/details?id=com.wano.app"
    FRONTEND_URL: str = "http://localhost:3000"
    
    # Redis (optional)
    REDIS_URL: str = "redis://localhost:6379/0"
    
    # Metrics buffer settings
    METRICS_FLUSH_INTERVAL: int = 30  # seconds
    METRICS_BATCH_SIZE: int = 100
    METRICS_VIEW_THRESHOLD: int = 50
    METRICS_LIKE_THRESHOLD: int = 20
    METRICS_COMMENT_THRESHOLD: int = 10

    # Email settings
    SENDGRID_API_KEY: str
    SENDGRID_FROM_EMAIL: str
    FRONTEND_URL: str = "http://localhost:3000"  # For verification link
    EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS: int = 24

    # Twilio settings
    TWILIO_ACCOUNT_SID: Optional[str] = None
    TWILIO_AUTH_TOKEN: Optional[str] = None
    TWILIO_WHATSAPP_FROM: Optional[str] = None
    TWILIO_WHATSAPP_CONTENT_SID: Optional[str] = None


    # DigitalOcean Spaces
    DO_SPACES_ACCESS_KEY_ID: str
    DO_SPACES_BUCKET_NAME: str
    DO_SPACES_ENDPOINT: str
    DO_SPACES_CDN_URL: str
    DO_SPACES_SECRET_KEY: str
    
    #Cloudflare
    CLOUDFLARE_ACCOUNT_ID: str
    CLOUDFLARE_STREAM_API_TOKEN: str
    CLOUDFLARE_STREAM_API_BASE: str
    CLOUDFLARE_STREAM_WEBHOOK_SECRET: str

    # Recombee
    RECOMBEE_DB_ID: str
    RECOMBEE_PRIVATE_TOKEN: str
    # Where that database lives: us-west, eu-west, ca-east or ap-se. EU West is
    # the closest to Africa (Recombee has no African region).
    RECOMBEE_REGION: str = "us-west"
    # A second database being filled while the first keeps serving (moving
    # region): every write is copied to it, and POST /api/v1/recombee/move
    # fills it from Wano's own records. Empty = no move going on.
    RECOMBEE_NEW_DB_ID: str = ""
    RECOMBEE_NEW_PRIVATE_TOKEN: str = ""
    RECOMBEE_NEW_REGION: str = "eu-west"
    
    #service URL
    VIDEO_SERVICE_URL: str
    
    #AWS SQS
    AWS_REGION: str
    AWS_ACCESS_KEY_ID: str
    AWS_SECRET_ACCESS_KEY: str
    SQS_VIDEO_QUEUE_URL: str

    # AWS Lambda that stitches multi-clip posts
    EDIT_VIDEO_LAMBDA_NAME: str = "editVideo"
    EDIT_VIDEO_LAMBDA_REGION: str = "us-east-1"
    
    class Config:
        env_file = ".env"
        case_sensitive = True
        extra="ignore"

settings = Settings()
