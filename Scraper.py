"""
Scraper.py - Salamum Bot lead hunter (no paid APIs, no API keys).

How it works
------------
1. Builds several search queries from (keyword, city, requirements).
2. Pulls organic results from free HTML search pages (DuckDuckGo HTML, Bing).
3. Visits each candidate website (+ its contact page) and extracts
   email / phone / firm name with regex + BeautifulSoup.
4. Scores every lead against the keyword phrase and requirements.
5. If the network is blocked / rate-limited and nothing was found, returns
   clearly-marked placeholder leads (source="fallback-sample") so the app
   never crashes or hangs. Placeholder emails use the reserved ".invalid"
   TLD, so they can never be delivered to a real person.

Public API
----------
    run_hunt(city, keyword, count, requirements=None, **kwargs) -> list[dict]
    hunt_with_report(...) -> {"leads": [...], "summary": str, "total_found": int}

Supported `requirements` keys (dict, or pass the same names as kwargs):
    country            str   e.g. "France", "UK", "USA"  (added to query + search region)
    industry           str   extra phrase added to the query
    language           str   "fr", "en", ... (Accept-Language + search locale)
    must_have_email    bool  drop leads that have no email
    domain_keywords    list  words that must appear in domain/title/snippet (any-match)
    max_results        int   hard cap, applied on top of `count`
    tags               list  extra words that boost the relevance score
    min_score          float 0..1 keyword relevance needed for matched_requirements (default 0.5)
    time_budget        int   total seconds allowed for the whole hunt (default 45)
    allow_fallback     bool  return placeholder leads if nothing real was found (default True)
    email_placeholder  str   value for "email" when none was found (default "")
"""

from __future__ import annotations

import base64
import html as html_lib
import logging
import random
import re
import sys
import time
import unicodedata
from typing import Any, Iterable
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("salamum.scraper")

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0 Edg/123.0 Safari/537.36",
]

DDG_URL = "https://html.duckduckgo.com/html/"
BING_URL = "https://www.bing.com/search"

# Words ignored when matching multi-word keywords (FR + EN glue words).
STOPWORDS = {
    "de", "du", "des", "la", "le", "les", "d", "l", "et", "en", "au", "aux",
    "un", "une", "the", "of", "and", "for", "in", "to", "a", "an",
}

# Directories / social / big platforms - not an individual firm's own site.
BLOCKED_DOMAINS = {
    "facebook.com", "linkedin.com", "instagram.com", "twitter.com", "x.com",
    "youtube.com", "tiktok.com", "pinterest.com", "reddit.com", "wikipedia.org",
    "pagesjaunes.fr", "yelp.com", "yelp.fr", "tripadvisor.com", "tripadvisor.fr",
    "indeed.com", "glassdoor.com", "doctolib.fr", "google.com", "bing.com",
    "duckduckgo.com", "amazon.com", "amazon.fr", "societe.com", "pappers.fr",
    "infogreffe.fr", "verif.com", "manageo.fr", "kompass.com", "mappy.com",
    "yellowpages.com", "trustpilot.com", "medium.com", "quora.com",
}

# country (lowercase) -> DuckDuckGo region code
REGION_MAP = {
    "france": "fr-fr", "fr": "fr-fr",
    "usa": "us-en", "us": "us-en", "united states": "us-en",
    "uk": "uk-en", "united kingdom": "uk-en", "england": "uk-en",
    "germany": "de-de", "spain": "es-es", "italy": "it-it",
    "canada": "ca-en", "belgium": "be-fr", "switzerland": "ch-fr",
    "morocco": "ma-fr", "pakistan": "pk-en", "uae": "xa-en",
}

