import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Protocol
from urllib.parse import urlparse

class UnsupportedStructureError(RuntimeError):
    pass


class SourceBlockedError(RuntimeError):
    pass


class SourceAdapter(Protocol):
    name: str
    source_type: str

    def fetch(self, url: str | None = None) -> list[dict]: ...


@dataclass(frozen=True)
class BuiltinSource:
    name: str
    adapter: SourceAdapter


@dataclass(frozen=True)
class FunctionAdapter:
    name: str
    source_type: str
    fetcher: Callable[[], list[dict]]
    supports_queries: bool = False

    def fetch(self, url: str | None = None, query: str | None = None) -> list[dict]:
        return self.fetcher(query=query) if self.supports_queries else self.fetcher()


@dataclass(frozen=True)
class UnsupportedBuiltinAdapter:
    name: str
    source_type: str

    def fetch(self, url: str | None = None) -> list[dict]:
        raise UnsupportedStructureError(f"{self.name} requires a dedicated adapter")


@dataclass(frozen=True)
class TelegramSourceAdapter:
    name: str = "telegram"
    source_type: str = "telegram"
    status: str = "BLOCKED"

    def fetch(self, url: str | None = None) -> list[dict]:
        raise SourceBlockedError("Telegram channel ingestion requires MTProto credentials (TELEGRAM_API_ID and TELEGRAM_API_HASH)")


