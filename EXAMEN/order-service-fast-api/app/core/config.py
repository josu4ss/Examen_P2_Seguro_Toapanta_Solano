from decimal import Decimal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):

    APP_NAME: str = "order-service"
    APP_VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    # ==========================================
    # PostgreSQL (base propia: order_db)
    # ==========================================

    DB_HOST: str
    DB_PORT: int
    DB_NAME: str
    DB_USER: str
    DB_PASSWORD: str

    # ==========================================
    # User Service (identidad y roles)
    # ==========================================

    USER_SERVICE_URL: str = "http://127.0.0.1:3001"
    USER_SERVICE_AUTH_ME_PATH: str = "/api/v1/auth/me"
    USER_SERVICE_TIMEOUT_SECONDS: float = 3.0

    # ==========================================
    # Product Service (precio y stock)
    # ==========================================

    PRODUCT_SERVICE_URL: str = "http://127.0.0.1:8000"
    PRODUCT_SERVICE_TIMEOUT_SECONDS: float = 3.0

    # Secreto compartido con Product Service para los endpoints internos.
    INTERNAL_SERVICE_TOKEN: str = Field(min_length=32)

    # ==========================================
    # Reglas de negocio y límites
    # ==========================================

    # IVA vigente en Ecuador.
    TAX_RATE: Decimal = Decimal("0.15")

    MAX_ITEMS_PER_ORDER: int = 20
    MAX_ORDER_TOTAL: Decimal = Decimal("9999999999.99")

    # Pedidos que un mismo usuario puede crear por minuto.
    ORDER_CREATION_LIMIT_PER_MINUTE: int = 10

    # Tamaño máximo del cuerpo de una solicitud.
    MAX_BODY_BYTES: int = 16384

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
    )

    @property
    def DATABASE_URL(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
        )


settings = Settings()
