from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    google_cloud_project: str
    # The names on GCP differ from these defaults (`landing` / `landing-loader`); set them in the environment there
    pubsub_landing_topic: str = "landing-events"
    pubsub_landing_subscription: str = "loader-landing"
    # Commands such as `{"cmd": "refresh_marts"}` published by Cloud Scheduler; empty disables the listener
    pubsub_commands_topic: str = "loader-commands"
    pubsub_commands_subscription: str | None = "loader-commands"
    gcs_bucket: str = "loader-local"


settings = Settings()