def clean_description(value: object) -> str:
    raw = html.unescape(str(value or ""))
    try:
        from bs4 import BeautifulSoup
        text = BeautifulSoup(raw, "html.parser").get_text("\n")
    except ImportError:
        text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def parse_published(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _required(item: dict, keys: tuple[str, ...]) -> object:
    for key in keys:
        if item.get(key):
            return item[key]
    raise UnsupportedStructureError(f"Missing required field: {'/'.join(keys)}")


def normalize_greenhouse(item: dict, board: str) -> dict:
    job_id = _required(item, ("id",))
    title = _required(item, ("title",))
    url = _required(item, ("absolute_url", "url"))
    location = item.get("location")
    return {"source": "greenhouse", "external_id": str(job_id), "source_url": str(url), "title": str(title), "company": item.get("company_name") or board, "location": location.get("name") if isinstance(location, dict) else location, "salary_text": None, "description": clean_description(item.get("content")), "published_at": parse_published(item.get("updated_at") or item.get("created_at")), "raw_json": item}


def normalize_lever(item: dict, company: str) -> dict:
    job_id = _required(item, ("id", "leverId"))
    title = _required(item, ("text", "title"))
    url = _required(item, ("hostedUrl", "applyUrl", "url"))
    categories = item.get("categories") or {}
    location = categories.get("location") if isinstance(categories, dict) else None
    description = item.get("descriptionPlain") or item.get("description") or item.get("openingPlain") or ""
    return {"source": "lever", "external_id": str(job_id), "source_url": str(url), "title": str(title), "company": item.get("company") or company, "location": location, "salary_text": None, "description": clean_description(description), "published_at": parse_published(item.get("createdAt") or item.get("publishedAt")), "raw_json": item}


def normalize_ashby(item: dict, board: str) -> dict:
    job_id = _required(item, ("jobId", "id"))
    title = _required(item, ("title",))
    url = _required(item, ("jobUrl", "applyUrl", "url"))
    location = item.get("location")
    if isinstance(location, dict):
        location = location.get("name") or location.get("location")
    return {"source": "ashby", "external_id": str(job_id), "source_url": str(url), "title": str(title), "company": item.get("companyName") or board, "location": location, "salary_text": item.get("compensationTierSummary") or item.get("salary"), "description": clean_description(item.get("descriptionHtml") or item.get("description")), "published_at": parse_published(item.get("publishedAt")), "raw_json": item}


def _board_name(url: str) -> str:
    parts = [part for part in urlparse(url).path.split("/") if part]
    if not parts:
        raise UnsupportedStructureError("Missing job board name")
    return parts[0]


def _get_json(url: str) -> object:
    import httpx
    with httpx.Client(timeout=25, follow_redirects=True) as client:
        response = client.get(url, headers={"Accept": "application/json", "User-Agent": "ApplyOn/1.0"})
        response.raise_for_status()
        return response.json()


@dataclass(frozen=True)
class GreenhouseAdapter:
    name: str = "greenhouse"
    source_type: str = "greenhouse"

    def fetch(self, url: str | None = None) -> list[dict]:
        board = _board_name(url or "")
        payload = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise UnsupportedStructureError("Greenhouse jobs payload is invalid")
        return [normalize_greenhouse(item, board) for item in payload["jobs"] if isinstance(item, dict)]


@dataclass(frozen=True)
class LeverAdapter:
    name: str = "lever"
    source_type: str = "lever"

    def fetch(self, url: str | None = None) -> list[dict]:
        company = _board_name(url or "")
        payload = _get_json(f"https://api.lever.co/v0/postings/{company}?mode=json")
        if not isinstance(payload, list):
            raise UnsupportedStructureError("Lever postings payload is invalid")
        return [normalize_lever(item, company) for item in payload if isinstance(item, dict)]


@dataclass(frozen=True)
class AshbyAdapter:
    name: str = "ashby"
    source_type: str = "ashby"

    def fetch(self, url: str | None = None) -> list[dict]:
        board = _board_name(url or "")
        payload = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise UnsupportedStructureError("Ashby jobs payload is invalid")
        return [normalize_ashby(item, board) for item in payload["jobs"] if isinstance(item, dict)]


def normalize_workable(item: dict, board: str) -> dict:
    job_id = _required(item, ("id", "shortcode"))
    title = _required(item, ("title",))
    shortcode = item.get("shortcode") or job_id
    url = item.get("url") or f"https://apply.workable.com/{board}/j/{shortcode}/"
    location = item.get("location")
    if isinstance(location, dict):
        location = location.get("location_str") or ", ".join(str(location.get(key)) for key in ("city", "region", "country") if location.get(key))
    salary = item.get("salary") or item.get("salaryDescription")
    if isinstance(salary, dict):
        salary = salary.get("display") or salary.get("description") or " - ".join(str(value) for value in salary.values() if value)
    return {"source": "workable", "external_id": str(job_id), "source_url": str(url), "title": str(title), "company": item.get("company") or item.get("account_name") or board, "location": location, "salary_text": str(salary) if salary else None, "description": clean_description(item.get("description") or item.get("descriptionPlain") or item.get("body")), "published_at": parse_published(item.get("published") or item.get("publishedAt") or item.get("created_at")), "raw_json": item}


def normalize_smartrecruiters(item: dict, company: str) -> dict:
    job_id = _required(item, ("id", "refNumber"))
    title = _required(item, ("name", "title"))
    url = item.get("ref") or f"https://jobs.smartrecruiters.com/{company}/{job_id}"
    location = item.get("location")
    if isinstance(location, dict):
        location = ", ".join(str(location.get(key)) for key in ("city", "region", "country") if location.get(key))
    job_ad = item.get("jobAd") or {}
    sections = job_ad.get("sections") if isinstance(job_ad, dict) else None
    description = item.get("description") or ""
    if isinstance(sections, dict):
        description = "\n\n".join(str(section.get("text") or section.get("description") or "") for section in sections.values() if isinstance(section, dict))
    return {"source": "smartrecruiters", "external_id": str(job_id), "source_url": str(url), "title": str(title), "company": item.get("companyName") or company, "location": location, "salary_text": item.get("salary") or item.get("salaryText"), "description": clean_description(description), "published_at": parse_published(item.get("releasedDate") or item.get("publishedAt")), "raw_json": item}


@dataclass(frozen=True)
class WorkableAdapter:
    name: str = "workable"
    source_type: str = "workable"

    def fetch(self, url: str | None = None) -> list[dict]:
        board = _board_name(url or "")
        payload = _get_json(f"https://www.workable.com/api/accounts/{board}?details=true")
        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if jobs is None and isinstance(payload, dict):
            jobs = payload.get("results")
        if not isinstance(jobs, list):
            raise UnsupportedStructureError("Workable jobs payload is invalid")
        return [normalize_workable(item, board) for item in jobs if isinstance(item, dict)]


@dataclass(frozen=True)
class SmartRecruitersAdapter:
    name: str = "smartrecruiters"
    source_type: str = "smartrecruiters"

    def fetch(self, url: str | None = None) -> list[dict]:
        company = _board_name(url or "")
        payload = _get_json(f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100")
        jobs = payload.get("content") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            raise UnsupportedStructureError("SmartRecruiters postings payload is invalid")
        return [normalize_smartrecruiters(item, company) for item in jobs if isinstance(item, dict)]


SUPPORTED_TYPES = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "telegram"}
CUSTOM_ADAPTERS: dict[str, SourceAdapter] = {"greenhouse": GreenhouseAdapter(), "lever": LeverAdapter(), "ashby": AshbyAdapter(), "workable": WorkableAdapter(), "smartrecruiters": SmartRecruitersAdapter(), "telegram": TelegramSourceAdapter()}


def detect_custom_type(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for source_type in SUPPORTED_TYPES:
        if source_type in host or source_type == "telegram" and host in {"t.me", "telegram.me", "www.telegram.me"}:
            return source_type
    return None


def adapter_for_url(url: str) -> SourceAdapter | None:
    return CUSTOM_ADAPTERS.get(detect_custom_type(url) or "")


def validate_custom_url(url: str) -> tuple[str, str | None]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return "ERROR", "URL must use http or https"
    detected_type = detect_custom_type(url)
    return ("NEEDS_ADAPTER", detected_type)


class SourceRegistry:
    def __init__(self, builtins: list[BuiltinSource]):
        self._builtins = {item.name: item for item in builtins}

    @property
    def builtin_names(self) -> list[str]:
        return list(self._builtins)

    def builtin(self, name: str) -> BuiltinSource | None:
        return self._builtins.get(name)

    def custom(self, url: str) -> SourceAdapter | None:
        return adapter_for_url(url)
