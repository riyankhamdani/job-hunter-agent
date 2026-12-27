from datetime import datetime, timezone
import hashlib
import html
import json
import os
import re
import sys
import time
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from google import genai
from google.genai import types
import requests

# Paksa output print() langsung muncul baris demi baris di log GitHub Actions
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

# ==============================================================================
# ENVIRONMENT CREDENTIALS
# ==============================================================================
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEEN_URLS_FILE = os.path.join(BASE_DIR, "seen_urls.json")
MAX_SEEN_URLS = 2000
MAX_JOBS_PER_CATEGORY = 3

EXCLUDED_DOMAINS = [
    "reddit.com",
    "instagram.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "jaabz.com",
    "bookdomits.com",
    "ziprecruiter.com",
    "seek.com",
    "roberthalf.com",
    "youtube.com",
    "tiktok.com",
    "teamblind.com",
    "newsnowgh.com",
    "jooble.org",
    "jobgether",
]

# Case-sensitive — hanya dicek di title + structured location (BUKAN footer halaman)
US_STATE_PATTERN = re.compile(
    r",\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b"
)

# Cegah kode ISO negara (ID=Indonesia, CA=Canada, DE=Germany, CO=Colombia, IN=India) dianggap state AS
STATE_COUNTRY_GUARD = {
    "ID": r"\b(indonesia|jakarta|bali|bandung|surabaya|yogyakarta)\b",
    "CA": r"\b(canada|toronto|vancouver|montreal|ottawa|calgary)\b",
    "DE": r"\b(germany|deutschland|berlin|munich|hamburg|frankfurt)\b",
    "CO": r"\b(colombia|bogota|medellin)\b",
    "IN": r"\b(india|bangalore|bengaluru|mumbai|delhi|hyderabad|pune)\b",
}

US_REMOTE_PATTERNS = [
    "us only",
    "u.s. only",
    "united states only",
    "us-based",
    "u.s.-based",
    "remote - us",
    "remote (us)",
    "remote, us",
    "us remote",
    "u.s. remote",
    "must be located in the us",
    "must reside in the us",
    "authorized to work in the united states",
    "authorized to work in the u.s.",
    "north america only",
    "americas only",
]

DISQUALIFIED_KEYWORDS_GLOBAL = US_REMOTE_PATTERNS + [
    "us citizenship",
    "green card",
    "security clearance",
    "secret clearance",
    "ts/sci",
    "itar",
    "w2 only",
    "no c2c",
    "uk only",
    "eu only",
    "europe only",
    "canada only",
    "latam only",
    "emea only",
]

# Abaikan istilah teknis ("hybrid cloud", "hybrid infrastructure") & negasi ("not hybrid", "no onsite")
HYBRID_WORK_REGEX = re.compile(
    r"(?<!not\s)(?<!no\s)(?<!non-)(?<!non\s)\bhybrid\b"
    r"(?!\s*[-/]?\s*(?:cloud|multi[\s-]?cloud|infra(?:structure)?|environment|deployment|"
    r"architecture|workload|it|platform|network|data|storage|security|search|"
    r"approach|ai|rag|kubernetes|k8s|openshift|vmware))",
    re.IGNORECASE,
)

ONSITE_WORK_REGEX = re.compile(
    r"(?<!not\s)(?<!no\s)(?<!non-)(?<!non\s)(?<!zero\s)(?<!never\s)(?<!optional\s)(?<!annual\s)(?<!team\s)(?<!company\s)"
    r"\bon[\s-]?site\b"
    r"(?!\s+(?:retreat|gathering|meetup|offsite|visit|visits|event|events|summit|week))",
    re.IGNORECASE,
)

DISQUALIFIED_KEYWORDS_SPONSOR = [
    "no sponsorship",
    "no visa sponsorship",
    "cannot sponsor",
    "unable to sponsor",
    "do not sponsor",
    "will not sponsor",
    "not eligible for sponsorship",
    "not offer sponsorship",
    "unable to provide sponsorship",
    "unable to provide visa",
    "must have existing right to work",
    "must already be authorized to work",
    "security clearance",
    "secret clearance",
    "ts/sci",
    "itar",
    "us citizenship required",
    "us citizens only",
]

WITHOUT_SPONSOR_REGEX = re.compile(r"\bwithout\s+(?:visa\s+)?sponsorship\b", re.IGNORECASE)
GLOBAL_OPEN_HINT_REGEX = re.compile(
    r"\b(worldwide|anywhere|global|apac|asia|indonesia)\b", re.IGNORECASE
)

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
JSON_LD_REGEX = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)