JUNK_EMAIL_DOMAINS = {
    "example.com", "domain.com", "email.com", "sentry.io", "wixpress.com",
    "sentry-next.wixpress.com", "yoursite.com", "mysite.com", "test.com",
}
JUNK_EMAIL_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
PREFERRED_PREFIXES = ("contact", "info", "cabinet", "hello", "bonjour", "accueil", "office", "admin")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
OBFUSCATED_EMAIL_RE = re.compile(
    r"([\w.+\-]+)\s*[\[\(\{]\s*(?:at|arobase)\s*[\]\)\}]\s*([\w\-]+(?:\.[\w\-]+)+)", re.I
)
PHONE_PATTERNS = [
    re.compile(r"(?:\+33|0033|0)\s?[1-9](?:[\s.\-]?\d{2}){4}"),            # France
    re.compile(r"\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?(?:[\s.\-]?\d{2,4}){2,4}"),  # international
    re.compile(r"\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}"),                      # US/CA
    re.compile(r"\b0\d{3}[\s.\-]?\d{3}[\s.\-]?\d{3,4}\b"),                   # UK-ish
]
CONTACT_HINT_RE = re.compile(r"contact|nous-contacter|mentions-legales|a-propos|about", re.I)

MAX_HTML_CHARS = 1_500_000


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _as_list(value: Any) -> list[str]:
    """Accept None / str ('a, b') / list and return a clean list[str]."""
    if value is None:
        return []
    if isinstance(value, str):
        value = re.split(r"[,;\n]", value)
    if isinstance(value, dict):  # Firebase sometimes stores lists as {0: .., 1: ..}
        value = list(value.values())
    if isinstance(value, Iterable):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value).strip()]


def _as_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(float(value))))
    except (TypeError, ValueError):
        return default


def normalize_text(text: str) -> str:
    """Lowercase, strip accents, turn apostrophes/hyphens into spaces."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[’'`\-_/]", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def keyword_tokens(keyword: str) -> list[str]:
    """'cabinet d'expertise comptable' -> ['cabinet','expertise','comptable']."""
    return [t for t in normalize_text(keyword).split() if t not in STOPWORDS and len(t) > 1]


def _domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower().split(":")[0]
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def _is_blocked(domain: str) -> bool:
    return any(domain == b or domain.endswith("." + b) for b in BLOCKED_DOMAINS)


def _resolve_url(href: str) -> str:
    """Unwrap DuckDuckGo / Bing redirect links into the real target URL."""
    if not href:
        return ""
    href = html_lib.unescape(href.strip())
    if href.startswith("//"):
        href = "https:" + href
    try:
        p = urlparse(href)
        if "duckduckgo.com" in p.netloc and p.path.startswith("/l/"):
            target = parse_qs(p.query).get("uddg")
            return unquote(target[0]) if target else ""
        if "bing.com" in p.netloc and p.path.startswith("/ck/"):
            raw = (parse_qs(p.query).get("u") or [""])[0]
            if raw.startswith("a1"):
                raw = raw[2:]
                raw += "=" * (-len(raw) % 4)
                return base64.urlsafe_b64decode(raw).decode("utf-8", "ignore")
            return ""
        return href if p.scheme in ("http", "https") else ""
    except Exception:
        return ""


# --------------------------------------------------------------------------- #
# Requirements parsing
# --------------------------------------------------------------------------- #

