"""Read-only connectors for fixed official scholarship source pages.

Only source IDs from SOURCE_REGISTRY can be fetched. The connectors do not use
credentials, follow external redirects, or construct application URLs.
"""

from dataclasses import dataclass
from datetime import datetime
import re
import unicodedata
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup


NSP_URL = "https://scholarships.gov.in/All-Scholarships"
KARNATAKA_SSP_URL = "https://ssp.karnataka.gov.in/"
MAX_HTML_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 3
REQUEST_TIMEOUT = (5, 25)
USER_AGENT = "EduBridgeScholarshipCatalog/1.0 (official source index; no student data)"
OFFICIAL_LINK_HOSTS = {
    "scholarships.gov.in",
    "www.scholarships.gov.in",
    "ssp.postmatric.karnataka.gov.in",
    "ssp.karnataka.gov.in",
}


@dataclass(frozen=True)
class SourceDefinition:
    source_id: str
    name: str
    url: str
    host: str
    kind: str
    section_id: str | None = None


# SSP exposes data-scheme-id values in both matric panels. A small number of
# those IDs are reused for different pre/post-matric records, so the two
# official sections have distinct stable source IDs and retain the published ID.
SOURCE_REGISTRY = {
    "nsp": SourceDefinition(
        source_id="nsp",
        name="National Scholarship Portal",
        url=NSP_URL,
        host="scholarships.gov.in",
        kind="nsp",
    ),
    "karnataka_ssp_postmatric": SourceDefinition(
        source_id="karnataka_ssp_postmatric",
        name="Karnataka State Scholarship Portal — Post Matric",
        url=KARNATAKA_SSP_URL,
        host="ssp.karnataka.gov.in",
        kind="ssp",
        section_id="sch-post",
    ),
    "karnataka_ssp_prematric": SourceDefinition(
        source_id="karnataka_ssp_prematric",
        name="Karnataka State Scholarship Portal — Pre Matric",
        url=KARNATAKA_SSP_URL,
        host="ssp.karnataka.gov.in",
        kind="ssp",
        section_id="sch-pre",
    ),
}

_DATE_PATTERN = r"(\d{1,2}-\d{1,2}-\d{4})"
_STUDENT_DEADLINE = re.compile(
    r"Student\s+Application\s+(Open\s+till|Closed\s+on)(?:\s*\(([^)]*)\))?\s*:?\s*([^\s:]+)",
    re.IGNORECASE,
)
_SCHEME_OPEN = re.compile(
    rf"Scheme\s+Open\s+from\s*:?\s*{_DATE_PATTERN}",
    re.IGNORECASE,
)
_VERIFY_WINDOW = re.compile(
    rf"([A-Za-z /&().-]*Verification)\s*(Open\s+till|Closed\s+on)\s*:?\s*{_DATE_PATTERN}",
    re.IGNORECASE,
)


class CatalogSourceError(RuntimeError):
    """Safe source error carrying a stable category, never a response body."""

    def __init__(self, code, http_status=None):
        super().__init__(code)
        self.code = str(code)[:80]
        self.http_status = http_status