NON_TEXT_MODEL_KEYWORDS = (
    "embedding",
    "tts",
    "audio",
    "image",
    "live",
    "gemma",
    "aqa",
    "veo",
    "imagen",
    "learnlm",
    "robotics",
    "computer-use",
)

CANDIDATE_PROFILE = """
CANDIDATE: Muchamat Riyan Khamdani
EDUCATION: Bachelor of Applied Science in Internet Engineering Technology, Universitas Gadjah Mada (UGM)
CURRENT ROLE: Cloud Engineer at iZeno (March 2023 - Present)
- Architected & administered mission-critical Red Hat OpenShift & multi-cloud container environments (AWS/GCP) for tier-1 financial institutions (99.9% service availability).
- Automated end-to-end Disaster Recovery Center (DRC) provisioning using Terraform & Ansible (cut manual provisioning by 60%, strict RTO/RPO audit compliance).
- Operationalized containerized AI/LLM operational workflows on Dataiku DSS & Kubernetes/Podman (accelerated incident response by 40%), integrated securely across PostgreSQL, MySQL, and Oracle.
PREVIOUS ROLE: L2 Cloud Engineer at Datacomm Diangraha (March 2022 - Feb 2023)
- VMware vSphere, NSX-T, vCloud, Zerto failover testing, Acronis backup/restore, MikroTik routing.
TECHNICAL SKILLS:
- Linux (RHEL, Ubuntu, CentOS), AWS, Alibaba Cloud (ACA Certified), GCP, Terraform, Ansible, Docker, Podman, OpenShift, Kubernetes (GKE), Agentic AI, LLMs, Jenkins, Bamboo, Grafana, PostgreSQL, MySQL, Oracle, VMware, Zerto.
PREFERENCES: Fully Remote Worldwide (APAC/Global), OR Onsite with Global Relocation / Visa Sponsorship (Japan, UAE/GCC, Singapore, Europe, Australia, etc.).
"""


def normalize_url(raw_url: str) -> str:
    """Normalisasi URL ATS sambil tetap menjaga query gh_jid milik Greenhouse."""
    try:
        parsed = urlparse(raw_url.strip())
        path = parsed.path.rstrip("/")
        path = re.sub(r"/apply$", "", path, flags=re.IGNORECASE)
        qs = parse_qs(parsed.query)
        clean_query = urlencode({"gh_jid": qs["gh_jid"][0]}) if "gh_jid" in qs else ""
        return urlunparse((
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            clean_query,
            "",
        ))
    except Exception:
        return raw_url.strip().rstrip("/")


def is_single_job_url(url: str) -> bool:
    """Pastikan URL mengarah ke satu lowongan spesifik, bukan halaman daftar karier perusahaan."""
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        parts = [p for p in parsed.path.split("/") if p]
        qs = parse_qs(parsed.query)

        if "greenhouse.io" in host:
            if "gh_jid" in qs:
                return True
            return len(parts) >= 3 and "jobs" in [p.lower() for p in parts]
        if "lever.co" in host or "ashbyhq.com" in host or "smartrecruiters.com" in host:
            return len(parts) >= 2
        if "workable.com" in host:
            return len(parts) >= 3 and "j" in [p.lower() for p in parts]
        return len(parts) >= 2
    except Exception:
        return False


def generate_job_hash(title: str, clean_url: str) -> str:
    unique_string = f"{title.lower().strip()}|{clean_url}"
    return hashlib.sha256(unique_string.encode()).hexdigest()


def load_seen_urls() -> list[str]:
    """Memuat riwayat secara berurutan (FIFO) agar pemangkasan hanya membuang entri terlama."""
    if os.path.exists(SEEN_URLS_FILE):
        try:
            with open(SEEN_URLS_FILE, "r") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return list(dict.fromkeys(str(x) for x in data if x))
        except Exception as e:
            print(f"⚠️ Gagal membaca {SEEN_URLS_FILE}: {e}")
    return []


def save_seen_urls(seen_urls: list[str]):
    try:
        trimmed = list(dict.fromkeys(seen_urls))[-MAX_SEEN_URLS:]
        with open(SEEN_URLS_FILE, "w") as f:
            json.dump(trimmed, f, indent=2)
        print(f"💾 Berhasil menyimpan {len(trimmed)} data ke {SEEN_URLS_FILE}")
    except Exception as e:
        print(f"⚠️ Gagal menyimpan {SEEN_URLS_FILE}: {e}")


