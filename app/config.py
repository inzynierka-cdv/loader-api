from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # In each AliasChoices the first name is what Terraform writes to /etc/app/config.env on the VM (the infra repo
    # is the source of truth for names); the second is the local name from .env / docker-compose.yml
    database_url: str
    google_cloud_project: str = Field(validation_alias=AliasChoices("PROJECT_ID", "GOOGLE_CLOUD_PROJECT"))
    pubsub_landing_topic: str = "landing-events"
    # On GCP: `landing-loader` from Terraform (SUBSCRIPTION); the default matches the emulator
    pubsub_landing_subscription: str = Field(
        default="loader-landing", validation_alias=AliasChoices("SUBSCRIPTION", "PUBSUB_LANDING_SUBSCRIPTION")
    )
    # Commands such as `{"cmd": "refresh_marts"}` published by Cloud Scheduler. Off by default: on GCP the
    # subscription does not exist yet (not in Terraform), and a listener on a missing subscription would stop,
    # turning /health into 503. docker-compose.yml turns it on for the emulator.
    pubsub_commands_topic: str = "loader-commands"
    pubsub_commands_subscription: str | None = None
    gcs_bucket: str = Field(default="loader-local", validation_alias=AliasChoices("BUCKET_NAME", "GCS_BUCKET"))


settings = Settings()