def parse_requirements(requirements: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Merge `requirements` (dict / str / list / None) with extra kwargs into one clean dict."""
    req: dict[str, Any] = {}
    if isinstance(requirements, dict):
        req.update(requirements)
    elif isinstance(requirements, str) and requirements.strip():
        req["domain_keywords"] = requirements
    elif isinstance(requirements, (list, tuple, set)):
        req["domain_keywords"] = list(requirements)
    req.update({k: v for k, v in kwargs.items() if v is not None})

    try:
        min_score = float(req.get("min_score", 0.5))
    except (TypeError, ValueError):
        min_score = 0.5

    return {
        "country": str(req.get("country") or "").strip(),
        "industry": str(req.get("industry") or "").strip(),
        "language": str(req.get("language") or "").strip().lower(),
        "must_have_email": _as_bool(req.get("must_have_email", False)),
        "domain_keywords": _as_list(req.get("domain_keywords")),
        "tags": _as_list(req.get("tags")),
        "max_results": _as_int(req.get("max_results"), 0, 0, 500),
        "min_score": max(0.0, min(1.0, min_score)),
        "time_budget": _as_int(req.get("time_budget"), 45, 5, 300),
        "allow_fallback": _as_bool(req.get("allow_fallback", True)),
        "email_placeholder": str(req.get("email_placeholder") or ""),
    }


# --------------------------------------------------------------------------- #
# HTTP layer (never raises)
# --------------------------------------------------------------------------- #

def _make_session(language: str) -> requests.Session:
    s = requests.Session()
    lang = language or "en"
    s.headers.update({
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": f"{lang},{lang[:2]};q=0.9,en;q=0.7",
    })
    return s


def _fetch(session: requests.Session, url: str, deadline: float,
           params: dict | None = None, retries: int = 1) -> str | None:
    """GET a page and return HTML text, or None on ANY problem (403/429/timeout/etc.)."""
    for attempt in range(retries + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            return None
        session.headers["User-Agent"] = random.choice(USER_AGENTS)
        try:
            resp = session.get(url, params=params, timeout=(4, min(8, remaining)), allow_redirects=True)
        except requests.RequestException as exc:
            log.debug("fetch failed %s: %s", url, exc)
            return None
        except Exception as exc:  # noqa: BLE001 - truly never crash the bot
            log.debug("fetch crashed %s: %s", url, exc)
            return None

        if resp.status_code == 429 and attempt < retries:
            time.sleep(min(1.5 + random.random(), max(0.0, deadline - time.monotonic())))
            continue
        if resp.status_code != 200:
            log.debug("HTTP %s for %s", resp.status_code, url)
            return None
        ctype = resp.headers.get("Content-Type", "").lower()
        if ctype and "html" not in ctype and "text" not in ctype:
            return None
        try:
            return resp.text[:MAX_HTML_CHARS]
        except Exception:
            return None
    return None


def _soup(markup: str | None) -> BeautifulSoup | None:
    if not markup:
        return None
    try:
        return BeautifulSoup(markup, "html.parser")
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Search engines (free HTML pages)
# --------------------------------------------------------------------------- #

def _search_ddg(session: requests.Session, query: str, region: str, deadline: float) -> list[dict]:
    params = {"q": query}
    if region:
        params["kl"] = region
    soup = _soup(_fetch(session, DDG_URL, deadline, params=params))
    out: list[dict] = []
    if not soup:
        return out
    for block in soup.select("div.result, div.web-result"):
        a = block.select_one("a.result__a")
        if not a:
            continue
        url = _resolve_url(a.get("href", ""))
        if not url:
            continue
        snip = block.select_one(".result__snippet")
        out.append({
            "url": url,
            "title": a.get_text(" ", strip=True),
            "snippet": snip.get_text(" ", strip=True) if snip else "",
            "source": "duckduckgo",
        })
    return out


def _search_bing(session: requests.Session, query: str, language: str, deadline: float) -> list[dict]:
    params = {"q": query, "count": "30"}
    if language:
        params["setlang"] = language[:2]
    soup = _soup(_fetch(session, BING_URL, deadline, params=params))
    out: list[dict] = []
    if not soup:
        return out
    for block in soup.select("li.b_algo"):
        a = block.select_one("h2 a")
        if not a:
            continue
        url = _resolve_url(a.get("href", ""))
        if not url:
            continue
        snip = block.select_one(".b_caption p, p")
        out.append({
            "url": url,
            "title": a.get_text(" ", strip=True),
            "snippet": snip.get_text(" ", strip=True) if snip else "",
            "source": "bing",
        })
    return out


def _build_queries(keyword: str, city: str, req: dict[str, Any]) -> list[str]:
    """Several phrasings of the same intent -> more diverse candidates."""
    kw = " ".join(keyword.split())
    extra = " ".join(x for x in (req["industry"], req["country"]) if x)
    base = f'"{kw}" {city} {extra}'.strip()
    queries = [
        base,
        f"{kw} {city} {extra} contact email".strip(),
        f"{kw} {city} {extra} cabinet site officiel".strip(),
    ]
    if req["tags"]:
        queries.append(f"{kw} {city} {' '.join(req['tags'][:3])}".strip())
    seen, uniq = set(), []
    for q in queries:
        q = re.sub(r"\s+", " ", q)
        if q.lower() not in seen:
            seen.add(q.lower())
            uniq.append(q)
    return uniq


def _collect_candidates(session: requests.Session, queries: list[str], req: dict[str, Any],
                        want: int, deadline: float) -> list[dict]:
    region = REGION_MAP.get(req["country"].lower(), "")
    seen_domains: set[str] = set()
    candidates: list[dict] = []
    for q in queries:
        for engine in ("ddg", "bing"):
            if time.monotonic() >= deadline or len(candidates) >= want:
                return candidates
            try:
                results = (_search_ddg(session, q, region, deadline) if engine == "ddg"
                           else _search_bing(session, q, req["language"], deadline))
            except Exception as exc:  # noqa: BLE001
                log.debug("search error: %s", exc)
                results = []
            for r in results:
                dom = _domain(r["url"])
                if not dom or dom in seen_domains or _is_blocked(dom):
                    continue
                seen_domains.add(dom)
                candidates.append(r)
            time.sleep(random.uniform(0.3, 0.9))  # be polite, avoid rate limits
    return candidates


# --------------------------------------------------------------------------- #
# Contact extraction
# --------------------------------------------------------------------------- #

def _valid_email(email: str) -> bool:
    email = email.lower().strip(".,;:")
    if email.endswith(JUNK_EMAIL_SUFFIXES) or "@" not in email:
        return False
    local, _, dom = email.partition("@")
    if dom in JUNK_EMAIL_DOMAINS or not local or len(email) > 80:
        return False
    return not re.search(r"\.(png|jpe?g|gif|svg|webp)\b", email)


def extract_emails(soup: BeautifulSoup | None, site_domain: str) -> list[str]:
    """Return emails found on a page, best first (mailto > same-domain > generic prefixes)."""
    if soup is None:
        return []
    found: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().startswith("mailto:"):
            found.append(unquote(href[7:].split("?")[0]))
    text = soup.get_text(" ", strip=True)
    found += EMAIL_RE.findall(text)
    found += [f"{u}@{d}" for u, d in OBFUSCATED_EMAIL_RE.findall(text)]

    clean: list[str] = []
    for e in found:
        e = e.strip().strip(".,;:").lower()
        if _valid_email(e) and e not in clean:
            clean.append(e)

    def rank(e: str) -> tuple[int, int]:
        local, _, dom = e.partition("@")
        same = 0 if (site_domain and (dom == site_domain or site_domain.endswith("." + dom))) else 1
        pref = 0 if local.startswith(PREFERRED_PREFIXES) else 1
        return (same, pref)

    return sorted(clean, key=rank)


def extract_phone(soup: BeautifulSoup | None) -> str:
    if soup is None:
        return ""
    for a in soup.find_all("a", href=True):
        if a["href"].lower().startswith("tel:"):
            num = re.sub(r"[^\d+]", "", unquote(a["href"][4:]))
            if 9 <= len(re.sub(r"\D", "", num)) <= 15:
                return num
    text = soup.get_text(" ", strip=True)
    for pat in PHONE_PATTERNS:
        m = pat.search(text)
        if m:
            digits = re.sub(r"\D", "", m.group(0))
            if 9 <= len(digits) <= 15:
                return re.sub(r"\s+", " ", m.group(0)).strip()
    return ""


def _contact_links(soup: BeautifulSoup | None, base_url: str, limit: int = 2) -> list[str]:
    if soup is None:
        return []
    base_dom, out = _domain(base_url), []
    for a in soup.find_all("a", href=True):
        label = f"{a['href']} {a.get_text(' ', strip=True)}"
        if CONTACT_HINT_RE.search(label):
            full = urljoin(base_url, a["href"])
            if _domain(full) == base_dom and full not in out and full != base_url:
                out.append(full)
        if len(out) >= limit:
            break
    return out


def _firm_name(title: str, soup: BeautifulSoup | None, domain: str, tokens: list[str]) -> str:
    """Prefer og:site_name; else the title segment least like the search keyword."""
    if soup is not None:
        og = soup.find("meta", attrs={"property": "og:site_name"})
        if og and og.get("content") and 2 < len(og["content"].strip()) < 80:
            return html_lib.unescape(og["content"].strip())
    parts = [p.strip() for p in re.split(r"\s[\-|–—•·:]\s|\s\|\s", title or "") if len(p.strip()) >= 3]
    if parts:
        best = min(parts, key=lambda p: sum(t in normalize_text(p) for t in tokens))
        return best[:80]
    stem = domain.split(".")[0].replace("-", " ").title() if domain else ""
    return stem or "Unknown firm"


# --------------------------------------------------------------------------- #
# Scoring / enrichment
# --------------------------------------------------------------------------- #

def score_text(text: str, tokens: list[str], phrase: str, tags: list[str]) -> float:
    """0..1 relevance of `text` to a (possibly multi-word) keyword."""
    norm = normalize_text(text)
    if not tokens:
        return 1.0
    score = sum(t in norm for t in tokens) / len(tokens)
    if phrase and phrase in norm:
        score += 0.25
    if tags and any(normalize_text(t) in norm for t in tags):
        score += 0.1
    return min(1.0, score)


def _enrich(session: requests.Session, cand: dict, city: str, ctx: dict[str, Any],
            deadline: float) -> dict | None:
    req, tokens, phrase = ctx["req"], ctx["tokens"], ctx["phrase"]
    url, domain = cand["url"], _domain(cand["url"])

    home = _soup(_fetch(session, url, deadline, retries=0))
    emails = extract_emails(home, domain)
    phone = extract_phone(home)
    if not emails and home is not None:
        for link in _contact_links(home, url):
            sub = _soup(_fetch(session, link, deadline, retries=0))
            emails = extract_emails(sub, domain) or emails
            phone = phone or extract_phone(sub)
            if emails:
                break

    meta_desc = ""
    if home is not None:
        m = home.find("meta", attrs={"name": "description"})
        meta_desc = (m.get("content") or "") if m else ""
        body_text = home.get_text(" ", strip=True)[:3000]
    else:
        body_text = ""

    haystack = f"{cand['title']} {cand['snippet']} {meta_desc} {body_text} {domain}"
    score = score_text(haystack, tokens, phrase, req["tags"])

    email = emails[0] if emails else ""
    if req["must_have_email"] and not email:
        return None

    dk = [normalize_text(k) for k in req["domain_keywords"]]
    dk_ok = True
    if dk:
        dk_hay = normalize_text(f"{domain} {cand['title']} {cand['snippet']} {meta_desc}")
        dk_ok = any(k in dk_hay for k in dk)

    matched = score >= req["min_score"] and dk_ok and (bool(email) or not req["must_have_email"])
    return {
        "firm": _firm_name(cand["title"], home, domain, tokens),
        "city": city,
        "email": email or req["email_placeholder"],
        "phone": phone,
        "website": url,
        "source": cand["source"],
        "matched_requirements": bool(matched),
        "_score": score,
    }


def _fallback_leads(city: str, keyword: str, n: int) -> list[dict]:
    """Placeholder rows used only when the network is blocked. Emails use the
    reserved '.invalid' TLD so they can never reach a real inbox."""
    return [{
        "firm": f"Sample lead {i} - {keyword}",
        "city": city,
        "email": f"sample{i}@placeholder.invalid",
        "phone": "",
        "website": "",
        "source": "fallback-sample",
        "matched_requirements": False,
    } for i in range(1, n + 1)]


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def _hunt(city: str, keyword: str, count: int, requirements: Any, kwargs: dict) -> tuple[list[dict], dict]:
    """Core pipeline. Returns (leads, meta). Never raises."""
    city = (str(city or "").strip()) or "Paris"
    keyword = (str(keyword or "").strip()) or "Expert-comptable"
    req = parse_requirements(requirements, **kwargs)
    limit = _as_int(count, 10, 1, 200)
    if req["max_results"]:
        limit = min(limit, req["max_results"])

    deadline = time.monotonic() + req["time_budget"]
    meta = {"real": 0, "fallback": False, "candidates": 0, "error": ""}
    leads: list[dict] = []

    try:
        session = _make_session(req["language"])
        ctx = {"req": req, "tokens": keyword_tokens(keyword), "phrase": normalize_text(keyword)}
        candidates = _collect_candidates(session, _build_queries(keyword, city, req),
                                         req, want=limit * 3, deadline=deadline)
        meta["candidates"] = len(candidates)

        for cand in candidates:
            if time.monotonic() >= deadline or len(leads) >= limit * 2:
                break
            try:
                lead = _enrich(session, cand, city, ctx, deadline)
            except Exception as exc:  # noqa: BLE001
                log.debug("enrich failed for %s: %s", cand.get("url"), exc)
                continue
            if lead:
                leads.append(lead)

        # Best first: has email, matched, then relevance score.
        leads.sort(key=lambda l: (bool(l["email"]), l["matched_requirements"], l["_score"]), reverse=True)
        leads = leads[:limit]
        for l in leads:
            l.pop("_score", None)
        meta["real"] = len(leads)
    except Exception as exc:  # noqa: BLE001
        meta["error"] = str(exc)
        log.warning("hunt failed: %s", exc)

    if not leads and req["allow_fallback"]:
        leads = _fallback_leads(city, keyword, limit)
        meta["fallback"] = True
    return leads, meta


def run_hunt(city: str = "Paris", keyword: str = "Expert-comptable", count: int = 10,
             requirements: Any = None, **kwargs: Any) -> list[dict]:
    """Main entry point used by App.py. Always returns list[dict]."""
    try:
        leads, _ = _hunt(city, keyword, count, requirements, kwargs)
        return leads
    except Exception as exc:  # noqa: BLE001 - last line of defence
        log.warning("run_hunt crashed: %s", exc)
        return _fallback_leads(str(city or "Paris"), str(keyword or "lead"), _as_int(count, 10, 1, 200))


def hunt_with_report(city: str = "Paris", keyword: str = "Expert-comptable", count: int = 10,
                     requirements: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Same as run_hunt but returns {"leads", "summary", "total_found"}."""
    leads, meta = _hunt(city, keyword, count, requirements, kwargs)
    with_email = sum(1 for l in leads if l["email"] and not l["email"].endswith(".invalid"))
    matched = sum(1 for l in leads if l["matched_requirements"])
    if meta["fallback"]:
        summary = (f"No live results for '{keyword}' in {city} (sites blocked or timed out). "
                   f"Returned {len(leads)} placeholder leads - do not email them.")
    else:
        summary = (f"Found {len(leads)} leads for '{keyword}' in {city} from "
                   f"{meta['candidates']} candidate sites: {with_email} with email, "
                   f"{matched} matched requirements.")
    return {"leads": leads, "summary": summary, "total_found": len(leads)}


if __name__ == "__main__":  # quick manual test: python Scraper.py "Expert-comptable" Paris 5
    logging.basicConfig(level=logging.INFO)
    kw = sys.argv[1] if len(sys.argv) > 1 else "Expert-comptable"
    ct = sys.argv[2] if len(sys.argv) > 2 else "Paris"
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 5
    report = hunt_with_report(city=ct, keyword=kw, count=n)
    print(report["summary"])
    for row in report["leads"]:
        print(row)