def extract_visible_text(raw_html: str) -> str:
    """Membuang script/style/tag HTML agar pengecekan status lowongan akurat."""
    no_scripts = re.sub(
        r"<(script|style|noscript)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _format_json_ld_locations(data: dict) -> str:
    locs = []
    if str(data.get("jobLocationType") or "").upper() == "TELECOMMUTE":
        locs.append("Remote")

    job_loc = data.get("jobLocation") or []
    if isinstance(job_loc, dict):
        job_loc = [job_loc]
    for loc in job_loc:
        if not isinstance(loc, dict):
            continue
        addr = loc.get("address")
        if isinstance(addr, str) and addr.strip():
            locs.append(addr.strip())
        elif isinstance(addr, dict):
            parts = []
            for key in ("addressLocality", "addressRegion", "addressCountry"):
                val = addr.get(key)
                if isinstance(val, dict):
                    val = val.get("name")
                if val:
                    parts.append(str(val).strip())
            if parts:
                locs.append(", ".join(parts))

    req_loc = data.get("applicantLocationRequirements") or []
    if isinstance(req_loc, dict):
        req_loc = [req_loc]
    for req in req_loc:
        if isinstance(req, dict) and req.get("name"):
            locs.append(str(req["name"]).strip())

    return " | ".join(dict.fromkeys(locs))


def _is_date_past(raw_date: str) -> bool:
    if not raw_date:
        return False
    try:
        s = str(raw_date).strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}", s):
            return False
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt < datetime.now(timezone.utc)
    except Exception:
        return False


def extract_json_ld_job_posting(raw_html: str) -> dict:
    """Ambil metadata terstruktur JobPosting (terutama ampuh untuk SPA seperti Ashby/Workable)."""
    for match in JSON_LD_REGEX.findall(raw_html):
        try:
            payload = json.loads(match.strip())
        except Exception:
            continue

        candidates = []
        if isinstance(payload, dict):
            if "@graph" in payload and isinstance(payload["@graph"], list):
                candidates.extend(payload["@graph"])
            else:
                candidates.append(payload)
        elif isinstance(payload, list):
            candidates.extend(payload)

        for item in candidates:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("@type") or "").lower()
            if "jobposting" in item_type:
                raw_desc = str(item.get("description") or "")
                clean_desc = extract_visible_text(html.unescape(raw_desc))
                org = item.get("hiringOrganization") or {}
                company = str(org.get("name") or "").strip() if isinstance(org, dict) else ""
                return {
                    "title": str(item.get("title") or "").strip(),
                    "company": company,
                    "description": clean_desc,
                    "location": _format_json_ld_locations(item),
                    "valid_through": str(item.get("validThrough") or "").strip(),
                }
    return {}


def extract_company_name(title: str, url: str) -> str:
    """Mengambil nama perusahaan dari judul lowongan atau slug URL ATS."""
    if " at " in title:
        return title.split(" at ")[-1].split("-")[0].split("|")[0].strip()
    if " - " in title:
        parts = [p.strip() for p in title.split(" - ") if p.strip()]
        if len(parts) >= 2:
            return parts[-1]
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.split("/") if p]
    if path_parts:
        return path_parts[0].replace("-", " ").title()
    return "Hiring Team"


def find_recruiter_email(snippet: str) -> str:
    """Hanya mengambil alamat email valid yang tercantum langsung di halaman lowongan ATS resmi."""
    ignored_prefixes = (
        "noreply",
        "no-reply",
        "donotreply",
        "privacy",
        "legal",
        "support",
        "example",
        "accessibility",
        "accommodation",
        "security",
        "dpo",
        "gdpr",
    )

    for match in EMAIL_REGEX.findall(snippet):
        low = match.lower()
        if not any(low.startswith(p) for p in ignored_prefixes) and not low.endswith(
            (".png", ".jpg", ".jpeg", ".svg", ".webp")
        ):
            return match

    return ""


