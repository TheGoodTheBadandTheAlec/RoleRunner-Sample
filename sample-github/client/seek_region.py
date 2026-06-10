"""SEEK region, domain, location, and work-rights options for client onboarding."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RegionOption:
    code: str
    label: str
    base_url: str
    default_location_slug: str
    locations: tuple[tuple[str, str], ...]
    work_rights: tuple[tuple[str, str], ...]


SEEK_REGIONS: dict[str, RegionOption] = {
    "NZ": RegionOption(
        code="NZ",
        label="New Zealand",
        base_url="https://nz.seek.com",
        default_location_slug="All-New-Zealand",
        locations=(
            ("All New Zealand", "All-New-Zealand"),
            ("Auckland", "Auckland"),
            ("Wellington", "Wellington"),
            ("Canterbury", "Canterbury"),
            ("Christchurch", "Christchurch"),
            ("Hamilton", "Hamilton"),
            ("Tauranga", "Tauranga"),
            ("Dunedin", "Dunedin"),
            ("Remote / Work from home", "Work-from-home"),
        ),
        work_rights=(
            ("I am a New Zealand citizen", "nz_citizen"),
            ("I am a New Zealand permanent resident", "nz_permanent_resident"),
            ("I have a valid New Zealand work visa", "nz_work_visa"),
            ("I require employer sponsorship", "sponsorship_required"),
        ),
    ),
    "AU": RegionOption(
        code="AU",
        label="Australia",
        base_url="https://www.seek.com.au",
        default_location_slug="All-Australia",
        locations=(
            ("All Australia", "All-Australia"),
            ("Sydney NSW", "Sydney-NSW"),
            ("Melbourne VIC", "Melbourne-VIC"),
            ("Brisbane QLD", "Brisbane-QLD"),
            ("Perth WA", "Perth-WA"),
            ("Adelaide SA", "Adelaide-SA"),
            ("Canberra ACT", "Canberra-ACT"),
            ("Hobart TAS", "Hobart-TAS"),
            ("Darwin NT", "Darwin-NT"),
            ("Gold Coast QLD", "Gold-Coast-QLD"),
            ("Remote / Work from home", "Work-from-home"),
        ),
        work_rights=(
            ("I am an Australian citizen", "au_citizen"),
            ("I am an Australian permanent resident", "au_permanent_resident"),
            ("I am a New Zealand citizen with Australian work rights", "au_nz_citizen"),
            ("I have a temporary visa with no work restrictions", "au_work_visa_unrestricted"),
            ("I have a temporary visa with work restrictions", "au_work_visa_restricted"),
            ("I require employer sponsorship", "sponsorship_required"),
        ),
    ),
}


def region_for(code: str) -> RegionOption:
    return SEEK_REGIONS.get((code or "NZ").upper(), SEEK_REGIONS["NZ"])


def base_url_for_region(code: str) -> str:
    return region_for(code).base_url


def default_location_slug_for_region(code: str) -> str:
    return region_for(code).default_location_slug


def label_for_work_right(code: str, value: str) -> str:
    region = region_for(code)
    for label, stored in region.work_rights:
        if value == stored or value == label:
            return label
    return value

