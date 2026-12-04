"""Canonical text, VAT, country, registrable domain, and IDF token normalization."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from urllib.parse import urlparse

LEGAL_SUFFIX_RE = re.compile(
    r"\b("
    r"aktiengesellschaft|gesellschaft\s+mit\s+beschr[aä]nkter\s+haftung|"
    r"gmbh|ag|se|kg|ohg|ug|mbh|kgaa|e\.?v\.?|ev|gbr|co\.?\s*kg|"
    r"s\.?a\.?s\.?u?\.?|s\.?a\.?r\.?l\.?|s\.?a\.?|s\.?n\.?c\.?|"
    r"b\.?v\.?|n\.?v\.?|v\.?o\.?f\.?|stichting|"
    r"s\.?r\.?l\.?|s\.?p\.?a\.?|s\.?c\.?a\.?r\.?l\.?|onlus|"
    r"s\.?l\.?u?\.?|s\.?a\.?u\.?|"
    r"ltd\.?|limited|plc|llp|inc\.?|incorporated|corp\.?|corporation|llc|"
    r"asbl|aisbl|vzw|ivzw|scrl|cvba|bvba|"
    r"ab|oyj|oy|aps|a/s|as|sp\.?\s*z\s*o\.?o\.?|s\.?r\.?o\.?|kft\.?|zrt\.?|nyrt\.?|d\.?o\.?o\.?|"
    r"holding|group|international"
    r")\b",
    re.IGNORECASE,
)

# High-frequency Brussels/EU institutional terms downweighted during IDF matching
BRUSSELS_STOPWORDS = frozenset(
    {
        "european",
        "europe",
        "eu",
        "association",
        "federation",
        "alliance",
        "council",
        "foundation",
        "institute",
        "institution",
        "organisation",
        "organization",
        "network",
        "platform",
        "forum",
        "union",
        "society",
        "centre",
        "center",
        "research",
        "university",
        "universitat",
        "universite",
        "universita",
        "universidad",
        "national",
        "international",
        "energy",
        "digital",
        "health",
        "climate",
        "environment",
        "industry",
        "industries",
        "business",
        "trade",
        "chamber",
        "commerce",
        "policy",
        "public",
        "affairs",
        "brussels",
        "bruxelles",
        "de",
        "la",
        "le",
        "les",
        "du",
        "des",
        "et",
        "of",
        "for",
        "the",
        "and",
        "in",
        "on",
        "to",
        "zur",
        "fur",
        "und",
        "der",
        "die",
        "das",
        "van",
        "voor",
        "del",
        "di",
        "per",
    }
)

GENERIC_DOMAINS = frozenset(
    {
        "europa.eu",
        "ec.europa.eu",
        "linkedin.com",
        "twitter.com",
        "x.com",
        "facebook.com",
        "instagram.com",
        "youtube.com",
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "icloud.com",
        "wordpress.com",
        "blogspot.com",
        "wixsite.com",
        "github.com",
        "github.io",
        "medium.com",
        "substack.com",
        "wikipedia.org",
    }
)

COUNTRY_NAME_TO_ISO2: dict[str, str] = {
    # EU-27
    "AUSTRIA": "AT",
    "BELGIUM": "BE",
    "BULGARIA": "BG",
    "CROATIA": "HR",
    "CYPRUS": "CY",
    "CZECHIA": "CZ",
    "CZECH REPUBLIC": "CZ",
    "DENMARK": "DK",
    "ESTONIA": "EE",
    "FINLAND": "FI",
    "FRANCE": "FR",
    "GERMANY": "DE",
    "GREECE": "GR",
    "EL": "GR",
    "HUNGARY": "HU",
    "IRELAND": "IE",
    "ITALY": "IT",
    "LATVIA": "LV",
    "LITHUANIA": "LT",
    "LUXEMBOURG": "LU",
    "MALTA": "MT",
    "NETHERLANDS": "NL",
    "THE NETHERLANDS": "NL",
    "POLAND": "PL",
    "PORTUGAL": "PT",
    "ROMANIA": "RO",
    "SLOVAKIA": "SK",
    "SLOVENIA": "SI",
    "SPAIN": "ES",
    "SWEDEN": "SE",
    # Non-EU Europe & EEA & Neighbourhood
    "UNITED KINGDOM": "GB",
    "UK": "GB",
    "GREAT BRITAIN": "GB",
    "SWITZERLAND": "CH",
    "NORWAY": "NO",
    "ICELAND": "IS",
    "LIECHTENSTEIN": "LI",
    "UKRAINE": "UA",
    "SERBIA": "RS",
    "ALBANIA": "AL",
    "BOSNIA AND HERZEGOVINA": "BA",
    "BOSNIA-HERZEGOVINA": "BA",
    "NORTH MACEDONIA": "MK",
    "MACEDONIA": "MK",
    "FORMER YUGOSLAV REPUBLIC OF MACEDONIA": "MK",
    "MONTENEGRO": "ME",
    "KOSOVO": "XK",
    "KOSOVO (*)": "XK",
    "KOSOVO (UNDER UNSCR 1244/99)": "XK",
    "MOLDOVA": "MD",
    "MOLDOVA, REPUBLIC OF": "MD",
    "REPUBLIC OF MOLDOVA": "MD",
    "GEORGIA": "GE",
    "ARMENIA": "AM",
    "AZERBAIJAN": "AZ",
    "BELARUS": "BY",
    "RUSSIA": "RU",
    "RUSSIA, FEDERATION OF": "RU",
    "RUSSIAN FEDERATION": "RU",
    "TURKEY": "TR",
    "TURKIYE": "TR",
    "TÜRKIYE": "TR",
    "MONACO": "MC",
    "ANDORRA": "AD",
    "SAN MARINO": "SM",
    "HOLY SEE": "VA",
    "VATICAN": "VA",
    "FAROE ISLANDS": "FO",
    "GREENLAND": "GL",
    "GIBRALTAR": "GI",
    "ISLE OF MAN": "IM",
    "JERSEY": "JE",
    "GUERNSEY": "GG",
    # Americas
    "UNITED STATES": "US",
    "UNITED STATES OF AMERICA": "US",
    "USA": "US",
    "CANADA": "CA",
    "MEXICO": "MX",
    "BRAZIL": "BR",
    "ARGENTINA": "AR",
    "COLOMBIA": "CO",
    "CHILE": "CL",
    "PERU": "PE",
    "ECUADOR": "EC",
    "BOLIVIA": "BO",
    "URUGUAY": "UY",
    "PARAGUAY": "PY",
    "VENEZUELA": "VE",
    "COSTA RICA": "CR",
    "GUATEMALA": "GT",
    "PANAMA": "PA",
    "DOMINICAN REPUBLIC": "DO",
    "EL SALVADOR": "SV",
    "HONDURAS": "HN",
    "NICARAGUA": "NI",
    "CUBA": "CU",
    "JAMAICA": "JM",
    "TRINIDAD AND TOBAGO": "TT",
    "GUYANA": "GY",
    "HAITI": "HT",
    "SAINT LUCIA": "LC",
    "BERMUDA": "BM",
    "CAYMAN ISLANDS": "KY",
    "MARTINIQUE": "MQ",
    # Africa
    "SOUTH AFRICA": "ZA",
    "KENYA": "KE",
    "EGYPT": "EG",
    "MOROCCO": "MA",
    "TUNISIA": "TN",
    "ALGERIA": "DZ",
    "LIBYA": "LY",
    "GHANA": "GH",
    "NIGERIA": "NG",
    "ETHIOPIA": "ET",
    "UGANDA": "UG",
    "TANZANIA": "TZ",
    "TANZANIA, UNITED REPUBLIC OF": "TZ",
    "SENEGAL": "SN",
    "MOZAMBIQUE": "MZ",
    "MADAGASCAR": "MG",
    "RWANDA": "RW",
    "CAMEROON": "CM",
    "BENIN": "BJ",
    "BURKINA FASO": "BF",
    "ZAMBIA": "ZM",
    "NAMIBIA": "NA",
    "ZIMBABWE": "ZW",
    "IVORY COAST": "CI",
    "COTE D'IVOIRE": "CI",
    "MALI": "ML",
    "CAPE VERDE": "CV",
    "CABO VERDE": "CV",
    "BOTSWANA": "BW",
    "MALAWI": "MW",
    "CONGO, DEMOCRATIC REPUBLIC OF": "CD",
    "CONGO (DEMOCRATIC REPUBLIC OF)": "CD",
    "DEMOCRATIC REPUBLIC OF THE CONGO": "CD",
    "CONGO": "CG",
    "NIGER": "NE",
    "TOGO": "TG",
    "GUINEA": "GN",
    "LIBERIA": "LR",
    "SIERRA LEONE": "SL",
    "SOMALIA": "SO",
    "SUDAN": "SD",
    "SOUTH SUDAN": "SS",
    "ANGOLA": "AO",
    "MAURITIUS": "MU",
    "SEYCHELLES": "SC",
    "REUNION": "RE",
    # Middle East & Central Asia
    "ISRAEL": "IL",
    "PALESTINE": "PS",
    "PALESTINE (*)": "PS",
    "PALESTINIAN TERRITORY, OCCUPIED": "PS",
    "JORDAN": "JO",
    "LEBANON": "LB",
    "SAUDI ARABIA": "SA",
    "UNITED ARAB EMIRATES": "AE",
    "QATAR": "QA",
    "KUWAIT": "KW",
    "OMAN": "OM",
    "BAHRAIN": "BH",
    "IRAQ": "IQ",
    "IRAN": "IR",
    "IRAN, ISLAMIC REPUBLIC OF": "IR",
    "SYRIA": "SY",
    "SYRIAN ARAB REPUBLIC": "SY",
    "YEMEN": "YE",
    "KAZAKHSTAN": "KZ",
    "UZBEKISTAN": "UZ",
    "KYRGYZSTAN": "KG",
    "TAJIKISTAN": "TJ",
    "TURKMENISTAN": "TM",
    # Asia-Pacific
    "JAPAN": "JP",
    "CHINA": "CN",
    "SOUTH KOREA": "KR",
    "KOREA, REPUBLIC OF": "KR",
    "REPUBLIC OF KOREA": "KR",
    "TAIWAN": "TW",
    "TAIWAN, PROVINCE OF CHINA": "TW",
    "HONG KONG": "HK",
    "MACAO": "MO",
    "MACAU": "MO",
    "INDIA": "IN",
    "SINGAPORE": "SG",
    "AUSTRALIA": "AU",
    "NEW ZEALAND": "NZ",
    "THAILAND": "TH",
    "VIETNAM": "VN",
    "VIET NAM": "VN",
    "INDONESIA": "ID",
    "MALAYSIA": "MY",
    "PHILIPPINES": "PH",
    "PAKISTAN": "PK",
    "BANGLADESH": "BD",
    "SRI LANKA": "LK",
    "NEPAL": "NP",
    "CAMBODIA": "KH",
    "LAOS": "LA",
    "LAOS, PEOPLE'S DEMOCRATIC REPUBLIC": "LA",
    "LAO PEOPLE'S DEMOCRATIC REPUBLIC": "LA",
    "MYANMAR": "MM",
    "MONGOLIA": "MN",
    "PAPUA NEW GUINEA": "PG",
    "NEW CALEDONIA": "NC",
    "MARSHALL ISLANDS": "MH",
}

MULTI_PART_TLDS = frozenset({"co", "org", "ac", "gov", "com", "net", "edu", "asso", "gob", "gv"})


def fold_ascii(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def split_bilingual_name(name: str) -> list[str]:
    """FTS separates bilingual beneficiary names with '*' (e.g. 'FR NAME*EN NAME')."""
    if not name:
        return []
    parts = [p.strip() for p in name.split("*") if p.strip()]
    return parts if parts else [name.strip()]


_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_WS_RE = re.compile(r"\s+")
_NON_VAT_RE = re.compile(r"[^A-Z0-9]")


def normalize_name(name: str, strip_legal: bool = True) -> str:
    if not name:
        return ""
    s = fold_ascii(name).lower().strip()
    s = s.replace("&", " and ")
    if strip_legal:
        s = LEGAL_SUFFIX_RE.sub(" ", s)
    s = _NON_ALNUM_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def normalize_vat(vat: str | None) -> str:
    if not vat:
        return ""
    v = _NON_VAT_RE.sub("", str(vat).upper().strip())
    if len(v) < 6 or v in {"NOTAPPLICABLE", "NONE", "UNKNOWN"} or set(v) == {"0"}:
        return ""
    # Normalize Greek EL prefix -> GR? Keep standard EU VAT prefix (EL is official EU VAT code for Greece)
    return v


def normalize_country(country: str | None) -> str:
    if not country:
        return ""
    c = fold_ascii(str(country)).upper().strip()
    if c == "EL":
        return "GR"
    if c == "UK":
        return "GB"
    if len(c) == 2 and c.isalpha():
        return c
    return COUNTRY_NAME_TO_ISO2.get(c, "")


def extract_registrable_domain(url: str | None) -> str:
    if not url:
        return ""
    raw = str(url).strip().lower()
    if not raw or raw in {"-", "n/a", "none", "http://", "https://"}:
        return ""
    if " " in raw:
        raw = raw.split()[0]
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = (urlparse(raw).hostname or "").strip(".")
    except Exception:
        return ""
    if not host or "." not in host:
        return ""
    if host.startswith("www."):
        host = host[4:]
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return ""
    if len(parts) >= 3 and parts[-2] in MULTI_PART_TLDS and len(parts[-1]) == 2:
        dom = ".".join(parts[-3:])
    else:
        dom = ".".join(parts[-2:])
    if dom in GENERIC_DOMAINS:
        return ""
    return dom


def tokenize_name(norm_name: str) -> list[str]:
    return [t for t in norm_name.split() if len(t) >= 2]


class TokenIdfScorer:
    """Computes IDF-weighted cosine/overlap similarity so generic Brussels words don't cause false positives."""

    def __init__(self, corpus_norm_names: list[str]) -> None:
        doc_freq: Counter[str] = Counter()
        total_docs = max(len(corpus_norm_names), 1)
        for nm in corpus_norm_names:
            for tok in set(tokenize_name(nm)):
                doc_freq[tok] += 1
        self.total_docs = total_docs
        self.doc_freq = doc_freq
        self._idf_cache: dict[str, float] = {}

    def token_weight(self, token: str) -> float:
        cached = self._idf_cache.get(token)
        if cached is not None:
            return cached
        df = self.doc_freq.get(token, 1)
        idf = math.log((self.total_docs + 1.0) / (df + 1.0)) + 1.0
        if token in BRUSSELS_STOPWORDS:
            idf *= 0.22
        self._idf_cache[token] = idf
        return idf

    def weighted_jaccard(self, norm_a: str, norm_b: str) -> float:
        toks_a = set(tokenize_name(norm_a))
        toks_b = set(tokenize_name(norm_b))
        if not toks_a or not toks_b:
            return 0.0
        inter = toks_a & toks_b
        if not inter:
            return 0.0
        union = toks_a | toks_b
        w_inter = sum(self.token_weight(t) for t in inter)
        w_union = sum(self.token_weight(t) for t in union)
        return w_inter / w_union if w_union > 0 else 0.0

    def distinctive_tokens(self, norm_name: str) -> list[str]:
        toks = [t for t in set(tokenize_name(norm_name)) if t not in BRUSSELS_STOPWORDS and len(t) >= 3]
        toks.sort(key=lambda t: (-self.token_weight(t), t))
        return toks