def fetch_and_validate_job(url: str) -> tuple[str, dict]:
    """
    Status kembali:
    - "active"  : halaman valid (bisa menyertakan structured JSON-LD & teks JD)
    - "expired" : 404/410, teks closed, atau validThrough sudah lewat (aman ditandai seen)
    - "error"   : timeout / error jaringan sementara (JANGAN ditandai seen)
    """
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                " (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        start_time = time.monotonic()
        with requests.get(
            url, headers=headers, timeout=(5, 8), allow_redirects=True, stream=True
        ) as response:
            if response.status_code in (404, 410):
                return "expired", {}

            if response.status_code != 200:
                if response.status_code in (401, 403, 406) and any(
                    ats in url.lower()
                    for ats in (
                        "greenhouse.io",
                        "lever.co",
                        "ashbyhq.com",
                        "smartrecruiters.com",
                        "workable.com",
                    )
                ):
                    return "active", {}
                return "error", {}

            encoding = response.encoding or "utf-8"
            raw_chunks = []
            total_bytes = 0
            for chunk in response.iter_content(chunk_size=16384):
                if time.monotonic() - start_time > 12:
                    print(f"⏱️ Timeout total membaca halaman: {url}")
                    return "error", {}
                if chunk:
                    raw_chunks.append(chunk)
                    total_bytes += len(chunk)
                    if total_bytes >= 500_000:
                        break

            raw_html = b"".join(raw_chunks).decode(encoding, errors="replace")

        job_ld = extract_json_ld_job_posting(raw_html)
        if _is_date_past(job_ld.get("valid_through", "")):
            return "expired", {}

        visible_text = extract_visible_text(raw_html)
        visible_lower = visible_text.lower()

        expired_keywords = [
            "no longer accepting applications",
            "job has expired",
            "position has been filled",
            "this job is closed",
            "this job posting has closed",
            "this posting is no longer",
            "this role is no longer available",
            "we couldn't find that job",
            "job not found",
            "page not found",
            "404 not found",
        ]
        if any(keyword in visible_lower for keyword in expired_keywords):
            return "expired", {}

        combined_text = job_ld.get("description") or visible_text
        return "active", {
            "text": combined_text[:4500],
            "title": job_ld.get("title", ""),
            "company": job_ld.get("company", ""),
            "location": job_ld.get("location", ""),
        }
    except Exception as e:
        print(f"⚠️ Gagal mengecek URL {url}: {e}")
        return "error", {}


def _context_snippet(text: str, start: int, end: int, pad: int = 30) -> str:
    left = max(0, start - pad)
    right = min(len(text), end + pad)
    return re.sub(r"\s+", " ", text[left:right]).strip()


def is_disqualified_job(
    title: str, text_body: str, location_hint: str, category: str
) -> tuple[bool, str]:
    """Filter lokal berbasis judul + lokasi terstruktur + konteks isi; mengembalikan alasan spesifik."""
    header_raw = f"{title} | {location_hint}".strip()
    header_lower = header_raw.lower()
    combined_raw = f"{header_raw}\n{text_body}"
    combined_lower = combined_raw.lower()

    if category == "REMOTE_GLOBAL":
        # Cek kode state AS HANYA di title/location_hint (bukan alamat footer perusahaan)
        if not GLOBAL_OPEN_HINT_REGEX.search(header_raw):
            for m in US_STATE_PATTERN.finditer(header_raw):
                state_code = m.group(1)
                guard_pat = STATE_COUNTRY_GUARD.get(state_code)
                if guard_pat and re.search(guard_pat, header_lower):
                    continue
                return (
                    True,
                    f'US_STATE "{state_code}" ({_context_snippet(header_raw, m.start(), m.end())})',
                )

        for bad_kw in DISQUALIFIED_KEYWORDS_GLOBAL:
            idx = combined_lower.find(bad_kw)
            if idx != -1:
                return (
                    True,
                    f'GEO_EXCLUDE "{bad_kw}" ({_context_snippet(combined_raw, idx, idx + len(bad_kw))})',
                )

        # Cek hybrid/onsite dengan perlindungan terhadap "hybrid cloud" dan negasi ("no onsite")
        hm = HYBRID_WORK_REGEX.search(combined_raw)
        if hm:
            return (
                True,
                f'WORK_MODE "hybrid" ({_context_snippet(combined_raw, hm.start(), hm.end())})',
            )

        om = ONSITE_WORK_REGEX.search(combined_raw)
        if om:
            return (
                True,
                f'WORK_MODE "onsite" ({_context_snippet(combined_raw, om.start(), om.end())})',
            )

    elif category == "VISA_SPONSOR":
        for bad_kw in DISQUALIFIED_KEYWORDS_SPONSOR:
            idx = combined_lower.find(bad_kw)
            if idx != -1:
                return (
                    True,
                    f'NO_SPONSOR "{bad_kw}" ({_context_snippet(combined_raw, idx, idx + len(bad_kw))})',
                )

        for wm in WITHOUT_SPONSOR_REGEX.finditer(combined_raw):
            prefix = combined_raw[max(0, wm.start() - 16) : wm.start()]
            if re.search(r"with\s+or\s+$", prefix, re.IGNORECASE):
                continue
            return (
                True,
                f'NO_SPONSOR "without sponsorship" ({_context_snippet(combined_raw, wm.start(), wm.end())})',
            )

    return False, ""


