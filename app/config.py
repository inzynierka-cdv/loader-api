from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    google_cloud_project: str
    pubsub_landing_topic: str = "landing-events"
    pubsub_landing_subscription: str = "loader-landing"
    gcs_bucket: str = "loader-local"


settings = Settings()
