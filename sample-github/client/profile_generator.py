"""
Profile generator — build candidate_profile.txt from structured onboarding answers.

Client-facing: the onboarding wizard collects answers, this module writes the
authoritative profile file that answerer.py and the LLM use for form filling.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from client.seek_region import label_for_work_right


@dataclass
class OnboardingAnswers:
    """Structured answers collected during user onboarding."""

    # Required
    full_name: str = ""
    city: str = ""
    country: str = ""              # Set from seek_region during onboarding
    work_rights: str = ""          # e.g. "citizen", "permanent_resident", "work_visa"
    visa_type: str = ""            # e.g. "Post-study work visa (open)", "482 visa"
    visa_expiry: str = ""          # e.g. "17 January 2027"
    sponsorship_required: str = "No"
    notice_period: str = ""        # e.g. "Available immediately", "2 weeks"
    salary_min: int = 0            # e.g. 80000 (AUD or NZD)
    salary_max: int = 0            # e.g. 110000
    salary_currency: str = ""      # Set from seek_region: "AUD" or "NZD"
    seek_region: str = ""          # "NZ" or "AU" — MUST be set during onboarding

    # Optional
    preferred_name: str = ""
    seek_location_slug: str = ""
    pronouns: str = ""
    willing_to_relocate: str = ""  # e.g. "Yes - Auckland"
    work_arrangement: str = ""     # e.g. "remote", "hybrid", "onsite", "flexible"
    current_status: str = ""       # e.g. "Employed full-time", "Self-employed"
    drivers_licence: str = "Yes"
    cover_letter_style: str = "formal"  # formal / conversational / technical
    industries_to_exclude: list[str] = field(default_factory=list)
    email: str = ""
    phone: str = ""

    # Input files used for context generation
    raw_material_paths: list[str] = field(default_factory=list)

    # Disclosures (all default No — user overrides if needed)
    criminal_convictions: str = "No"
    medical_conditions: str = "No"
    taking_medication: str = "No"

    def validate(self) -> list[str]:
        """Return list of missing required fields."""
        errors = []
        if not self.full_name.strip():
            errors.append("Full name is required")
        if not self.city.strip():
            errors.append("City/location is required")
        if not self.work_rights.strip():
            errors.append("Work rights selection is required")
        if not self.notice_period.strip():
            errors.append("Notice period is required")
        if self.salary_min <= 0 or self.salary_max <= 0:
            errors.append("Salary range is required (min and max)")
        if self.salary_min > self.salary_max:
            errors.append("Salary min must be less than or equal to max")
        return errors


def _work_rights_block(answers: OnboardingAnswers) -> list[str]:
    """Generate region-specific work-rights facts using SEEK dropdown wording."""
    country_label = "NEW ZEALAND" if answers.seek_region == "NZ" else "AUSTRALIA"
    lines = [f"WORK RIGHTS ({country_label})"]
    wr = answers.work_rights.lower().strip()
    display_right = label_for_work_right(answers.seek_region, answers.work_rights)

    citizen_codes = {
        "citizen",
        "permanent_resident",
        "permanent resident",
        "nz_citizen",
        "nz_permanent_resident",
        "au_citizen",
        "au_permanent_resident",
        "au_nz_citizen",
    }
    visa_codes = {
        "work_visa",
        "work visa",
        "visa",
        "nz_work_visa",
        "au_work_visa_unrestricted",
        "au_work_visa_restricted",
    }

    if wr in citizen_codes:
        lines.append("- Citizen / permanent resident: Yes")
        lines.append(f"- Legal right to work: {display_right}")
        lines.append("- Sponsorship required: No")
        lines.append(f"- Visa detail text: {display_right}.")
    elif wr in visa_codes:
        lines.append("- Citizen / permanent resident: No")
        visa_type = answers.visa_type or display_right or "Work visa"
        lines.append(f"- Legal right to work: {display_right or visa_type}")
        if answers.visa_expiry:
            lines.append(f"- Visa expiry: {answers.visa_expiry}")
        lines.append(f"- Sponsorship required: {answers.sponsorship_required}")
        detail = visa_type
        if answers.visa_expiry:
            detail += f". Expires {answers.visa_expiry}"
        detail += ". No restrictions on work hours."
        lines.append(f"- Visa detail text: {detail}")
    elif wr == "sponsorship_required":
        lines.append("- Citizen / permanent resident: No")
        lines.append("- Legal right to work: I require employer sponsorship")
        lines.append("- Sponsorship required: Yes")
        lines.append("- Visa detail text: Requires employer sponsorship.")
    else:
        lines.append(f"- Legal right to work: {display_right}")
        if answers.visa_type:
            lines.append(f"- Visa type: {answers.visa_type}")
        if answers.visa_expiry:
            lines.append(f"- Visa expiry: {answers.visa_expiry}")
        lines.append(f"- Sponsorship required: {answers.sponsorship_required}")

    return lines


def _salary_text(answers: OnboardingAnswers) -> str:
    """Format salary expectation text."""
    lo = f"${answers.salary_min:,}"
    hi = f"${answers.salary_max:,}"
    mid = f"${(answers.salary_min + answers.salary_max) // 2:,}"
    return (
        f"{lo}-{hi} {answers.salary_currency} annual base "
        f"(pick dropdown band closest to role listing; default ~{mid})"
    )


def generate_profile(answers: OnboardingAnswers) -> str:
    """
    Generate candidate_profile.txt content from structured onboarding answers.

    The output format matches the existing candidate_profile.txt schema
    that answerer.py's _profile_facts() parser expects.
    """
    name = answers.full_name.strip()
    sections: list[str] = []

    # Header
    sections.append(f"CANDIDATE APPLICATION PROFILE — {name}")
    sections.append(
        "Use these facts for ALL Seek employer question forms. They are authoritative."
    )

    # IDENTITY
    identity = ["", "IDENTITY"]
    identity.append(f"- Legal / full name: {name}")
    if answers.preferred_name.strip():
        identity.append(f"- Preferred name: {answers.preferred_name.strip()}")
    if answers.pronouns.strip():
        identity.append(f"- Pronouns: {answers.pronouns.strip()}")
    if answers.email.strip():
        identity.append(f"- Email: {answers.email.strip()}")
    if answers.phone.strip():
        identity.append(f"- Phone: {answers.phone.strip()}")
    loc = answers.city.strip()
    if answers.country.strip() and answers.country.strip() not in loc:
        country_short = "NZ" if "zealand" in answers.country.lower() else answers.country.strip()
        loc += f", {country_short}"
    if answers.willing_to_relocate.strip():
        loc += f" ({answers.willing_to_relocate.strip()})"
    identity.append(f"- Location: {loc}")
    identity.append(f"- Where heard about role: Seek")
    sections.extend(identity)

    # WORK RIGHTS
    sections.append("")
    sections.extend(_work_rights_block(answers))

    # EMPLOYMENT
    employment = ["", "EMPLOYMENT"]
    employment.append(f"- Notice period: {answers.notice_period.strip()}")
    if answers.current_status.strip():
        employment.append(f"- Current status: {answers.current_status.strip()}")
    employment.append(f"- Salary expectations: {_salary_text(answers)}")
    employment.append(
        f"- Free-text salary answers: state the ${answers.salary_min:,}-"
        f"${answers.salary_max:,} range and willingness to discuss package"
    )
    employment.append("- Where heard about role: Seek")
    if answers.work_arrangement.strip():
        employment.append(f"- Work arrangement preference: {answers.work_arrangement.strip()}")
    sections.extend(employment)

    # LICENCE & TRANSPORT
    sections.append("")
    sections.append("LICENCE & TRANSPORT")
    region = "NZ" if answers.seek_region == "NZ" else "AU"
    sections.append(f"- {region} driver's licence: {answers.drivers_licence}")

    # DISCLOSURES
    sections.append("")
    sections.append("DISCLOSURES (answer honestly — default No unless resume states otherwise)")
    sections.append(f"- Criminal convictions / offences: {answers.criminal_convictions}")
    sections.append("- Criminal, traffic, or transport-related convictions: No")
    sections.append("- Criminal / bankruptcy records relevant to role: No")
    sections.append(f"- Medical conditions / pre-existing injuries: {answers.medical_conditions}")
    sections.append("- Psychological conditions: No")
    sections.append(f"- Taking medication (including OTC): {answers.taking_medication}")
    sections.append(
        "- Spouse / partner / relative / household member employed at this company: No"
    )
    sections.append(
        "- If form asks for details after a Yes to medical/criminal: NA or N/A "
        "(because answers above are No)"
    )

    # CONSENT & RECRUITMENT CHECKS
    sections.append("")
    sections.append(
        "CONSENT & RECRUITMENT CHECKS (always agree when asked as part of hiring)"
    )
    sections.append("- Police / criminal history / background / vetting checks: Yes — consent")
    sections.append("- Pre-employment screening: Yes — consent")
    sections.append("- Drug testing / drug screening: Yes — willing to participate")
    sections.append("- Alcohol testing: Yes — willing to participate")
    sections.append("- Reference checks: Yes — consent")
    sections.append("- Credit checks: Yes — consent if required for role")
    sections.append("- Medical assessment required for recruitment: Yes — willing to participate")
    sections.append("- Employer-specific background checks: Yes — consent")
    sections.append(
        "- Assessment centre / psychometric / interview steps: Yes — willing to participate"
    )
    sections.append("- Acknowledgement that information is true: Yes")
    sections.append(
        "- Privacy / data-use consent for recruitment: Yes / I consent / "
        "pick the affirmative consent option"
    )

    # HOW TO ANSWER FORMS
    sections.append("")
    sections.append("HOW TO ANSWER FORMS")
    sections.append(
        "- Radio/select: copy the exact option text from the form's options list."
    )
    sections.append(
        "- Consent / willingness / acknowledge questions → pick Yes, I consent, "
        "I agree, or the most affirmative option."
    )
    sections.append(
        '- "Do you HAVE X?" (criminal record, medical condition, conflict) → '
        "No unless resume clearly says otherwise."
    )
    sections.append('- "Do you CONSENT to X?" (checks, screening, vetting) → Yes.')
    pname = answers.preferred_name.strip() or name.split()[0]
    pro = answers.pronouns.strip() or ""
    sections.append(
        f"- Identity fields → {pname}, {pro + ', ' if pro else ''}{name} as appropriate."
    )
    sections.append(
        "- Never invent criminal history, medical issues, or conflicts of interest."
    )

    # SKILL & EXPERIENCE
    sections.append("")
    sections.append("SKILL & EXPERIENCE QUESTIONS")
    sections.append(
        "- Always infer from resume — do not use a fixed cached Yes/No per skill."
    )
    sections.append(
        "- Answer Yes when direct or transferable experience exists."
    )
    sections.append("- Answer No only when clearly absent from resume.")
    sections.append(
        "- Qualification, degree, certification, licence, and field-of-study questions require exact evidence: "
        "a credential in one field does NOT count as a qualification in a different field. "
        "Answer Yes only when the resume or profile explicitly names that exact credential, major, or field."
    )

    # YEARS OF EXPERIENCE
    sections.append("")
    sections.append("YEARS OF EXPERIENCE (dropdowns)")
    sections.append(
        "- Infer from resume per question — count only years relevant to the exact role asked."
    )
    sections.append(
        "- Pick the honest dropdown option; do not use a fixed default across all jobs."
    )

    return "\n".join(sections) + "\n"


def save_profile(
    answers: OnboardingAnswers,
    output_dir: Path,
) -> Path:
    """Generate and write candidate_profile.txt."""
    text = generate_profile(answers)
    out = output_dir / "candidate_profile.txt"
    out.write_text(text, encoding="utf-8")
    return out


def generate_initial_form_answers(answers: OnboardingAnswers) -> dict:
    """
    Seed form_answers.json from onboarding answers.
    These cache entries prevent unnecessary LLM calls for common fields.
    """
    fa: dict[str, str] = {}

    # Cover letter mode (bot writes it)
    fa["cover_letter_mode"] = "write_a_cover_letter"

    # Right to work
    wr = answers.work_rights.lower().strip()
    right_label = label_for_work_right(answers.seek_region, answers.work_rights)
    if wr in (
        "citizen",
        "permanent_resident",
        "permanent resident",
        "nz_citizen",
        "nz_permanent_resident",
        "au_citizen",
        "au_permanent_resident",
        "au_nz_citizen",
    ):
        fa["right_to_work_nz"] = right_label
        fa["right_to_work_au"] = right_label
        fa["right_to_work"] = right_label
    elif wr in (
        "work_visa",
        "work visa",
        "visa",
        "nz_work_visa",
        "au_work_visa_unrestricted",
        "au_work_visa_restricted",
    ):
        visa = right_label or answers.visa_type or "Work visa holder"
        fa["right_to_work_nz"] = visa
        fa["right_to_work_au"] = visa
        fa["right_to_work"] = visa
    elif wr == "sponsorship_required":
        fa["right_to_work_nz"] = "I require employer sponsorship"
        fa["right_to_work_au"] = "I require employer sponsorship"
        fa["right_to_work"] = "I require employer sponsorship"
        answers.sponsorship_required = "Yes"

    # Notice
    fa["notice_period"] = answers.notice_period.strip() or "Available immediately"
    fa["what_is_the_notice_period_for_your_current_employment"] = fa["notice_period"]

    # Sponsorship
    fa["require_sponsorship"] = answers.sponsorship_required
    fa["sponsorship_required"] = answers.sponsorship_required

    # Salary
    lo = f"${answers.salary_min:,}"
    hi = f"${answers.salary_max:,}"
    fa["salary_expectation"] = (
        f"{lo}-{hi} {answers.salary_currency} annual base, "
        "depending on the role and listed range."
    )

    # Where heard
    fa["where_did_you_hear_about_this_role"] = "Seek"

    # Identity
    if answers.preferred_name.strip():
        fa["preferred_name"] = answers.preferred_name.strip()
    if answers.pronouns.strip():
        fa["pronouns"] = answers.pronouns.strip()

    # Driver's licence
    fa["do_you_have_a_current_driver_s_licence"] = answers.drivers_licence

    # Disclosures — all No by default
    fa["have_you_been_convicted_of_any_offence_against_the_law_in_ne"] = "No"
    fa["do_you_have_any_criminal_traffic_or_transport_related_convic"] = "No"
    fa["do_you_have_relevant_or_recent_criminal_bankruptcy_records_t"] = "No"
    fa["do_you_have_any_medical_conditions_or_pre_existing_injuries_"] = "No"
    fa["are_you_taking_any_medication_including_over_the_counter_med"] = "No"
    fa["do_you_have_any_injury_or_psychological_or_medical_condition"] = "No"
    fa["do_you_have_a_spouse_partner_relative_or_household_member_al"] = "No"

    # Consent defaults
    fa["default_police_check_consent"] = "Yes"
    fa["default_background_check_consent"] = "Yes"
    fa["default_drug_screen_consent"] = "Yes"
    fa["default_reference_check_consent"] = "Yes"
    fa["default_credit_check_consent"] = "Yes"

    # Acknowledgement
    fa["i_acknowledge_that_all_information_i_provided_in_this_applic"] = "Yes"
    fa["the_information_you_supply_will_solely_be_to_assess_your_sui"] = "Yes"

    return fa


def save_form_answers(answers_dict: dict, output_dir: Path) -> Path:
    """Write seeded form_answers.json."""
    import json

    out = output_dir / "form_answers.json"
    out.write_text(
        json.dumps(answers_dict, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return out