def search_tavily(
    query: str,
    domains: list[str],
    seen_set: set[str],
    batch_seen: set[str],
) -> tuple[list[dict], list[str]]:
    if not TAVILY_API_KEY:
        print("⚠️ Warning: TAVILY_API_KEY tidak ditemukan.")
        return [], []

    url = "https://" + "api.tavily.com/search"
    payload = {
        "api_key": TAVILY_API_KEY,
        "query": query,
        "topic": "general",
        "days": 7,
        "max_results": 15,
        "search_depth": "advanced",
        "include_domains": domains,
    }

    stats = {
        "excluded": 0,
        "non_job_url": 0,
        "duplicate": 0,
        "expired": 0,
        "error": 0,
        "active": 0,
    }
    valid_jobs = []
    expired_urls = []

    try:
        response = requests.post(url, json=payload, timeout=(5, 20))
        if response.status_code != 200:
            print(f"⚠️ Tavily API returned status {response.status_code}: {response.text[:150]}")
            return [], []

        results = response.json().get("results", [])
        for r in results:
            link = str(r.get("url") or "").strip()
            if not link or any(bad in link.lower() for bad in EXCLUDED_DOMAINS):
                stats["excluded"] += 1
                continue

            if not is_single_job_url(link):
                stats["non_job_url"] += 1
                continue

            clean_url = normalize_url(link)
            raw_title = str(r.get("title") or "Job Posting").strip()
            job_hash = generate_job_hash(raw_title, clean_url)

            if (
                job_hash in seen_set
                or clean_url in seen_set
                or clean_url in batch_seen
            ):
                stats["duplicate"] += 1
                continue

            batch_seen.add(clean_url)
            print(f"🔍 Validating ATS page: {link}")
            status, page_meta = fetch_and_validate_job(link)

            if status == "expired":
                stats["expired"] += 1
                expired_urls.append(clean_url)
                print(f"⏩ Skipping closed/expired job (saved to seen): {link}")
                continue
            if status == "error":
                stats["error"] += 1
                print(f"⚠️ Skipping due to fetch error (will retry next run): {link}")
                continue

            stats["active"] += 1
            job_title = (
                page_meta.get("title")
                if raw_title.lower() in ("", "job posting") and page_meta.get("title")
                else raw_title
            )
            page_text = page_meta.get("text", "")
            full_context = page_text if len(page_text) > 200 else str(r.get("content") or "")
            location_hint = page_meta.get("location", "")
            company_name = page_meta.get("company") or extract_company_name(job_title, link)
            recruiter_email = find_recruiter_email(full_context)

            valid_jobs.append({
                "title": job_title,
                "company": company_name,
                "location_hint": location_hint,
                "recruiter_email": recruiter_email,
                "url": link,
                "clean_url": clean_url,
                "hash": generate_job_hash(job_title, clean_url),
                "snippet": full_context[:2500],
            })

        print(
            f"📊 Summary ({len(results)} results): "
            f"{stats['active']} active | {stats['expired']} expired | "
            f"{stats['duplicate']} duplicate | {stats['non_job_url']} non-job URL | "
            f"{stats['excluded']} excluded | {stats['error']} fetch-error"
        )
        return valid_jobs, expired_urls
    except Exception as e:
        print(f"❌ Error searching '{query[:60]}...': {e}")
        return [], []


