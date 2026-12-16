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
# Applicant types (silver.beneficiary_type, migration 018)
Beneficiary = Literal[
    "enterprise",
    "public_service_company",
    "financial_institution",
    "business_support",
    "partnership",
    "labour_market",
    "health_care",
    "education",
    "culture_sport",
    "social_economy",
    "farmer",
    "fisher",
    "research_body",
    "local_authority",
    "public_body",
    "ngo",
    "social_partner",
    "church",
    "individual",
    "housing",
    "other",
]
AidBasis = Literal[
    "de_minimis",
    "gber_regional",
    "gber_sme",
    "gber_rd",
    "gber_innovation",
    "gber_training",
    "gber_environment",
    "not_state_aid",
    "other",
]
# Places narrower than a voivodeship (silver.call_area)
AreaKind = Literal[
    "subregion", "county", "municipality", "fst", "lag", "osi", "zit", "rural", "eastern_poland", "other"
]
# What a project's money may be spent on (silver.cost_type); the same list is in backend-api and frontend-app
CostType = Literal[
    "EQUIPMENT",
    "CONSTRUCTION",
    "REAL_ESTATE",
    "INTANGIBLE",
    "SOFTWARE",
    "STAFF",
    "RD_SERVICES",
    "ADVISORY",
    "TRAINING",
    "PROMOTION",
    "ENERGY_INSTALLATIONS",
    "WORKING_CAPITAL",
]

