"""What the model must return for one call: structured outputs constrain it to exactly this shape.

Every fact carries `evidence`, a quote copied from the call's text; `app.extraction.validate` drops a fact
whose quote is not in the text. A field the text says nothing about is null, never a guess. The enums
match the lookups in silver (silver.region, silver.theme, silver.support_form, silver.call_group).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Size = Literal["micro", "small", "medium", "large"]
Group = Literal["startup", "consortium", "research_body", "local_authority"]
Region = Literal[
    "dolnośląskie",
    "kujawsko-pomorskie",
    "lubelskie",
    "lubuskie",
    "łódzkie",
    "małopolskie",
    "mazowieckie",
    "opolskie",
    "podkarpackie",
    "podlaskie",
    "pomorskie",
    "śląskie",
    "świętokrzyskie",
    "warmińsko-mazurskie",
    "wielkopolskie",
    "zachodniopomorskie",
    "country",
    "eu",
]
Theme = Literal[
    "DIGITALISATION",
    "R_AND_D",
    "ENERGY_EFFICIENCY",
    "RENEWABLES",
    "EXPORT",
    "TRAINING",
    "INVESTMENT",
    "STARTUP",
]
SupportForm = Literal["grant", "lump_sum", "cascade_grant", "loan", "voucher"]
# Lines of business (silver.activity_profile); the same list is in backend-api and frontend-app
ActivityProfile = Literal[
    "AGRICULTURE",
    "LIVESTOCK",
    "AQUACULTURE",
    "FISHING",
    "FORESTRY",
    "FOOD_PROCESSING",
    "MANUFACTURING",
    "CONSTRUCTION",
    "ENERGY",
    "ENVIRONMENT",
    "TRADE",
    "TRANSPORT",
    "TOURISM",
    "IT",
    "CREATIVE",
    "PROFESSIONAL",
    "RESEARCH",
    "FINANCE",
    "REAL_ESTATE",
    "HEALTH",
    "SOCIAL_CARE",
    "EDUCATION",
    "SPORT",
    "PERSONAL_SERVICES",
]
Currency = Literal["PLN", "EUR"]

EVIDENCE = (
    "Jeden ciągły fragment skopiowany dosłownie z tekstu naboru, który potwierdza wartość: "
    "bez skrótów, wielokropków i zmian w pisowni, od kilku słów do jednego zdania."
)


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence: str = Field(description=EVIDENCE)


class SizesFact(Fact):
    values: list[Size] = Field(description="Wielkości przedsiębiorstw, które mogą złożyć wniosek. MŚP to micro, small i medium.")


class GroupsFact(Fact):
    values: list[Group] = Field(
        description=(
            "Rodzaje wnioskodawców poza wielkością firmy: startup (młode firmy), consortium (projekt w konsorcjum "
            "lub partnerstwie), research_body (jednostki naukowe, uczelnie), local_authority (samorządy, JST)."
        )
    )


class RegionsFact(Fact):
    values: list[Region] = Field(
        description=(
            "Województwa, w których musi być realizowany projekt; 'country' dla naboru ogólnopolskiego, "
            "'eu' dla naboru otwartego w całej Unii Europejskiej."
        )
    )


class ThemesFact(Fact):
    values: list[Theme] = Field(description="Tematy projektów, które nabór finansuje.")


class PkdFact(Fact):
    allowed: list[str] = Field(description="Kody PKD dopuszczone w naborze, np. '62.01.Z'.")
    excluded: list[str] = Field(description="Kody PKD wykluczone z naboru.")


class PkdGuessFact(Fact):
    codes: list[str] = Field(
        description=(
            "Najbardziej prawdopodobne kody PKD 2007 (pełne podklasy, np. '03.12.Z') działalności, którą muszą "
            "prowadzić wnioskodawcy, wywnioskowane z opisu, gdy tekst nie podaje kodów wprost."
        )
    )


class ActivitiesFact(Fact):
    values: list[ActivityProfile] = Field(
        description=(
            "Profile działalności wnioskodawców, do których skierowany jest nabór: AGRICULTURE (uprawy), "
            "LIVESTOCK (hodowla zwierząt), AQUACULTURE (chów i hodowla ryb i organizmów wodnych), FISHING "
            "(rybołówstwo, rybactwo), FORESTRY (leśnictwo, drewno), FOOD_PROCESSING (przetwórstwo spożywcze), "
            "MANUFACTURING (produkcja, wydobycie), CONSTRUCTION, ENERGY (energetyka, OZE), ENVIRONMENT (odpady, "
            "woda, ścieki, ochrona środowiska), TRADE, TRANSPORT (transport, logistyka), TOURISM (turystyka, "
            "hotele, gastronomia), IT (oprogramowanie, telekomunikacja), CREATIVE (kultura, media), PROFESSIONAL "
            "(doradztwo, usługi dla firm), RESEARCH (B+R jako działalność), FINANCE, REAL_ESTATE, HEALTH, "
            "SOCIAL_CARE, EDUCATION, SPORT, PERSONAL_SERVICES (usługi dla ludności)."
        )
    )


class AmountFact(Fact):
    min: float | None = Field(description="Minimalne dofinansowanie JEDNEGO projektu, w pełnych jednostkach waluty.")
    max: float | None = Field(description="Maksymalne dofinansowanie JEDNEGO projektu, w pełnych jednostkach waluty.")
    currency: Currency


class BudgetFact(Fact):
    amount: float = Field(
        description=(
            "Budżet całego naboru (alokacja, pula środków, kwota przeznaczona na dofinansowanie wszystkich "
            "projektów), w pełnych jednostkach waluty."
        )
    )
    currency: Currency


class InstitutionFact(Fact):
    name: str = Field(
        description=(
            "Nazwa instytucji, która ogłasza lub prowadzi nabór, tak jak w tekście, np. 'Narodowe Centrum Badań "
            "i Rozwoju'. Nie portal, na którym nabór opublikowano."
        )
    )


class PercentRangeFact(Fact):
    min_percent: float | None = Field(description="Najniższy poziom dofinansowania w % kosztów kwalifikowalnych.")
    max_percent: float | None = Field(description="Najwyższy poziom dofinansowania w % kosztów kwalifikowalnych.")


class PercentFact(Fact):
    min_percent: float = Field(description="Minimalny wkład własny wnioskodawcy w % kosztów kwalifikowalnych.")


class SupportFormFact(Fact):
    value: SupportForm = Field(
        description=(
            "grant (dotacja), lump_sum (kwoty ryczałtowe), cascade_grant (grant kaskadowy od operatora), "
            "loan (pożyczka), voucher (bon)."
        )
    )


class CallExtraction(BaseModel):
    """Null means: the text does not say."""

    model_config = ConfigDict(extra="forbid")

    sizes: SizesFact | None
    groups: GroupsFact | None
    regions: RegionsFact | None
    themes: ThemesFact | None
    pkd: PkdFact | None
    pkd_guess: PkdGuessFact | None
    activity_profiles: ActivitiesFact | None
    amount: AmountFact | None
    budget: BudgetFact | None
    institution: InstitutionFact | None
    aid_intensity: PercentRangeFact | None
    own_contribution: PercentFact | None
    support_form: SupportFormFact | None