def get_job_postings(seen_urls: list[str]) -> tuple[dict, list[str]]:
    # Pecah grup domain agar Ashby tidak memonopoli semua 15 slot hasil Tavily
    ats_group_a = ["boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co"]
    ats_group_b = ["jobs.ashbyhq.com", "jobs.smartrecruiters.com", "apply.workable.com"]

    search_configs = [
        {
            "category": "REMOTE_GLOBAL",
            "label": "GH+Lever",
            "query": (
                '(DevOps OR SRE OR "Platform Engineer" OR "Cloud Engineer" OR'
                ' "Infrastructure Engineer") remote (worldwide OR anywhere OR global'
                ' OR APAC) (Kubernetes OR Terraform OR AWS OR GCP OR OpenShift)'
            ),
            "domains": ats_group_a,
        },
        {
            "category": "REMOTE_GLOBAL",
            "label": "Ashby+SR+Workable",
            "query": (
                '(DevOps OR SRE OR "Platform Engineer" OR "Cloud Engineer" OR'
                ' "Infrastructure Engineer") remote (worldwide OR anywhere OR global'
                ' OR APAC) (Kubernetes OR Terraform OR AWS OR GCP OR OpenShift)'
            ),
            "domains": ats_group_b,
        },
        {
            "category": "VISA_SPONSOR",
            "label": "GH+Lever",
            "query": (
                '(DevOps OR SRE OR "Platform Engineer" OR "Cloud Engineer")'
                ' ("visa sponsorship" OR "relocation package" OR "relocation'
                ' support" OR "relocation assistance") (Kubernetes OR Terraform OR'
                ' AWS OR GCP)'
            ),
            "domains": ats_group_a,
        },
        {
            "category": "VISA_SPONSOR",
            "label": "Ashby+SR+Workable",
            "query": (
                '(DevOps OR SRE OR "Platform Engineer" OR "Cloud Engineer")'
                ' ("visa sponsorship" OR "relocation package" OR "relocation'
                ' support" OR "relocation assistance") (Kubernetes OR Terraform OR'
                ' AWS OR GCP)'
            ),
            "domains": ats_group_b,
        },
    ]

    seen_set = set(seen_urls)
    batch_seen = set()
    stale_urls = []
    job_data = {"REMOTE_GLOBAL": [], "VISA_SPONSOR": []}

    print("🔎 Searching direct ATS links (split domains + diagnostics)...")

    for cfg in search_configs:
        cat = cfg["category"]
        print(f"📂 Kategori: {cat} [{cfg['label']}]")
        results, expired = search_tavily(cfg["query"], cfg["domains"], seen_set, batch_seen)
        stale_urls.extend(expired)

        for item in results:
            disqualified, reason = is_disqualified_job(
                item["title"],
                item["snippet"],
                item.get("location_hint", ""),
                cat,
            )
            if disqualified:
                print(f"🚫 Eliminated: {item['title']} | reason: {reason}")
                stale_urls.append(item["clean_url"])
                continue

            if not any(existing["hash"] == item["hash"] for existing in job_data[cat]):
                job_data[cat].append(item)

    for cat in ("REMOTE_GLOBAL", "VISA_SPONSOR"):
        total_pass = len(job_data[cat])
        if total_pass > MAX_JOBS_PER_CATEGORY:
            print(
                f"ℹ️ {cat}: {total_pass} lolos filter, menampilkan top {MAX_JOBS_PER_CATEGORY} "
                f"(sisanya dicoba di run berikutnya)."
            )
        job_data[cat] = job_data[cat][:MAX_JOBS_PER_CATEGORY]

    return job_data, list(dict.fromkeys(stale_urls))


def format_jobs_raw_fallback(job_data: dict) -> str:
    lines = [
        "💼 <b>DAILY JOB HUNTER DIGEST (RAW FALLBACK)</b> 💼",
        "====================================",
        "⚠️ <i>Catatan: AI formatter sedang cooldown, menampilkan tautan langsung.</i>\n",
    ]

    lines.append("🌐 <b>LOWONGAN REMOTE GLOBAL (TAP-TO-APPLY)</b>")
    if job_data.get("REMOTE_GLOBAL"):
        for j in job_data["REMOTE_GLOBAL"]:
            email_str = (
                f"<code>{html.escape(j['recruiter_email'])}</code>"
                if j.get("recruiter_email")
                else "Tidak tersedia publik (apply via portal ATS)"
            )
            lines.append(f"🔥 <b>{html.escape(j['title'])}</b>")
            lines.append(f"📧 HR/Recruiter: {email_str}")
            lines.append(f"🔗 Apply: {html.escape(j['url'])}\n")
    else:
        lines.append("Belum ada lowongan dengan match tinggi hari ini.\n")

    lines.append("✈️ <b>LOWONGAN VISA SPONSOR / RELOKASI GLOBAL</b>")
    if job_data.get("VISA_SPONSOR"):
        for j in job_data["VISA_SPONSOR"]:
            email_str = (
                f"<code>{html.escape(j['recruiter_email'])}</code>"
                if j.get("recruiter_email")
                else "Tidak tersedia publik (apply via portal ATS)"
            )
            lines.append(f"🔥 <b>{html.escape(j['title'])}</b>")
            lines.append(f"📧 HR/Recruiter: {email_str}")
            lines.append(f"🔗 Apply: {html.escape(j['url'])}\n")
    else:
        lines.append("Belum ada lowongan dengan match tinggi hari ini.\n")

    return "\n".join(lines)


def get_candidate_models(client) -> list[str]:
    preferred = [
        "gemini-3.5-flash-lite",
        "gemini-3-flash",
    ]
    models_to_try = list(preferred)

    try:
        for m in client.models.list():
            name = m.name.replace("models/", "")
            low = name.lower()
            if (
                "gemini" in low
                and not any(bad in low for bad in NON_TEXT_MODEL_KEYWORDS)
                and "2.5-flash" not in low
                and name not in models_to_try
            ):
                models_to_try.append(name)
    except Exception:
        pass

    return models_to_try