EVIDENCE = (
    "Jeden ciągły fragment skopiowany dosłownie z tekstu naboru, który potwierdza wartość: "
    "bez skrótów, wielokropków i zmian w pisowni, od kilku słów do jednego zdania. Gdy fakt podaje regulamin "
    "lub kryteria, cytuj je, a nie stronę naboru."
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


class BeneficiariesFact(Fact):
    values: list[Beneficiary] = Field(
        description=(
            "Rodzaje podmiotów, które mogą złożyć wniosek: enterprise (przedsiębiorcy dowolnej wielkości; wielkość "
            "w sizes), public_service_company (przedsiębiorstwa realizujące cele publiczne, operatorzy "
            "infrastruktury, przewoźnicy, wodociągi), financial_institution, business_support (instytucje otoczenia "
            "biznesu, parki, inkubatory, ośrodki innowacji), partnership (partnerstwa, konsorcja, klastry), "
            "labour_market (instytucje rynku pracy), health_care (podmioty lecznicze), education (szkoły, "
            "przedszkola, ośrodki kształcenia), culture_sport (instytucje kultury, kluby sportowe), social_economy "
            "(podmioty ekonomii społecznej, pomocy społecznej), farmer (rolnicy, grupy producentów rolnych), "
            "fisher, research_body (uczelnie, instytuty, organizacje badawcze), local_authority (JST, ich związki "
            "i jednostki), public_body (administracja rządowa, agencje, inne podmioty publiczne), ngo (fundacje, "
            "stowarzyszenia, LGD), social_partner (izby gospodarcze, organizacje pracodawców, związki zawodowe), "
            "church, individual (osoby fizyczne, gospodarstwa domowe), housing (wspólnoty i spółdzielnie "
            "mieszkaniowe), other."
        )
    )
    open_to_any_entity: bool = Field(description="true: wniosek może złożyć każdy podmiot, bez ograniczeń typu.")


class DesignatedApplicantFact(Fact):
    designated: bool = Field(
        description="true: wnioskodawca jest wskazany z góry z nazwy (nabór niekonkurencyjny, imienny wykaz)."
    )
    firms_as_final_recipients: bool | None = Field(
        description=(
            "true: wskazany wnioskodawca (operator) przekazuje wsparcie dalej firmom, np. jako granty lub bony; "
            "null: tekst nie mówi."
        )
    )


class CompanyAgeFact(Fact):
    min_months: int | None = Field(description="Minimalny okres prowadzenia działalności przez wnioskodawcę, w miesiącach.")
    max_months: int | None = Field(
        description="Najdłuższy dopuszczalny okres prowadzenia działalności (np. startup do 5 lat = 60), w miesiącach."
    )


class FiscalYearsFact(Fact):
    min_closed_years: int = Field(description="Wymagana liczba zamkniętych lat obrotowych wnioskodawcy.")


class ProjectValueFact(Fact):
    min_eligible_cost: float | None = Field(
        description="Minimalna wartość kosztów kwalifikowalnych projektu, w pełnych jednostkach waluty."
    )
    max_eligible_cost: float | None = Field(
        description="Maksymalna wartość kosztów kwalifikowalnych projektu, w pełnych jednostkach waluty."
    )
    currency: Currency


class AidFact(Fact):
    basis: list[AidBasis] = Field(
        description=(
            "Podstawy pomocy publicznej w naborze: de_minimis, gber_regional (regionalna pomoc inwestycyjna, GBER "
            "art. 14), gber_sme (pomoc dla MŚP: inwestycje, doradztwo, targi, GBER art. 17-20), gber_rd (projekty "
            "B+R, art. 25), gber_innovation (innowacje w MŚP, klastry, art. 27-29), gber_training (szkolenia, "
            "art. 31), gber_environment (ochrona środowiska i energia, art. 36-49), not_state_aid (projekt bez "
            "pomocy publicznej), other."
        )
    )


class IntensityBySizeFact(Fact):
    micro: float | None = Field(description="Maksymalny poziom dofinansowania dla mikroprzedsiębiorstw, w %.")
    small: float | None = Field(description="Jw. dla małych przedsiębiorstw.")
    medium: float | None = Field(description="Jw. dla średnich przedsiębiorstw.")
    large: float | None = Field(description="Jw. dla dużych przedsiębiorstw.")


class Area(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Nazwa obszaru tak jak w tekście, np. 'powiat bieszczadzki', 'gmina Ustrzyki Dolne'.")
    kind: AreaKind = Field(
        description=(
            "subregion (podregion), county (powiat), municipality (gmina, miasto), fst (obszar Funduszu "
            "Sprawiedliwej Transformacji), lag (obszar LGD lub RLGD), osi (obszar strategicznej interwencji), zit "
            "(obszar ZIT lub IIT), rural (obszary wiejskie), eastern_poland (Polska Wschodnia), other."
        )
    )


class AreasFact(Fact):
    areas: list[Area] = Field(
        description="Obszary węższe niż województwo, na których musi być realizowany projekt. Bez województw."
    )


class SpecialisationFact(Fact):
    kis_required: bool = Field(description="true: projekt musi wpisywać się w krajową inteligentną specjalizację (KIS).")
    ris_required: bool = Field(
        description="true: projekt musi wpisywać się w regionalną inteligentną specjalizację (RIS)."
    )


class ConsortiumFact(Fact):
    required: bool = Field(description="true: projekt musi realizować konsorcjum lub partnerstwo.")
    min_partners: int | None = Field(description="Minimalna liczba członków konsorcjum, z liderem.")
    research_partner: bool = Field(description="true: w konsorcjum musi być jednostka naukowa lub uczelnia.")
    foreign_partner: bool = Field(description="true: wymagany partner z innego kraju.")


class RdFact(Fact):
    required: bool = Field(description="true: projekt musi obejmować prace badawczo-rozwojowe.")
    min_trl: int | None = Field(description="Minimalny poziom gotowości technologicznej (TRL 1-9) na starcie projektu.")


class CostTypesFact(Fact):
    values: list[CostType] = Field(
        description=(
            "Rodzaje kosztów kwalifikowalnych: EQUIPMENT (maszyny, urządzenia, sprzęt), CONSTRUCTION (roboty "
            "budowlane), REAL_ESTATE (zakup nieruchomości, gruntów), INTANGIBLE (wartości niematerialne i prawne, "
            "licencje, patenty), SOFTWARE (oprogramowanie, usługi IT), STAFF (wynagrodzenia), RD_SERVICES (usługi "
            "badawcze, podwykonawstwo B+R), ADVISORY (doradztwo), TRAINING (szkolenia), PROMOTION (promocja, "
            "targi, rynki zagraniczne), ENERGY_INSTALLATIONS (OZE, efektywność energetyczna), WORKING_CAPITAL "
            "(kapitał obrotowy, koszty bieżące)."
        )
    )


class ProjectTimingFact(Fact):
    end_by: str | None = Field(description="Najpóźniejsza data zakończenia projektu, RRRR-MM-DD.")
    start_after_application: bool | None = Field(
        description="true: prace nie mogą się rozpocząć przed złożeniem wniosku (efekt zachęty)."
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
    # From v6: what the regulamin and the criteria say
    beneficiaries: BeneficiariesFact | None
    designated_applicant: DesignatedApplicantFact | None
    company_age: CompanyAgeFact | None
    fiscal_years: FiscalYearsFact | None
    project_value: ProjectValueFact | None
    aid: AidFact | None
    intensity_by_size: IntensityBySizeFact | None
    areas: AreasFact | None
    specialisation: SpecialisationFact | None
    consortium: ConsortiumFact | None
    rd: RdFact | None
    cost_types: CostTypesFact | None
    project_timing: ProjectTimingFact | None


# Facts the model guesses from the description, not reads: never stated, so never 'document'
INFERRED_FIELDS = frozenset({"pkd_guess", "activity_profiles"})
