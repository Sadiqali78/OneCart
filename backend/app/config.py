"""Configuration helpers for the OneCart OMS service."""

from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path

from dotenv import load_dotenv

# Load root .env or backend/.env when present without overriding explicit env vars.
_REPO_ROOT = Path(__file__).resolve().parents[2]
for _env_path in (_REPO_ROOT / ".env", _REPO_ROOT / "backend" / ".env"):
    if _env_path.exists():
        load_dotenv(_env_path, override=False)


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Runtime settings read from environment variables."""

    database_url: str
    jwt_secret: str
    jwt_expire_minutes: int
    refresh_token_expire_days: int
    otp_secret: str
    otp_ttl_seconds: int
    otp_max_attempts: int
    auth_otp_ttl_seconds: int
    auth_otp_max_attempts: int
    auth_otp_resend_cooldown_seconds: int
    auth_cookie_secure: bool
    auth_cookie_samesite: str
    mfa_encryption_key: str
    sms_provider: str
    sms_provider_url: str
    sms_provider_token: str
    allow_simulated_sms: bool
    dispatch_poll_interval_seconds: float
    dispatch_offer_ttl_seconds: int
    dispatch_decline_cooldown_seconds: int
    razorpay_key_id: str
    razorpay_key_secret: str
    razorpay_webhook_secret: str
    allow_test_payment_fixtures: bool
    cors_origins: tuple[str, ...]
    delivery_zones_json: str
    delivery_bounds_json: str

    @property
    def razorpay_live_sandbox_enabled(self) -> bool:
        return bool(self.razorpay_key_id and self.razorpay_key_secret)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return runtime settings from environment variables."""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        host = os.getenv("POSTGRES_HOST", "localhost")
        port = os.getenv("POSTGRES_PORT", "5432")
        database = os.getenv("POSTGRES_DB", "onecart_oms")
        user = os.getenv("POSTGRES_USER", "onecart")
        password = os.getenv("POSTGRES_PASSWORD", "onecart")
        database_url = (
            f"postgresql+psycopg://{user}:{password}@{host}:{port}/{database}"
        )

    cors_raw = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
    )
    cors_origins = tuple(
        origin.strip() for origin in cors_raw.split(",") if origin.strip()
    )

    env_name = os.getenv("ENVIRONMENT", "development").lower()
    settings = Settings(
        database_url=database_url,
        jwt_secret=os.getenv(
            "JWT_SECRET", "dev-only-change-me-onecart-jwt-secret"
        ),
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "15")),
        refresh_token_expire_days=int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7")),
        otp_secret=os.getenv(
            "OTP_SECRET", "dev-only-change-me-onecart-otp-secret"
        ),
        otp_ttl_seconds=int(os.getenv("OTP_TTL_SECONDS", "600")),
        otp_max_attempts=int(os.getenv("OTP_MAX_ATTEMPTS", "5")),
        auth_otp_ttl_seconds=int(os.getenv("AUTH_OTP_TTL_SECONDS", "300")),
        auth_otp_max_attempts=int(os.getenv("AUTH_OTP_MAX_ATTEMPTS", "5")),
        auth_otp_resend_cooldown_seconds=int(
            os.getenv("AUTH_OTP_RESEND_COOLDOWN_SECONDS", "30")
        ),
        auth_cookie_secure=_as_bool(
            os.getenv("AUTH_COOKIE_SECURE"), default=(env_name == "production")
        ),
        auth_cookie_samesite=os.getenv("AUTH_COOKIE_SAMESITE", "lax").strip().lower(),
        mfa_encryption_key=os.getenv("MFA_ENCRYPTION_KEY", "").strip(),
        sms_provider=os.getenv("SMS_PROVIDER", "unconfigured").strip().lower(),
        sms_provider_url=os.getenv("SMS_PROVIDER_URL", "").strip(),
        sms_provider_token=os.getenv("SMS_PROVIDER_TOKEN", "").strip(),
        allow_simulated_sms=_as_bool(os.getenv("ALLOW_SIMULATED_SMS"), default=False),
        dispatch_poll_interval_seconds=float(
            os.getenv("DISPATCH_POLL_INTERVAL_SECONDS", "2")
        ),
        dispatch_offer_ttl_seconds=int(
            os.getenv("DISPATCH_OFFER_TTL_SECONDS", "45")
        ),
        dispatch_decline_cooldown_seconds=int(
            os.getenv("DISPATCH_DECLINE_COOLDOWN_SECONDS", "5")
        ),
        razorpay_key_id=os.getenv("RAZORPAY_KEY_ID", "").strip(),
        razorpay_key_secret=os.getenv("RAZORPAY_KEY_SECRET", "").strip(),
        razorpay_webhook_secret=os.getenv(
            "RAZORPAY_WEBHOOK_SECRET", "dev-razorpay-webhook-secret"
        ).strip(),
        allow_test_payment_fixtures=_as_bool(
            os.getenv("ALLOW_TEST_PAYMENT_FIXTURES"), default=True
        ),
        cors_origins=cors_origins,
        delivery_zones_json=os.getenv(
            "DELIVERY_ZONES_JSON",
            '{"Coimbatore":["641001","641002","641004","641011","641012","641014","641018","641035","641045"],"Bengaluru":["560001","560034","560038"]}',
        ),
        delivery_bounds_json=os.getenv(
            "DELIVERY_BOUNDS_JSON",
            '{"Coimbatore":[10.90,76.85,11.15,77.10],"Bengaluru":[12.80,77.40,13.15,77.80]}',
        ),
    )
    if env_name == "production":
        if any(len(secret) < 32 or secret.startswith("dev-") for secret in (settings.jwt_secret, settings.otp_secret)):
            raise ValueError("Production requires independent JWT_SECRET and OTP_SECRET values of at least 32 characters")
        if settings.jwt_secret == settings.otp_secret:
            raise ValueError("JWT_SECRET and OTP_SECRET must be different")
        if settings.allow_test_payment_fixtures:
            raise ValueError("Disable ALLOW_TEST_PAYMENT_FIXTURES in production")
        if settings.allow_simulated_sms:
            raise ValueError("Disable ALLOW_SIMULATED_SMS in production")
        if not settings.auth_cookie_secure:
            raise ValueError("Production requires AUTH_COOKIE_SECURE=true")
        if not settings.mfa_encryption_key:
            raise ValueError("Production requires a dedicated MFA_ENCRYPTION_KEY (Fernet key)")
        if not settings.razorpay_live_sandbox_enabled or settings.razorpay_webhook_secret.startswith("dev-"):
            raise ValueError("Configure the payment gateway and webhook credentials in production")
    return settings