def summarize_with_gemini(job_data: dict, retries: int = 2) -> str | None:
    if not job_data["REMOTE_GLOBAL"] and not job_data["VISA_SPONSOR"]:
        print("ℹ️ Tidak ada lowongan baru yang lolos seleksi hari ini.")
        return None

    if not GEMINI_API_KEY:
        print("⚠️ Warning: GEMINI_API_KEY tidak dikonfigurasi. Menggunakan raw fallback.")
        return format_jobs_raw_fallback(job_data)

    print("🤖 AI formatting direct job apply links with Gemini...")
    client = genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=30000),
    )

    clean_input = {
        cat: [
            {
                "title": j["title"],
                "company": j["company"],
                "location_hint": j.get("location_hint", ""),
                "recruiter_email": j["recruiter_email"],
                "snippet": j["snippet"],
                "url": j["url"],
            }
            for j in job_data[cat]
        ]
        for cat in ["REMOTE_GLOBAL", "VISA_SPONSOR"]
    }

    prompt = f"""
You are an Executive Career Agent for Muchamat Riyan Khamdani.
Filter and synthesize these ATS job postings into an actionable Telegram card in Bahasa Indonesia.

CANDIDATE MASTER PROFILE:
{CANDIDATE_PROFILE}

FILTERED JOB DATA:
{json.dumps(clean_input, indent=2)}

STRICT INSTRUCTIONS:
1. Divide into 2 sections:
  - 🌐 <b>LOWONGAN REMOTE GLOBAL (TAP-TO-APPLY)</b>
  - ✈️ <b>LOWONGAN VISA SPONSOR / RELOKASI GLOBAL</b>
2. STRICT ELIMINATION:
  - Discard roles requiring US/EU citizenship, US-only remote, or local-only attendance without visa sponsorship.
  - Discard roles with < 75% match against Riyan's profile.
3. FOR EACH VALID ROLE:
  - Header: 🔥 <b>[Match Score]% MATCH — [Judul Posisi - Perusahaan]</b>
  - 📍 Lokasi & 💰 Estimasi Gaji wajar.
  - 📧 HR/Recruiter Email: If `recruiter_email` is non-empty in data, output `<code>[recruiter_email]</code>` so Riyan can 1-tap copy it. If empty, write `Tidak tersedia publik (apply via portal ATS)`.
  - 📋 <i>Draf Email / Jawaban Form ("Why Us?"):</i>
     Generate a 2-3 SENTENCE punchy, high-impact pitch in English linking Riyan's tier-1 banking OpenShift/K8s resilience (99.9% uptime) and Terraform/Ansible DRC automation (60% faster provisioning) to the target company's mission.
     ENCLOSE THIS PITCH STRICTLY INSIDE <code>...</code> TAGS so Riyan can tap to copy it in 1 second on Telegram mobile.
  - 🔗 Apply: EXACT URL FROM DATA (Do not truncate or alter).
4. If a section has no qualifying jobs, write: "Belum ada lowongan dengan match tinggi hari ini."
5. OUTPUT FORMAT MUST USE VALID TELEGRAM HTML ONLY (<b>, <i>, <code>). DO NOT USE MARKDOWN (** or ```). Escape any < or > inside normal text.

OUTPUT FORMAT TEMPLATE:
💼 <b>DAILY JOB HUNTER DIGEST (ZERO-FRICTION)</b> 💼
====================================

🌐 <b>LOWONGAN REMOTE GLOBAL (TAP-TO-APPLY)</b>
- 🔥 <b>[Match Score]% MATCH — [Judul Posisi - Perusahaan]</b>
  📍 [Lokasi] | 💰 Est. Gaji: [Rentang Gaji]
  📧 HR/Recruiter: [<code>email</code> atau Tidak tersedia publik (apply via portal ATS)]
  📋 <i>Draf Email / Jawaban Form ("Why Us?"):</i>
  <code>[2-3 sentence high-impact pitch]</code>
  🔗 Apply: [URL]

✈️ <b>LOWONGAN VISA SPONSOR / RELOKASI GLOBAL</b>
- 🔥 <b>[Match Score]% MATCH — [Judul Posisi - Perusahaan]</b>
  📍 [Lokasi] | 💰 Est. Gaji: [Rentang Gaji]
  📧 HR/Recruiter: [<code>email</code> atau Tidak tersedia publik (apply via portal ATS)]
  📋 <i>Draf Email / Jawaban Form ("Why Us?"):</i>
  <code>[2-3 sentence high-impact pitch]</code>
  🔗 Apply: [URL]
"""

    models_to_try = get_candidate_models(client)

    for model_name in models_to_try:
        print(f"🔄 Mencoba model: {model_name}...")
        for attempt in range(1, retries + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                )
                if response and response.text:
                    return response.text
            except Exception as e:
                err_msg = str(e)
                print(f"⚠️ [{model_name}] attempt {attempt} failed: {err_msg[:200]}")

                if any(
                    k in err_msg.lower()
                    for k in ["404", "not_found", "no longer available", "deprecated"]
                ):
                    break
                elif "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                    time.sleep(6 * attempt)
                elif "503" in err_msg or "UNAVAILABLE" in err_msg:
                    time.sleep(4 * attempt)
                else:
                    time.sleep(2 * attempt)

    print("⚠️ Semua model AI gagal/padat. Mengaktifkan raw text fallback...")
    return format_jobs_raw_fallback(job_data)


