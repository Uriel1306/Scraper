"""Structured answers of the agents. Every text field is Hebrew and may contain [[ID]] markers where a verified figure belongs
(the code replaces them); no field takes a free-typed statistic."""

from enum import Enum

from pydantic import BaseModel, Field


class ParameterKey(str, Enum):
    ARCHITECTURE = "architecture"
    SCROLL_JOURNEY = "scroll_journey"
    BLOCKS = "blocks"
    CTAS = "ctas"
    VISUAL_DESIGN = "visual_design"
    COLORS_TYPOGRAPHY = "colors_typography"
    TONE_OF_VOICE = "tone_of_voice"
    VALUE_PROPOSITION = "value_proposition"
    DEEP_CONTENT = "deep_content"
    FEATURES = "features"
    VARIATION_SPACE = "variation_space"


PARAMETER_TITLES_HE = {
    ParameterKey.ARCHITECTURE: "1. ארכיטקטורת דפים וניווט (Site Architecture & Navigation)",
    ParameterKey.SCROLL_JOURNEY: "2. מסע הגלילה (Scroll Journey: Above & Below the Fold)",
    ParameterKey.BLOCKS: "3. חלקי האתר (Blocks & Sections)",
    ParameterKey.CTAS: "4. כפתורים והנעות לפעולה (CTAs & Friction)",
    ParameterKey.VISUAL_DESIGN: "5. עיצוב, היררכיה ויזואלית ומדיה",
    ParameterKey.COLORS_TYPOGRAPHY: "6. צבעים וטיפוגרפיה",
    ParameterKey.TONE_OF_VOICE: "7. סגנון פנייה וקופירייטינג (Tone of Voice)",
    ParameterKey.VALUE_PROPOSITION: "8. הצעת הערך: מה מוכרים ואיך",
    ParameterKey.DEEP_CONTENT: "9. תוכן עמוק (Deep Content)",
    ParameterKey.FEATURES: "10. פיצ'רים פונקציונליים וטכניים",
    ParameterKey.VARIATION_SPACE: "11. מרחב הווריאציות (Variation Space)",
}


# --- agent 1: one cluster ------------------------------------------------------------------------------------------


class ParameterAnalysis(BaseModel):
    parameter: ParameterKey
    what_exists_he: str = Field(description="(a) what exists in the data; use [[ID]] for every figure; 'לא קיים בנתונים' when absent; max 320 chars")
    why_it_works_he: str = Field(description="(b) why it works psychologically / commercially; max 320 chars")
    when_to_skip_he: str = Field(description="(c) when to skip it or be careful; max 260 chars")


class ClusterProfile(BaseModel):
    identity_he: str = Field(description="one sentence: what kind of site this cluster is; max 180 chars")
    dna_summary_he: str = Field(description="3-4 sentences: the DNA of the cluster from first principles; max 700 chars")
    parameters: list[ParameterAnalysis] = Field(description="exactly 11 entries, one per parameter, in the given order")
    iron_rules_he: list[str] = Field(description="5-8 short rules; max 150 chars each")
    data_caveats_he: list[str] = Field(description="0-4 honest limits of the data for this cluster; max 160 chars each")


class OutlierItem(BaseModel):
    cluster_key: str
    identity_he: str = Field(description="max 180 chars")
    notable_traits_he: list[str] = Field(description="3-5 traits, [[ID]] for figures; max 150 chars each")
    how_it_differs_he: str = Field(description="how it differs from the bigger clusters of its vertical; max 260 chars")
    caveat_he: str = Field(description="why no statistical conclusion can rest on it; max 160 chars")


class OutlierBatch(BaseModel):
    items: list[OutlierItem]


# --- agent 2: one vertical -----------------------------------------------------------------------------------------


class ClusterDifference(BaseModel):
    cluster_key: str
    distinguishing_traits_he: list[str] = Field(description="2-5 traits that set this cluster apart from its siblings; max 170 chars each")
    best_fit_when_he: str = Field(description="when this archetype is the right choice; max 200 chars")


class ParameterSynthesis(BaseModel):
    parameter: ParameterKey
    common_to_all_he: str = Field(description="what ALL clusters of the vertical share on this parameter ([[ID]] for figures); max 300 chars")
    how_clusters_differ_he: str = Field(description="how the clusters differ on this parameter, naming cluster keys; 'אין הבדל מהותי' when they do not; max 300 chars")


class DomainComparison(BaseModel):
    domain_identity_he: str = Field(description="one sentence: what this vertical is and what its visitor needs; max 200 chars")
    domain_dna_he: str = Field(description="3-4 sentences: the shared DNA of every site in the vertical, from first principles; max 650 chars")
    parameters: list[ParameterSynthesis] = Field(description="exactly 11 entries, one per parameter, in the given order")
    differences: list[ClusterDifference]
    must_have_vs_optional_he: list[str] = Field(description="3-6 lines: what is mandatory in this vertical and what is a free choice; max 170 chars each")
    iron_rules_he: list[str] = Field(description="4-7 short rules; max 150 chars each")
    data_caveats_he: list[str] = Field(description="0-3 honest limits; max 160 chars each")


# --- agent 3a: across verticals ------------------------------------------------------------------------------------


class ComparisonRow(BaseModel):
    parameter: ParameterKey
    emergency_he: str = Field(description="max 140 chars; 'לא קיים בנתונים' when the vertical is missing")
    appointments_he: str = Field(description="max 140 chars; 'לא קיים בנתונים' when the vertical is missing")
    portfolio_he: str = Field(description="max 140 chars; 'לא קיים בנתונים' when the vertical is missing")
    why_different_he: str = Field(description="first-principles reason for the difference; max 200 chars")


class UniversalLaw(BaseModel):
    law_he: str = Field(description="max 150 chars")
    evidence_he: str = Field(description="the verified figures that support it, [[ID]] markers; max 200 chars")
    exceptions_he: str = Field(description="when it does not hold; max 160 chars")


class CrossDomainComparison(BaseModel):
    rows: list[ComparisonRow] = Field(description="exactly 11 rows, one per parameter, in the given order")
    universal_laws: list[UniversalLaw] = Field(description="4-8 laws that hold in every vertical")
    domain_specific_laws_he: list[str] = Field(description="3-6 laws that hold only in one vertical, naming it; max 170 chars each")
    data_caveats_he: list[str] = Field(description="0-3 honest limits; max 160 chars each")


# --- agent 3b: chief editor ----------------------------------------------------------------------------------------


class ArchitectureSection(BaseModel):
    title_he: str
    body_he: str = Field(description="max 700 chars")


class ChiefEditorOutput(BaseModel):
    narrative_he: str = Field(description="a flowing 4-6 paragraph Hebrew explanation of how the three worlds differ and why; max 2200 chars")
    architecture_guide: list[ArchitectureSection] = Field(description="4-6 sections: how to architect a site for each vertical, first principles")
    iron_laws_he: list[str] = Field(description="8-12 universal iron laws; max 150 chars each")
    data_caveats_he: list[str] = Field(description="0-4 honest limits; max 160 chars each")