def _host_is_allowed(url, expected_host):
    try:
        parsed = urlparse(url)
        return (
            parsed.scheme == "https"
            and parsed.hostname == expected_host
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


def _fetch_html(source):
    url = source.url
    for redirect_count in range(MAX_REDIRECTS + 1):
        if not _host_is_allowed(url, source.host):
            raise CatalogSourceError("unapproved_redirect")
        try:
            response = requests.get(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml",
                },
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException as error:
            raise CatalogSourceError(type(error).__name__) from None

        try:
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location", "")
                if redirect_count >= MAX_REDIRECTS or not location:
                    raise CatalogSourceError("redirect_limit", response.status_code)
                url = urljoin(url, location)
                continue
            if response.status_code < 200 or response.status_code >= 300:
                raise CatalogSourceError("http_error", response.status_code)
            content_type = response.headers.get("Content-Type", "").casefold()
            if "html" not in content_type and content_type:
                raise CatalogSourceError("unexpected_content_type", response.status_code)
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > MAX_HTML_BYTES:
                raise CatalogSourceError("response_too_large", response.status_code)

            chunks = []
            total = 0
            for chunk in response.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_HTML_BYTES:
                    raise CatalogSourceError("response_too_large", response.status_code)
                chunks.append(chunk)
            return b"".join(chunks), response.status_code
        finally:
            response.close()
    raise CatalogSourceError("redirect_limit")


def _clean_text(value):
    return " ".join((value or "").split())


def normalize_identity_text(value):
    decomposed = unicodedata.normalize("NFKD", _clean_text(value).casefold())
    ascii_text = "".join(character for character in decomposed if not unicodedata.combining(character))
    return re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")


def _valid_catalog_text(value, limit):
    return bool(value and len(value) <= limit and not any(ord(char) < 32 for char in value))


def _official_source_link(value):
    if not value:
        return None
    try:
        validate_official_catalog_url(value)
    except ValueError:
        return None
    return value


def validate_official_catalog_url(value):
    """Return a trusted official URL or raise without following it."""
    try:
        parsed = urlparse(value or "")
        valid = (
            parsed.scheme == "https"
            and parsed.hostname in OFFICIAL_LINK_HOSTS
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError("unapproved_official_url")
    return value


def validate_application_url_for_source(source_id, value):
    source = SOURCE_REGISTRY.get(source_id)
    if source is None:
        raise ValueError("unknown_source")
    validate_official_catalog_url(value)
    parsed = urlparse(value)
    if source.kind == "nsp":
        allowed_hosts = {"scholarships.gov.in", "www.scholarships.gov.in"}
    else:
        allowed_hosts = {
            "ssp.karnataka.gov.in",
            "ssp.postmatric.karnataka.gov.in",
        }
    if parsed.hostname not in allowed_hosts:
        raise ValueError("application_url_not_on_source_portal")
    return value


def _parse_nsp_date(raw):
    try:
        return datetime.strptime(raw, "%d-%m-%Y").date().isoformat()
    except (TypeError, ValueError):
        return None


def _nsp_provider(heading):
    group = heading.find_parent("div", class_="accordion-item")
    if not group:
        return None
    label = group.select_one(".accordion-button")
    return _clean_text(label.get_text(" ", strip=True)) if label else None


def parse_nsp_html(html):
    """Parse NSP scheme rows without treating verification dates as deadlines."""
    soup = BeautifulSoup(html, "html.parser")
    candidates = []
    seen = set()

    for heading in soup.find_all("h6"):
        name = _clean_text(heading.get_text(" ", strip=True))
        row = heading.find_parent("div", class_="row")
        if not row or not _STUDENT_DEADLINE.search(row.get_text(" ", strip=True)):
            continue
        provider = _nsp_provider(heading)
        if not _valid_catalog_text(name, 240) or not _valid_catalog_text(provider, 200):
            continue

        links = {}
        for anchor in row.find_all("a", href=True):
            label = _clean_text(anchor.get_text(" ", strip=True)).casefold()
            href = _official_source_link(anchor["href"])
            if href and label in {"specifications", "specification"} and "specification" not in links:
                links["specification_url"] = href
            elif href and label == "faq" and "faq_url" not in links:
                links["faq_url"] = href

        slug = normalize_identity_text(name)
        spec_path = urlparse(links.get("specification_url", "")).path
        if spec_path:
            external_id = f"spec:{spec_path}|title:{slug}"
            identity_kind = "official_spec_path_and_title"
        else:
            external_id = f"title:{normalize_identity_text(provider)}:{slug}"
            identity_kind = "derived_title"
        if external_id in seen:
            continue
        seen.add(external_id)

        text = _clean_text(row.get_text(" ", strip=True))
        window_match = _STUDENT_DEADLINE.search(text)
        deadline_label, deadline_qualifier, raw_deadline = window_match.groups()
        deadline = _parse_nsp_date(raw_deadline)
        open_match = _SCHEME_OPEN.search(text)
        verification_windows = []
        for span in row.find_all("span"):
            match = _VERIFY_WINDOW.search(_clean_text(span.get_text(" ", strip=True)))
            if match:
                label, state, raw_date = match.groups()
                verification_windows.append({
                    "label": _clean_text(label),
                    "state": _clean_text(state),
                    "date": _parse_nsp_date(raw_date),
                })
        source_id = SOURCE_REGISTRY["nsp"].source_id
        candidates.append({
            "source_id": source_id,
            "external_scheme_id": external_id,
            "identity_kind": identity_kind,
            "name": name,
            "provider": provider,
            "source_url": NSP_URL,
            "specification_url": links.get("specification_url"),
            "faq_url": links.get("faq_url"),
            "official_url": None,
            "application_window": {
                "scheme_open_from": _parse_nsp_date(open_match.group(1)) if open_match else None,
                "student_deadline": deadline,
                "student_deadline_state": deadline_label.casefold().replace(" ", "_"),
                "student_deadline_qualifier": _clean_text(deadline_qualifier) or None,
                "student_deadline_raw": raw_deadline if not deadline else None,
            },
            "verification_windows": verification_windows,
            "parse_warnings": ["invalid_student_deadline"] if not deadline else [],
        })
    return candidates


def _ssp_department(item):
    group = item.find_parent("div", class_="ssp-acc-item")
    button = group.select_one("button.ssp-acc-btn") if group else None
    return _clean_text(button.get_text(" ", strip=True)) if button else None


def parse_ssp_html(html, source_id):
    """Parse one SSP pre/post-matric panel; no department deadline is attached."""
    source = SOURCE_REGISTRY.get(source_id)
    if not source or source.kind != "ssp":
        raise ValueError("An SSP source registry ID is required.")
    soup = BeautifulSoup(html, "html.parser")
    section = soup.find(id=source.section_id)
    if section is None:
        return []

    candidates = []
    seen = set()
    for item in section.select("li.scheme-li[data-scheme-id]"):
        external_id = _clean_text(item.get("data-scheme-id"))
        name = _clean_text(item.get_text(" ", strip=True))
        provider = _ssp_department(item)
        if not external_id.isdigit() or not _valid_catalog_text(name, 240):
            continue
        if not _valid_catalog_text(provider, 200):
            continue
        identity = (source_id, external_id)
        if identity in seen:
            continue
        seen.add(identity)
        candidates.append({
            "source_id": source_id,
            "external_scheme_id": external_id,
            "identity_kind": "official_data_scheme_id",
            "name": name,
            "provider": provider,
            "source_url": KARNATAKA_SSP_URL,
            "specification_url": None,
            "faq_url": None,
            "official_url": None,
            "application_window": {
                "scheme_open_from": None,
                "student_deadline": None,
                "student_deadline_state": None,
                "student_deadline_qualifier": None,
                "student_deadline_raw": None,
            },
            "verification_windows": [],
            "parse_warnings": [],
        })
    return candidates


def parse_source_html(source_id, html):
    source = SOURCE_REGISTRY.get(source_id)
    if not source:
        raise ValueError("Unknown scholarship source.")
    if source.kind == "nsp":
        return parse_nsp_html(html)
    return parse_ssp_html(html, source_id)


def fetch_source_candidates(source_id):
    """Fetch a registered fixed URL and return validated candidates plus status."""
    source = SOURCE_REGISTRY.get(source_id)
    if source is None:
        raise ValueError("Unknown scholarship source.")
    html, status = _fetch_html(source)
    return parse_source_html(source_id, html), status
