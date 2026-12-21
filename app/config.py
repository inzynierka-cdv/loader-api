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
    # Commands such as `{"cmd": "refresh_marts"}` published by Cloud Scheduler. On GCP: `loader-commands` from
    # Terraform (COMMANDS_SUBSCRIPTION). Off when unset: a listener on a missing subscription would stop, turning
    # /health into 503. docker-compose.yml turns it on for the emulator.
    pubsub_commands_topic: str = "loader-commands"
    pubsub_commands_subscription: str | None = Field(
        default=None, validation_alias=AliasChoices("COMMANDS_SUBSCRIPTION", "PUBSUB_COMMANDS_SUBSCRIPTION")
    )
    gcs_bucket: str = Field(default="loader-local", validation_alias=AliasChoices("BUCKET_NAME", "GCS_BUCKET"))

    # Facts read from call texts by Gemini on Vertex AI (`{"cmd": "extract_calls"}`). Off by default: every
    # run costs money and needs Vertex AI credentials (ADC), which the emulator setup does not have.
    extract_enabled: bool = False
    extract_compact: bool = False
    extract_chapters: bool = False  # whole sections take precedence over compact
    # A model enabled in the project (Vertex AI Model Garden)
    llm_model: str = "gemini-3.8-flash"
    # minimal | low | medium | high; empty sends no thinking setting, for a model that does not take one
    llm_thinking_level: str | None = "low"
    # The project with the model enabled in Model Garden; the Pub/Sub project when not set
    vertex_project_id: str | None = None
    vertex_region: str = "global"
    # A credentials file for Vertex AI only (local runs); unset on the VM, where ADC is the service account
    vertex_credentials_file: str | None = None
    # Calls read per run: a ceiling on the cost and on how long one command message is held
    extract_batch_limit: int = 100


settings = Settings()