def split_telegram_chunks(message: str, max_len: int = 3800) -> list[str]:
    """Memecah pesan panjang di batas paragraf (\n\n) agar tag <code> tidak terpotong."""
    chunks = []
    current = ""
    for block in re.split(r"(\n\n+)", message):
        if len(current) + len(block) > max_len:
            if current.strip():
                chunks.append(current.strip())
            if len(block) > max_len:
                sub = ""
                for line in block.splitlines(keepends=True):
                    if len(sub) + len(line) > max_len:
                        if sub.strip():
                            chunks.append(sub.strip())
                        sub = line
                    else:
                        sub += line
                current = sub
            else:
                current = block
        else:
            current += block
    if current.strip():
        chunks.append(current.strip())
    return chunks


def send_telegram(message: str, retries: int = 2) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Error: TELEGRAM_BOT_TOKEN atau TELEGRAM_CHAT_ID tidak ditemukan.")
        return False

    raw_token = TELEGRAM_BOT_TOKEN.strip()
    match = re.search(r"(\d+:[A-Za-z0-9_-]+)", raw_token)
    token = match.group(1) if match else raw_token
    chat_id = TELEGRAM_CHAT_ID.strip()
    url = "https://" + f"api.telegram.org/bot{token}/sendMessage"
    chunks = split_telegram_chunks(message)

    all_sent = True
    for chunk in chunks:
        sent = False
        for attempt in range(1, retries + 1):
            payload = {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            try:
                res = requests.post(url, json=payload, timeout=(10, 25))
                if res.status_code != 200:
                    payload.pop("parse_mode", None)
                    payload["text"] = html.unescape(re.sub(r"<[^>]+>", "", chunk))[:4000]
                    res = requests.post(url, json=payload, timeout=(10, 25))
                if res.status_code == 200:
                    sent = True
                    break
                print(f"❌ Telegram API error ({res.status_code}): {res.text[:200]}")
            except Exception as e:
                print(f"⚠️ Telegram attempt {attempt} gagal: {e}")
                time.sleep(3)

        if not sent:
            all_sent = False

    return all_sent


def main():
    print("🚀 Starting Job Hunter Agent...")
    seen_urls = load_seen_urls()
    seen_set = set(seen_urls)
    job_data, stale_urls = get_job_postings(seen_urls)

    # Simpan URL expired/disqualified segera agar tidak dicek ulang tiap hari
    new_stale = [u for u in stale_urls if u not in seen_set]
    if new_stale:
        seen_urls.extend(new_stale)
        seen_set.update(new_stale)
        save_seen_urls(seen_urls)

    if not job_data["REMOTE_GLOBAL"] and not job_data["VISA_SPONSOR"]:
        print("ℹ️ Tidak ada lowongan baru hari ini. Selesai.")
        return

    summary = summarize_with_gemini(job_data)
    if summary:
        if send_telegram(summary):
            print("✅ Notifikasi Telegram berhasil dikirim.")
            for cat in ("REMOTE_GLOBAL", "VISA_SPONSOR"):
                for item in job_data[cat]:
                    for key in (item["hash"], item["clean_url"]):
                        if key not in seen_set:
                            seen_urls.append(key)
                            seen_set.add(key)
            save_seen_urls(seen_urls)
        else:
            print("⚠️ Pengiriman Telegram gagal; URL pemenang tidak ditandai seen agar dicoba ulang.")
    else:
        print("⚠️ Gagal memproses lowongan.")


if __name__ == "__main__":
    main()
