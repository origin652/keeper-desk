"""Zero-key historical primary-source & reference archive search for CoC 7e prequel worldbuilding.

Supported verified no-key public APIs (fast, no Cloudflare anti-bot wall):
- US: Internet Archive (historical newspapers, government/industry reports), EN Wikipedia & Wikisource
- Europe: UK National Archives Discovery API, EN Wikipedia & Wikisource, Internet Archive
- China: ZH Wikisource (primary historical texts/gazettes), ZH Wikipedia, OpenAlex (regional scholarly surveys)

Pure technical noise filtering only (removes classified-ad fragments, price tables, garbled OCR, and duplicate editions).
Never forces fixed topic keywords—KP chooses queries freely and may always supplement with native `search_web`.
"""

from __future__ import annotations

import html
import io
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx

_USER_AGENT = "KeeperDesk/1.0 (+https://github.com/origin652/keeper-desk)"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_AD_NOISE_RE = re.compile(
    r"\b(for\s+sale|wanted\s+to\s+buy|classified\s+ads?|real\s+estate\s+for\s+rent|"
    r"bargain\s+sale|apply\s+at\s+office|price\s+list)\b",
    re.IGNORECASE,
)


def clean_text(raw: Any, max_len: int = 280) -> str:
    if isinstance(raw, list):
        raw = " ".join(str(x) for x in raw if x)
    text = html.unescape(str(raw or ""))
    text = _HTML_TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def is_noisy_snippet(title: str, snippet: str) -> bool:
    """Pure technical noise filter: reject classified ads, price lists, empty/garbled OCR."""
    combined = f"{title} {snippet}".strip()
    if len(combined) < 12:
        return True
    if _AD_NOISE_RE.search(combined):
        return True
    # Heavy price/currency symbol density (market tables / classified ads)
    money_hits = len(re.findall(r"[$£€¥]\s*\d+", combined))
    if money_hits >= 5:
        return True
    # High symbol/gibberish ratio (bad OCR scan)
    if len(snippet) >= 40:
        good_chars = sum(1 for ch in snippet if ch.isalnum() or _CJK_RE.match(ch) or ch.isspace())
        if good_chars / max(1, len(snippet)) < 0.62:
            return True
    return False


def _norm_title(title: str) -> str:
    t = re.sub(r"[\W_]+", "", title.lower())
    return t[:64]


def reconstruct_openalex_abstract(inv_index: Any, max_len: int = 280) -> str:
    if not isinstance(inv_index, dict) or not inv_index:
        return ""
    pos_words: list[tuple[int, str]] = []
    for word, positions in inv_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and pos < 120:
                pos_words.append((pos, str(word)))
    if not pos_words:
        return ""
    pos_words.sort(key=lambda x: x[0])
    joined = " ".join(w for _, w in pos_words)
    return clean_text(joined, max_len=max_len)


def resolve_archive_proxy(history_file: Path | None = None) -> str | None:
    """Resolve optional HTTP proxy from env or Keeper Desk `runtime_config.json`."""
    for env_k in ("COC_PROXY_URL", "HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        val = os.environ.get(env_k, "").strip()
        if val:
            return val
    if history_file is not None:
        cfg_path = history_file.parent / "runtime_config.json"
        if cfg_path.exists():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                p = str(cfg.get("proxyUrl") or "").strip()
                if p:
                    return p
            except Exception:
                pass
    return None


def _make_client(proxy_url: str | None, timeout: float = 9.0) -> httpx.Client:
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "headers": {"User-Agent": _USER_AGENT},
    }
    if proxy_url:
        kwargs["proxy"] = proxy_url
    return httpx.Client(**kwargs)


def _search_mediawiki(
    client: httpx.Client,
    host: str,
    source_label: str,
    query: str,
    limit: int = 4,
) -> list[dict[str, str]]:
    resp = client.get(
        f"https://{host}/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": max(2, min(8, limit + 2)),
            "format": "json",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    items = (data.get("query") or {}).get("search") or []
    out: list[dict[str, str]] = []
    for it in items:
        title = clean_text(it.get("title"), max_len=120)
        snippet = clean_text(it.get("snippet"), max_len=260)
        if not title or is_noisy_snippet(title, snippet):
            continue
        slug = title.replace(" ", "_")
        out.append(
            {
                "source": source_label,
                "title": title,
                "date": "",
                "url": f"https://{host}/wiki/{slug}",
                "snippet": snippet,
            }
        )
        if len(out) >= limit:
            break
    return out


def _search_internet_archive(
    client: httpx.Client,
    query: str,
    year_from: int | None,
    year_to: int | None,
    limit: int = 4,
) -> list[dict[str, str]]:
    q_parts = [f"mediatype:texts", f"({query})"]
    if year_from is not None or year_to is not None:
        yf = year_from if year_from is not None else 1750
        yt = year_to if year_to is not None else 2026
        q_parts.append(f"date:[{yf}-01-01 TO {yt}-12-31]")
    resp = client.get(
        "https://archive.org/advancedsearch.php",
        params={
            "q": " AND ".join(q_parts),
            "fl[]": ["identifier", "title", "date", "description"],
            "rows": max(6, limit * 3),
            "page": 1,
            "output": "json",
        },
    )
    resp.raise_for_status()
    docs = (resp.json().get("response") or {}).get("docs") or []
    out: list[dict[str, str]] = []
    seen_titles: set[str] = set()
    for doc in docs:
        title = clean_text(doc.get("title"), max_len=120)
        if not title:
            continue
        norm = _norm_title(title)
        if norm in seen_titles:
            continue
        snippet = clean_text(doc.get("description"), max_len=260)
        if is_noisy_snippet(title, snippet):
            continue
        seen_titles.add(norm)
        raw_date = str(doc.get("date") or "")[:10]
        ident = str(doc.get("identifier") or "").strip()
        out.append(
            {
                "source": "Internet Archive",
                "title": title,
                "date": raw_date,
                "url": f"https://archive.org/details/{ident}" if ident else "",
                "snippet": snippet,
            }
        )
        if len(out) >= limit:
            break
    return out


def _search_uk_tna(
    client: httpx.Client,
    query: str,
    year_from: int | None,
    year_to: int | None,
    limit: int = 4,
) -> list[dict[str, str]]:
    params: dict[str, Any] = {
        "sps.searchQuery": query,
        "sps.resultsPageSize": max(6, limit * 2),
    }
    if year_from is not None:
        params["sps.dateFrom"] = f"{year_from}-01-01"
    if year_to is not None:
        params["sps.dateTo"] = f"{year_to}-12-31"
    resp = client.get(
        "https://discovery.nationalarchives.gov.uk/API/search/v1/records",
        params=params,
    )
    resp.raise_for_status()
    records = resp.json().get("records") or []
    out: list[dict[str, str]] = []
    for rec in records:
        title = clean_text(rec.get("title") or rec.get("citableReference"), max_len=120)
        desc = clean_text(rec.get("description"), max_len=240)
        if not title or is_noisy_snippet(title, desc):
            continue
        rec_id = str(rec.get("id") or "").strip()
        dates = clean_text(rec.get("coveringDates"), max_len=40)
        out.append(
            {
                "source": "UK National Archives",
                "title": title,
                "date": dates,
                "url": f"https://discovery.nationalarchives.gov.uk/details/r/{rec_id}" if rec_id else "",
                "snippet": desc or title,
            }
        )
        if len(out) >= limit:
            break
    return out


def _search_openalex(
    client: httpx.Client,
    query: str,
    limit: int = 4,
) -> list[dict[str, str]]:
    resp = client.get(
        "https://api.openalex.org/works",
        params={
            "search": query,
            "per-page": max(4, limit + 2),
            "select": "id,title,publication_year,abstract_inverted_index,primary_location",
        },
    )
    resp.raise_for_status()
    works = resp.json().get("results") or []
    out: list[dict[str, str]] = []
    for w in works:
        title = clean_text(w.get("title"), max_len=130)
        if not title:
            continue
        abstract = reconstruct_openalex_abstract(w.get("abstract_inverted_index"), max_len=240)
        venue = clean_text(
            ((w.get("primary_location") or {}).get("source") or {}).get("display_name"),
            max_len=60,
        )
        snippet = abstract or (f"刊载于：{venue}" if venue else title)
        if is_noisy_snippet(title, snippet):
            continue
        year = str(w.get("publication_year") or "")
        url = str((w.get("primary_location") or {}).get("landing_page_url") or w.get("id") or "")
        out.append(
            {
                "source": "OpenAlex 学术史料",
                "title": title,
                "date": year,
                "url": url,
                "snippet": snippet,
            }
        )
        if len(out) >= limit:
            break
    return out


def search_historical_archives_live(
    query: str,
    region: str = "any",
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 6,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    """Query verified no-key public historical archives concurrently with pure noise filtering."""
    clean_q = str(query or "").strip()
    if not clean_q:
        return {"query": "", "region": region, "results": [], "errors": ["query 不能为空"]}

    reg = (region or "any").strip().lower()
    if reg not in {"any", "us", "eu", "cn"}:
        reg = "any"
    if reg == "any":
        reg = "cn" if _CJK_RE.search(clean_q) else "us"

    per_src = max(2, min(5, (limit + 1) // 2))
    tasks: list[tuple[str, Any]] = []

    if reg == "cn":
        tasks = [
            ("ZH Wikisource", lambda c: _search_mediawiki(c, "zh.wikisource.org", "中文维基文库", clean_q, per_src)),
            ("ZH Wikipedia", lambda c: _search_mediawiki(c, "zh.wikipedia.org", "中文维基百科", clean_q, per_src)),
            ("OpenAlex", lambda c: _search_openalex(c, clean_q, per_src)),
        ]
    elif reg == "eu":
        tasks = [
            ("UK National Archives", lambda c: _search_uk_tna(c, clean_q, year_from, year_to, per_src)),
            ("EN Wikisource", lambda c: _search_mediawiki(c, "en.wikisource.org", "EN Wikisource", clean_q, per_src)),
            ("EN Wikipedia", lambda c: _search_mediawiki(c, "en.wikipedia.org", "EN Wikipedia", clean_q, per_src)),
            ("Internet Archive", lambda c: _search_internet_archive(c, clean_q, year_from, year_to, per_src)),
        ]
    else:  # us
        tasks = [
            ("Internet Archive", lambda c: _search_internet_archive(c, clean_q, year_from, year_to, per_src)),
            ("EN Wikisource", lambda c: _search_mediawiki(c, "en.wikisource.org", "EN Wikisource", clean_q, per_src)),
            ("EN Wikipedia", lambda c: _search_mediawiki(c, "en.wikipedia.org", "EN Wikipedia", clean_q, per_src)),
        ]

    all_items: list[dict[str, str]] = []
    errors: list[str] = []

    def _run_one(name: str, fn: Any) -> tuple[str, list[dict[str, str]], str | None]:
        try:
            with _make_client(proxy_url, timeout=9.0) as client:
                return name, fn(client), None
        except Exception as exc:
            # Retry once without proxy if proxy failed
            if proxy_url:
                try:
                    with _make_client(None, timeout=7.0) as client:
                        return name, fn(client), None
                except Exception:
                    pass
            return name, [], f"{name}: {type(exc).__name__}"

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futs = [pool.submit(_run_one, name, fn) for name, fn in tasks]
        for fut in as_completed(futs):
            _, items, err = fut.result()
            if err:
                errors.append(err)
            all_items.extend(items)

    # Deduplicate across sources by normalized title
    deduped: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in all_items:
        key = _norm_title(item.get("title", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= max(1, min(12, int(limit))):
            break

    return {
        "query": clean_q,
        "region": reg,
        "count": len(deduped),
        "results": deduped,
        "errors": errors,
        "hint": (
            "以上为已去广告/去重的一手公开史料切片；若需要补充当地气候、地形、方言、交通或更细的地方志背景，"
            "可随时自由调用原生 `search_web` 补齐。"
        ),
    }


def _extract_plot_section(
    full_text: str,
    max_len: int = 1500,
    require_plot_section: bool = False,
) -> str:
    """Prefer the Plot / Plot summary / Synopsis / 剧情 section over bibliographic intro."""
    text = str(full_text or "").strip()
    if not text:
        return ""
    m = re.search(
        r"(?:^|\n)\s*(?:Plot\s+summary|Plot|Synopsis|Storyline|Summary|剧情简介|剧情|故事梗概|內容簡介|内容简介)\s*\n+(.+)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m:
        body = m.group(1)
        # Stop before next major heading like Reception / Themes / Adaptations / See also
        stop = re.search(
            r"\n\s*(?:Reception|Themes|Analysis|Publication|Adaptations|References|See also|External links|"
            r"Critical|Legacy|Background|Characters|评价|反响|出版|改编|参考|外部链接)\b[^\n]*\n",
            body,
            flags=re.IGNORECASE,
        )
        if stop:
            body = body[: stop.start()]
        cleaned = clean_text(body, max_len=max_len)
        min_len = 260 if require_plot_section else 40
        if len(cleaned) >= min_len:
            return cleaned
    if require_plot_section:
        return ""
    return clean_text(text, max_len=max_len)


_NON_STORY_TITLE_RE = re.compile(
    r"(\blist\s+of\b|\(film\)|\(movie\)|\(tv\b|\(episode\)|\(comic|\(series\)|"
    r"\banthology\b|\bcollection\b|\bmagazine\b|列表|电影|电视剧|漫画|杂志)",
    re.IGNORECASE,
)
_STORY_LEAD_OK_RE = re.compile(
    r"(short\s+story|novella|novelette|science\s+fiction|speculative\s+fiction|weird\s+fiction|"
    r"horror\s+story|ghost\s+story|fantasy\s+story|mystery\s+story|detective\s+story|"
    r"gothic\s+story|supernatural|story\s+by|tale\s+by|novel\s+by|"
    r"科幻短篇|科幻小说|怪谈|奇幻小说|恐怖小说|悬疑小说|中篇小说|短篇小说)",
    re.IGNORECASE,
)
_STORY_LEAD_BAD_RE = re.compile(
    r"(comic\s+book|crossover\s+storyline|limited\s+series|is\s+a\s+\d{4}\s+.*film|"
    r"television\s+episode|statistical\s+hypothesis|probability\s+distribution|research\s+design|"
    r"short\s+story\s+collection|collection\s+of\s+(?:science\s+fiction|short)\s+stories|"
    r"\b(?:anthology|compilation)\s+(?:edited|of|by)\b|\bfantasy\s+anthology\b|is\s+an?\s+anthology)",
    re.IGNORECASE,
)


def _is_valid_scifi_story(title: str, full_extract: str) -> bool:
    if not title or _NON_STORY_TITLE_RE.search(title):
        return False
    lead = clean_text(full_extract, max_len=420)
    if len(lead) < 40:
        return False
    if _STORY_LEAD_BAD_RE.search(lead):
        return False
    return bool(_STORY_LEAD_OK_RE.search(lead))


def split_balanced_counts(total: int) -> tuple[int, int]:
    """Split `total` evenly across two spark pools; for odd numbers, assign the extra 1 via unbiased 50/50 coin flip."""
    n = max(1, int(total))
    half = n // 2
    if n % 2 == 0:
        return half, half
    if random.choice((True, False)):
        return half + 1, half
    return half, half + 1


_ANOMALY_BAD_RE = re.compile(
    r"(this\s+page\s+doesn'?t\s+exist|access\s+denied|joke\s+entry|"
    r"narrative\s+layer|pataphysics|swann\s+entity|meta-?narrative)",
    re.IGNORECASE,
)
_ANOMALY_ID_RE = re.compile(r"\bSCP-\d+(?:-[A-Z0-9]+)?\b", re.IGNORECASE)
_ANOMALY_ORG_RE = re.compile(
    r"\b(?:the\s+)?(?:SCP\s+)?Foundation\b|\bSite-\d+\b|\bArea-\d+\b|"
    r"\bMTF\s+[A-Za-z0-9\-]+\b|\bMobile\s+Task\s+Force\b|\bD-Class\b|\bClass-D\b|"
    r"\bO5(?:\s+Council)?\b|\b(?:amnestics?|class-[A-F]\s+amnestics?)\b",
    re.IGNORECASE,
)
_ANOMALY_REDACT_RE = re.compile(r"\[(?:REDACTED|DATA\s+EXPUNGED|EXPUNGED)\]|█{2,}", re.IGNORECASE)


def _strip_anomaly_shell(page_html: str, max_len: int = 440) -> str:
    """Extract ONLY the core phenomenon description and strip all modern containment/organization shell."""
    m_pc = re.search(r'id="page-content"([\s\S]*?)<div class="page-tags"', page_html)
    raw_block = m_pc.group(1) if m_pc else page_html
    # Remove script/style/rating bars/image caption boxes
    raw_block = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", raw_block, flags=re.I)
    raw_block = re.sub(r'<div class="page-rate-widget-box"[\s\S]*?</div>', " ", raw_block, flags=re.I)
    raw_block = re.sub(r'<div class="scp-image-block[\s\S]*?</div>\s*</div>', " ", raw_block, flags=re.I)
    text = html.unescape(_HTML_TAG_RE.sub(" ", raw_block))
    text = _WS_RE.sub(" ", text).strip()
    if len(text) < 260 or _ANOMALY_BAD_RE.search(text[:900]):
        return ""

    # Jump straight to Description: (skipping Item #, Object Class, Special Containment Procedures)
    m_desc = re.search(r"\bDescription\s*:\s*", text, re.IGNORECASE)
    if not m_desc:
        return ""
    desc = text[m_desc.end() :].strip()
    # Stop before Addendum / Incident / Experiment Log / Footnotes
    m_stop = re.search(
        r"\b(?:Addendum|Incident\s+Report|Experiment\s+Log|Interview\s+Log|Discovery\s+Log|Footnotes?)\b",
        desc,
        re.IGNORECASE,
    )
    if m_stop and m_stop.start() >= 140:
        desc = desc[: m_stop.start()].strip()

    # Strip all SCP branding, containment orgs, and redaction clutter at code layer
    desc = _ANOMALY_ID_RE.sub("该异常存在", desc)
    desc = _ANOMALY_ORG_RE.sub("调查者", desc)
    desc = _ANOMALY_REDACT_RE.sub("（不明）", desc)
    desc = _WS_RE.sub(" ", desc).strip()
    if len(desc) < 120:
        return ""
    return clean_text(desc, max_len=max_len)


_LITERATURE_SPARK_POOLS: tuple[tuple[str, int], ...] = (
    ("Science fiction short stories", 1700),
    ("Weird fiction", 1500),
    ("Fantasy short stories", 850),
    ("Ghost stories", 820),
    ("Horror short stories", 600),
    ("Mystery short stories", 300),
)


def choose_spark_pool(
    recent_spark_titles: list[str] | None = None,
    literature_prob: float = 0.75,
) -> str:
    """Choose a single spark pool for this campaign ('literature' or 'anomaly').

    Prevents same-box SCP bias by drawing the whole box from one pool per campaign:
    - If the immediately preceding campaign drew from the anomaly pool (`anom:...`),
      automatically switch to 'literature' to avoid back-to-back anomaly campaigns.
    - Otherwise sample 'literature' with probability `literature_prob` (default 75%).
    """
    recent = [str(t or "").strip().lower() for t in (recent_spark_titles or []) if str(t or "").strip()]
    if recent and any(t.startswith("anom:") for t in recent):
        return "literature"
    return "literature" if random.random() < float(literature_prob) else "anomaly"


def _fetch_anomaly_sparks(
    client: httpx.Client,
    target_n: int,
    excluded: set[str],
) -> list[dict[str, str]]:
    """Sample `target_n` random de-shelled anomaly descriptions from open CC anomaly archive (zero key)."""
    if target_n <= 0:
        return []
    results: list[dict[str, str]] = []
    tried: set[int] = set()
    max_attempts = max(8, target_n * 4)
    for _ in range(max_attempts):
        if len(results) >= target_n:
            break
        num = random.randint(2, 5999)
        if num in tried:
            continue
        tried.add(num)
        key = f"anom:{num:03d}"
        if _norm_title(key) in excluded:
            continue
        slug = f"scp-{num:03d}"
        try:
            r = client.get(f"https://scp-wiki.wikidot.com/{slug}", follow_redirects=True)
            if r.status_code != 200:
                continue
            desc = _strip_anomaly_shell(r.text, max_len=900)
            if not desc:
                continue
            results.append(
                {
                    "title": f"灵感种子 #{len(results) + 1}",
                    "internalKey": key,
                    "source": "奇思灵感盲盒",
                    "url": "",
                    "plot": desc,
                }
            )
        except Exception:
            continue
    return results


def sample_scifi_sparks_live(
    count: int = 6,
    topic_hint: str = "",
    exclude_titles: set[str] | None = None,
    proxy_url: str | None = None,
    recent_spark_titles: list[str] | None = None,
    force_pool: str | None = None,
) -> dict[str, Any]:
    """Draw `count` (1..6) inspiration sparks from a single pool per campaign (75% multi-genre literature, 25% anomaly archive).

    Single-pool selection eliminates LLM same-box bias toward ready-made anomaly descriptions,
    while omitting MediaWiki's 1,200-char `exchars` cap ensures complete literary story plots & twists.
    """
    target_n = max(1, min(6, int(count)))
    hint = str(topic_hint or "").strip()
    excluded = {_norm_title(t) for t in (exclude_titles or set()) if t}
    chosen_pool = (
        force_pool
        if force_pool in ("literature", "anomaly")
        else choose_spark_pool(recent_spark_titles=recent_spark_titles, literature_prob=0.75)
    )
    use_zh = bool(hint and _CJK_RE.search(hint))

    def _fetch_literature(p_url: str | None, want: int) -> list[dict[str, str]]:
        if want <= 0:
            return []
        if use_zh:
            # Chinese hinted search fallback
            host = "zh.wikipedia.org"
            search_q = f'deepcat:"科幻小说" {hint} -intitle:列表 -intitle:电影'
            with _make_client(p_url, timeout=10.0) as c:
                r = c.get(
                    f"https://{host}/w/api.php",
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": search_q,
                        "srlimit": 20,
                        "sroffset": random.randint(0, 20),
                        "format": "json",
                    },
                )
                r.raise_for_status()
                hits = (r.json().get("query") or {}).get("search") or []
            cand_pids = [
                int(h.get("pageid") or 0)
                for h in hits
                if int(h.get("pageid") or 0)
                and not _NON_STORY_TITLE_RE.search(str(h.get("title") or ""))
                and _norm_title(str(h.get("title") or "")) not in excluded
            ]
            random.shuffle(cand_pids)

            def _fetch_zh_one(pid: int) -> dict[str, str] | None:
                try:
                    with _make_client(p_url, timeout=8.0) as c:
                        r2 = c.get(
                            f"https://{host}/w/api.php",
                            params={
                                "action": "query",
                                "pageids": str(pid),
                                "prop": "extracts",
                                "explaintext": 1,
                                "exsectionformat": "plain",
                                "format": "json",
                            },
                        )
                        r2.raise_for_status()
                        page = next(iter(((r2.json().get("query") or {}).get("pages") or {}).values()), {})
                        title = clean_text(page.get("title") or "", max_len=120)
                        ext = str(page.get("extract") or "")
                        if not _is_valid_scifi_story(title, ext):
                            return None
                        plot = _extract_plot_section(ext, max_len=1500, require_plot_section=False)
                        if len(plot) < 100:
                            return None
                        return {
                            "title": "灵感种子",
                            "internalKey": title,
                            "source": "奇思灵感盲盒",
                            "url": "",
                            "plot": plot,
                        }
                except Exception:
                    return None

            out_zh: list[dict[str, str]] = []
            with ThreadPoolExecutor(max_workers=6) as pool:
                for item in pool.map(_fetch_zh_one, cand_pids[:16]):
                    if item:
                        out_zh.append(item)
                        if len(out_zh) >= want:
                            break
            if out_zh:
                return out_zh
            # Fall through to EN multi-genre pool if ZH yielded nothing

        # EN 6-genre literary pool with round-robin category interleaving
        host = "en.wikipedia.org"
        shuffled_pools = list(_LITERATURE_SPARK_POOLS)
        random.shuffle(shuffled_pools)
        picked_pools = shuffled_pools[: min(len(shuffled_pools), max(4, want))]
        per_cat_lists: list[list[int]] = []
        seen_pids: set[int] = set()

        def _search_cat(pool_item: tuple[str, int]) -> list[int]:
            cat, max_off = pool_item
            base_q = f'deepcat:"{cat}" -intitle:"List of"'
            q = f"{base_q} {hint}" if (hint and not use_zh) else base_q
            off = random.randint(0, 40) if (hint and not use_zh) else random.randint(0, max_off)
            try:
                with _make_client(p_url, timeout=8.0) as c:
                    r = c.get(
                        f"https://{host}/w/api.php",
                        params={
                            "action": "query",
                            "list": "search",
                            "srsearch": q,
                            "srlimit": 10,
                            "sroffset": off,
                            "format": "json",
                        },
                    )
                    r.raise_for_status()
                    hits = (r.json().get("query") or {}).get("search") or []
                    if not hits and off > 0:
                        r = c.get(
                            f"https://{host}/w/api.php",
                            params={
                                "action": "query",
                                "list": "search",
                                "srsearch": q,
                                "srlimit": 10,
                                "sroffset": 0,
                                "format": "json",
                            },
                        )
                        r.raise_for_status()
                        hits = (r.json().get("query") or {}).get("search") or []
                    pids: list[int] = []
                    for h in hits:
                        pid = int(h.get("pageid") or 0)
                        title = str(h.get("title") or "").strip()
                        if not pid or not title or _NON_STORY_TITLE_RE.search(title):
                            continue
                        if _norm_title(title) in excluded:
                            continue
                        pids.append(pid)
                    random.shuffle(pids)
                    return pids
            except Exception:
                return []

        with ThreadPoolExecutor(max_workers=len(picked_pools)) as pool:
            for pids in pool.map(_search_cat, picked_pools):
                if pids:
                    per_cat_lists.append(pids)

        # Interleave round-robin across categories so the final batch spans multiple genres
        interleaved: list[int] = []
        max_len_cat = max((len(lst) for lst in per_cat_lists), default=0)
        for idx in range(max_len_cat):
            for lst in per_cat_lists:
                if idx < len(lst) and lst[idx] not in seen_pids:
                    seen_pids.add(lst[idx])
                    interleaved.append(lst[idx])

        def _fetch_en_one(pid: int) -> dict[str, str] | None:
            try:
                with _make_client(p_url, timeout=8.0) as c:
                    # Omit `exchars`! MediaWiki hard-caps `exchars` at 1200, truncating before Plot sections.
                    r2 = c.get(
                        f"https://{host}/w/api.php",
                        params={
                            "action": "query",
                            "pageids": str(pid),
                            "prop": "extracts",
                            "explaintext": 1,
                            "exsectionformat": "plain",
                            "format": "json",
                        },
                    )
                    r2.raise_for_status()
                    pages = (r2.json().get("query") or {}).get("pages") or {}
                    page = next(iter(pages.values()), {})
                    title = clean_text(page.get("title") or "", max_len=120)
                    full_ext = str(page.get("extract") or "")
                    if not _is_valid_scifi_story(title, full_ext):
                        return None
                    plot = _extract_plot_section(full_ext, max_len=1500, require_plot_section=True)
                    if not plot:
                        return None
                    return {
                        "title": "灵感种子",
                        "internalKey": title,
                        "source": "奇思灵感盲盒",
                        "url": "",
                        "plot": plot,
                    }
            except Exception:
                return None

        results: list[dict[str, str]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for item in pool.map(_fetch_en_one, interleaved[: max(18, want * 4)]):
                if item:
                    results.append(item)
                    if len(results) >= want:
                        break
        return results

    def _run_pool(p_url: str | None, pool_name: str) -> tuple[list[dict[str, str]], list[str]]:
        errs: list[str] = []
        try:
            if pool_name == "literature":
                return _fetch_literature(p_url, target_n), errs
            with _make_client(p_url, timeout=10.0) as c:
                return _fetch_anomaly_sparks(c, target_n, excluded), errs
        except Exception as exc:
            errs.append(f"{pool_name}:{type(exc).__name__}")
            return [], errs

    sparks, errors = _run_pool(proxy_url, chosen_pool)
    actual_pool = chosen_pool
    if not sparks and proxy_url:
        sparks, errors = _run_pool(None, chosen_pool)
    # Automatic cross-pool fallback only if the chosen pool returned zero results due to network error
    if not sparks:
        fallback_pool = "anomaly" if chosen_pool == "literature" else "literature"
        fb_sparks, fb_errs = _run_pool(proxy_url, fallback_pool)
        if not fb_sparks and proxy_url:
            fb_sparks, fb_errs = _run_pool(None, fallback_pool)
        if fb_sparks:
            sparks = fb_sparks
            actual_pool = fallback_pool
        errors.extend(fb_errs)

    random.shuffle(sparks)
    # Assign uniform neutral titles (#1..#N) so KP has zero source-label bias
    for idx, item in enumerate(sparks, 1):
        item["title"] = f"灵感种子 #{idx}"
        item["source"] = "奇思灵感盲盒"

    err_msg = "; ".join(errors) if (not sparks and errors) else ""
    lit_count = len(sparks) if actual_pool == "literature" else 0
    anom_count = len(sparks) if actual_pool == "anomaly" else 0

    return {
        "allowed": True,
        "pool": actual_pool,
        "requestedCount": target_n,
        "count": len(sparks),
        "splitSummary": {
            "pool": actual_pool,
            "requestedLiterature": target_n if chosen_pool == "literature" else 0,
            "requestedScifi": target_n if chosen_pool == "literature" else 0,
            "requestedAnomaly": target_n if chosen_pool == "anomaly" else 0,
            "literature": lit_count,
            "scifi": lit_count,
            "anomaly": anom_count,
        },
        "topicHint": hint,
        "sparks": sparks,
        "error": err_msg,
        "guidance": (
            "本局奇思脑洞盲盒已抽取完毕（限 1 次）。多抽几条仅用于扩大挑选面，严禁为了“不浪费”把多条硬凑在一起。"
            "请严守「剥壳不剥核」原则：\n"
            "- **剥壳**：彻底剥去原故事的地球人名、现代收容组织、未来科技或太空外壳，绝不照搬表层皮肤；\n"
            "- **不剥核**：必须深度保留并完整转译所选种子最核心的反直觉法则、关键反转或两难困境结构，让它成为本局不可归约的超自然骨架与破案关键机制，再围绕它逆向搭建最贴合所选世界观的舞台与人间张力（绝不沦为无关紧要的背景点缀）。\n"
            "短团与标准团最多只取 1 个核心内核；仅长篇沙盒在两条内核底层逻辑天然互补时才可审慎合并最多 2 个；若均不契合请直接全部舍弃。"
        ),
    }


# =========================================================================
# Existing CoC Module File Extraction & Zero-Key Free Scenario Pool
# =========================================================================

SUPPORTED_MODULE_DOC_EXTS = {
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".pptx",
    ".md",
    ".txt",
    ".html",
    ".htm",
    ".rtf",
    ".csv",
}
SUPPORTED_MODULE_ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz"}
SUPPORTED_MODULE_EXTENSIONS = SUPPORTED_MODULE_DOC_EXTS | SUPPORTED_MODULE_ARCHIVE_EXTS
_SKIP_ASSET_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".psd", ".tif", ".tiff",
    ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".mp4", ".mov", ".avi", ".mkv", ".webm",
    ".exe", ".dll", ".bat", ".sh", ".dmg", ".app", ".ttf", ".otf", ".woff", ".woff2",
}


def _decode_zip_member_name(info: zipfile.ZipInfo) -> str:
    """Decode ZIP member filename cleanly, fixing CP437-garbled GB18030 Chinese names from Windows archives."""
    raw = info.filename
    if info.flag_bits & 0x800:
        return raw
    try:
        raw_bytes = raw.encode("cp437")
    except Exception:
        return raw
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return raw_bytes.decode(enc)
        except Exception:
            continue
    return raw


def _decode_text_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_rtf_text(data: bytes) -> str:
    raw = _decode_text_bytes(data)

    def _hex_sub(m: re.Match[str]) -> str:
        # Decode consecutive \'xx byte sequences (handles GB18030 double-byte Chinese in RTF!)
        hex_pairs = re.findall(r"\\'([0-9a-fA-F]{2})", m.group(0))
        b = bytes(int(h, 16) for h in hex_pairs)
        return _decode_text_bytes(b)

    text = re.sub(r"(?:\\'[0-9a-fA-F]{2})+", _hex_sub, raw)
    text = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) & 0xFFFF), text)
    text = re.sub(r"\\par\b|\\line\b", "\n", text)
    text = re.sub(r"\\tab\b", "\t", text)
    text = re.sub(r"\{\\\*[^{}]*\}", " ", text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = text.replace("{", "").replace("}", "")
    return text


def _extract_legacy_doc_text(file_bytes: bytes) -> str:
    """Best-effort pure-Python text extraction from legacy Word 97-2003 (.doc) binary files."""
    # Check if it's actually RTF or HTML disguised with a .doc extension (very common in CN TRPG circles!)
    head = file_bytes[:64].lstrip()
    if head.startswith(b"{\\rtf"):
        return _extract_rtf_text(file_bytes)
    if head.lower().startswith((b"<html", b"<!doctype", b"<?xml")):
        return html.unescape(_HTML_TAG_RE.sub(" ", _decode_text_bytes(file_bytes)))

    # Standard OLE2 binary .doc: extract UTF-16LE CJK/printable paragraph runs
    best_chunks: list[str] = []
    try:
        u16 = file_bytes.decode("utf-16-le", errors="ignore")
        # Keep runs containing readable CJK / Latin sentences (filtering binary noise)
        for seg in re.split(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]+", u16):
            s = seg.replace("\r", "\n").strip()
            if len(s) < 6:
                continue
            cjk = len(_CJK_RE.findall(s))
            ascii_w = len(re.findall(r"[A-Za-z0-9]{2,}", s))
            if cjk >= 3 or ascii_w >= 4:
                # Skip OLE metadata headers like Root Entry / WordDocument / Microsoft Word
                if re.match(r"^(?:Root Entry|WordDocument|1Table|0Table|SummaryInformation|CompObj|Microsoft)", s):
                    continue
                best_chunks.append(s)
    except Exception:
        pass

    joined = "\n\n".join(best_chunks)
    if len(joined) >= 120:
        return joined

    # Fallback: GB18030 runs
    gb = file_bytes.decode("gb18030", errors="ignore")
    gb_chunks = [
        seg.strip()
        for seg in re.split(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", gb)
        if len(_CJK_RE.findall(seg)) >= 4
    ]
    return "\n\n".join(gb_chunks)


def _extract_single_doc_text(file_bytes: bytes, file_name: str) -> str:
    ext = Path(str(file_name or "")).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(file_bytes))
        pages: list[str] = []
        for page in reader.pages:
            try:
                pt = page.extract_text() or ""
                if pt.strip():
                    pages.append(pt.strip())
            except Exception:
                continue
        return "\n\n".join(pages)

    if ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paras: list[str] = []
        for p in root.findall(".//w:p", ns):
            runs = [t.text for t in p.findall(".//w:t", ns) if t.text]
            line = "".join(runs).strip()
            if line:
                paras.append(line)
        return "\n\n".join(paras)

    if ext == ".doc":
        return _extract_legacy_doc_text(file_bytes)

    if ext == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        sheets_out: list[str] = []
        try:
            for sname in wb.sheetnames:
                ws = wb[sname]
                rows_txt: list[str] = []
                for row in ws.iter_rows(values_only=True):
                    vals = [str(c).strip() for c in row if c is not None and str(c).strip()]
                    if vals:
                        rows_txt.append(" | ".join(vals))
                if rows_txt:
                    sheets_out.append(f"## 工作表：{sname}\n" + "\n".join(rows_txt))
        finally:
            wb.close()
        return "\n\n".join(sheets_out)

    if ext == ".pptx":
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            slide_names = sorted(
                n for n in zf.namelist()
                if re.match(r"^ppt/slides/slide\d+\.xml$", n)
            )
            slides_out: list[str] = []
            for sname in slide_names:
                root = ET.fromstring(zf.read(sname))
                texts = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
                if texts:
                    slides_out.append("\n".join(texts))
        return "\n\n".join(slides_out)

    if ext == ".rtf":
        return _extract_rtf_text(file_bytes)

    text = _decode_text_bytes(file_bytes)
    if ext in (".html", ".htm"):
        text = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", text, flags=re.I)
        text = html.unescape(_HTML_TAG_RE.sub(" ", text))
    return text


def _archive_doc_priority(rel_path: str, size: int) -> tuple[int, int]:
    """Rank main scenario documents above auxiliary assets/handouts inside multi-file archives."""
    low = rel_path.lower()
    ext = Path(rel_path).suffix.lower()
    score = 50
    if ext in (".docx", ".pdf", ".doc"):
        score += 30
    elif ext in (".md", ".txt", ".rtf"):
        score += 20
    elif ext in (".xlsx", ".pptx", ".html", ".htm"):
        score += 10
    if any(k in low for k in ("正文", "模组", "剧本", "kp", "守秘人", "主文档", "scenario", "module")):
        score += 25
    if any(k in low for k in ("车卡", "角色卡", "预设卡", "人物卡", "地图", "立绘", "音频", "bgm", "说明", "readme")):
        score -= 20
    return (score, size)


def _extract_archive_via_system_tool(file_bytes: bytes, file_name: str) -> list[tuple[str, bytes]]:
    """Extract .rar / .7z / .tar.gz archives using built-in bsdtar (Windows 11 / macOS) or 7z/unrar fallback."""
    ext = Path(file_name).suffix.lower()
    with tempfile.TemporaryDirectory(prefix="keeper_mod_") as tmp:
        tmp_path = Path(tmp)
        arc_path = tmp_path / f"archive{ext}"
        out_dir = tmp_path / "extracted"
        out_dir.mkdir(exist_ok=True)
        arc_path.write_bytes(file_bytes)

        cmds: list[list[str]] = []
        tar_bin = shutil.which("tar.exe") or shutil.which("tar")
        if tar_bin:
            cmds.append([tar_bin, "-xf", str(arc_path), "-C", str(out_dir)])
        seven_bin = shutil.which("7z") or shutil.which("7z.exe") or shutil.which("7za")
        if seven_bin:
            cmds.append([seven_bin, "x", "-y", f"-o{out_dir}", str(arc_path)])
        if ext == ".rar":
            unrar_bin = shutil.which("unrar") or shutil.which("unrar.exe")
            if unrar_bin:
                cmds.append([unrar_bin, "x", "-o+", "-p-", str(arc_path), str(out_dir)])

        last_err = ""
        extracted_ok = False
        for cmd in cmds:
            try:
                kwargs: dict[str, Any] = {
                    "capture_output": True,
                    "timeout": 45,
                }
                if os.name == "nt":
                    kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(cmd, **kwargs)
                if proc.returncode == 0 and any(out_dir.rglob("*")):
                    extracted_ok = True
                    break
                stderr_txt = _decode_text_bytes(proc.stderr or proc.stdout or b"")[:240]
                last_err = stderr_txt
                if any(tok in stderr_txt.lower() for tok in ("password", "passphrase", "encrypted", "wrong password")):
                    raise RuntimeError("该压缩包设有解压密码，请先手动解压后再选择其中的文档文件。")
            except RuntimeError:
                raise
            except Exception as exc:
                last_err = str(exc)

        if not extracted_ok:
            raise RuntimeError(
                f"未能自动解压 {ext} 压缩包（{last_err or '可能已加密或格式不受系统支持'}），请手动解压后直接上传里面的文档。"
            )

        collected: list[tuple[str, bytes]] = []
        for p in out_dir.rglob("*"):
            if not p.is_file():
                continue
            rel = str(p.relative_to(out_dir)).replace("\\", "/")
            if "__MACOSX/" in rel or p.name.startswith("._") or p.name in (".DS_Store", "Thumbs.db"):
                continue
            if p.stat().st_size > 25 * 1024 * 1024:
                continue
            collected.append((rel, p.read_bytes()))
        return collected


def _collect_docs_from_archive(file_bytes: bytes, file_name: str, depth: int = 0) -> list[tuple[str, bytes]]:
    ext = Path(str(file_name or "")).suffix.lower()
    raw_members: list[tuple[str, bytes]] = []
    if ext == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = _decode_zip_member_name(info).replace("\\", "/")
                    if "__MACOSX/" in rel or Path(rel).name.startswith("._") or Path(rel).name in (".DS_Store", "Thumbs.db"):
                        continue
                    if info.file_size > 25 * 1024 * 1024:
                        continue
                    try:
                        data = zf.read(info)
                    except RuntimeError as exc:
                        if "encrypted" in str(exc).lower() or "password" in str(exc).lower():
                            raise RuntimeError("该 ZIP 压缩包设有解压密码，请先手动解压后再选择其中的文档。") from exc
                        continue
                    raw_members.append((rel, data))
        except zipfile.BadZipFile as exc:
            # Sometimes Lanzou/CNMods files named .zip are actually RAR/7z! Fallback to bsdtar automatically!
            if file_bytes[:4] in (b"Rar!", b"7z\xbc\xaf"):
                raw_members = _extract_archive_via_system_tool(file_bytes, ".rar" if file_bytes[:4] == b"Rar!" else ".7z")
            else:
                raise RuntimeError("压缩包文件损坏或不是有效的 ZIP 格式。") from exc
    elif ext in SUPPORTED_MODULE_ARCHIVE_EXTS:
        raw_members = _extract_archive_via_system_tool(file_bytes, file_name)
    else:
        return [(file_name, file_bytes)]

    docs: list[tuple[str, bytes]] = []
    for rel, data in raw_members:
        mext = Path(rel).suffix.lower()
        if mext in _SKIP_ASSET_EXTS:
            continue
        if mext in SUPPORTED_MODULE_ARCHIVE_EXTS and depth < 2:
            try:
                nested = _collect_docs_from_archive(data, rel, depth=depth + 1)
                for nrel, ndata in nested:
                    docs.append((f"{rel}/{nrel}", ndata))
            except Exception:
                continue
        elif mext in SUPPORTED_MODULE_DOC_EXTS:
            docs.append((rel, data))
    return docs


def extract_module_file_text(
    file_bytes: bytes,
    file_name: str,
    max_chars: int = 80000,
) -> str:
    """Extract clean plain/markdown text from module documents OR multi-file archives (.zip/.rar/.7z/.pdf/.docx/.doc/.xlsx/.pptx/.md/.txt/.html/.rtf)."""
    ext = Path(str(file_name or "")).suffix.lower()
    # Magic-byte sniff in case downloaded filename lost its archive extension
    if not ext or ext == ".bin":
        if file_bytes[:4] == b"PK\x03\x04":
            ext = ".zip"
            file_name = f"{file_name}.zip"
        elif file_bytes[:4] == b"Rar!":
            ext = ".rar"
            file_name = f"{file_name}.rar"
        elif file_bytes[:6] == b"7z\xbc\xaf\x27\x1c":
            ext = ".7z"
            file_name = f"{file_name}.7z"
        elif file_bytes[:4] == b"%PDF":
            ext = ".pdf"
            file_name = f"{file_name}.pdf"

    if ext in SUPPORTED_MODULE_ARCHIVE_EXTS:
        docs = _collect_docs_from_archive(file_bytes, file_name, depth=0)
        if not docs:
            raise RuntimeError("压缩包内未找到可解析的文本文档（仅含图片或不受支持的格式）。")
        docs.sort(key=lambda pair: _archive_doc_priority(pair[0], len(pair[1])), reverse=True)
        sections: list[str] = []
        used_chars = 0
        for rel, data in docs:
            try:
                doc_txt = _extract_single_doc_text(data, rel)
            except Exception:
                continue
            doc_txt = re.sub(r"\r\n?", "\n", doc_txt)
            doc_txt = re.sub(r"\n{3,}", "\n\n", doc_txt).strip()
            if len(doc_txt) < 10:
                continue
            header = f"=== 文档：{rel} ===\n\n"
            remaining = max_chars - used_chars
            if remaining < 200:
                break
            chunk = header + doc_txt
            if len(chunk) > remaining:
                chunk = chunk[:remaining].rstrip() + "\n\n……（该文档后段已截断）"
            sections.append(chunk)
            used_chars += len(chunk) + 2
        text = "\n\n".join(sections)
    else:
        text = _extract_single_doc_text(file_bytes, file_name)

    # Normalize excessive blank lines while preserving paragraph breaks
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n\n……（原文过长，后段已截断）"
    return text


# =========================================================================
# CNMods (魔都 TRPG, cnmods.net) — Strictly CoC-Only Search & Sampler
# =========================================================================

CNMODS_API_BASE = "https://www.cnmods.net/prod-api/index"


def classify_cnmods_host(url: str) -> str:
    low = (url or "").strip().lower()
    if "jianguoyun.com" in low:
        return "jianguoyun"
    if any(dom in low for dom in ("lanzou", "lanzov", "lanpw", "lanrar")):
        return "lanzou"
    return "other"


def _cnmods_get_json(
    path: str,
    params: dict[str, Any] | None = None,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    url = f"{CNMODS_API_BASE}/{path.lstrip('/')}"
    # Domestic Chinese site: try direct connection first, fallback to proxy only if direct fails
    attempts: list[str | None] = [None]
    if proxy_url:
        attempts.append(proxy_url)
    last_exc: Exception | None = None
    for p_url in attempts:
        try:
            with _make_client(p_url, timeout=14.0) as client:
                r = client.get(url, params=params, follow_redirects=True)
                r.raise_for_status()
                return r.json()
        except Exception as exc:
            last_exc = exc
            continue
    raise RuntimeError(f"连接魔都 TRPG API 失败：{last_exc}")


def _normalize_cnmods_item(raw: dict[str, Any]) -> dict[str, Any]:
    key_id = int(raw.get("keyId") or 0)
    dl_url = str(raw.get("url") or "").strip()
    host_kind = classify_cnmods_host(dl_url)
    return {
        "keyId": key_id,
        "title": clean_text(raw.get("title") or "", max_len=120),
        "article": clean_text(raw.get("article") or "", max_len=60),
        "moduleType": str(raw.get("moduleType") or "").strip(),
        "moduleVersion": str(raw.get("moduleVersion") or "").strip(),
        "moduleAge": str(raw.get("moduleAge") or "").strip(),
        "occurrencePlace": str(raw.get("occurrencePlace") or "").strip(),
        "structure": str(raw.get("structure") or "").strip(),
        "freeLevel": str(raw.get("freeLevel") or "").strip(),
        "minAmount": raw.get("minAmount"),
        "maxAmount": raw.get("maxAmount"),
        "minDuration": raw.get("minDuration"),
        "maxDuration": raw.get("maxDuration"),
        "releaseDate": str(raw.get("releaseDate") or "").strip(),
        "original": raw.get("original"),
        "commandFlag": int(raw.get("commandFlag") or 0),
        "opinion": clean_text(raw.get("opinion") or "", max_len=280),
        "url": dl_url,
        "hostKind": host_kind,
        "directDownloadable": host_kind == "jianguoyun",
        "internalKey": f"mod:cnmods:{key_id}",
        "source": f"魔都 TRPG (cnmods.net #{key_id})",
    }


def search_cnmods_coc_modules(
    query: str = "",
    page: int = 1,
    page_size: int = 15,
    module_version: str = "",
    module_age: str = "",
    occurrence_place: str = "",
    command_only: bool = False,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    """Search CNMods strictly filtered to CoC modules only (`parentId=1`, `moduleType=COC`)."""
    params: dict[str, Any] = {
        "parentId": 1,
        "moduleType": "COC",
        "page": max(1, int(page or 1)),
        "pageSize": max(1, min(30, int(page_size or 15))),
        "releaseDateAsc": "false",
    }
    if query.strip():
        params["searchContent"] = query.strip()
    if module_version.strip():
        params["moduleVersion"] = module_version.strip()
    if module_age.strip():
        params["moduleAge"] = module_age.strip()
    if occurrence_place.strip():
        params["occurrencePlace"] = occurrence_place.strip()
    if command_only:
        params["command"] = "true"

    payload = _cnmods_get_json("moduleListPage.do", params=params, proxy_url=proxy_url)
    data = payload.get("data") if isinstance(payload, dict) else {}
    raw_list = (data or {}).get("list") or []
    # Double-enforce CoC-only filter + non-empty download URL
    items: list[dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        if str(item.get("moduleType") or "").strip().upper() != "COC":
            continue
        norm = _normalize_cnmods_item(item)
        if norm["keyId"] > 0 and norm["url"]:
            items.append(norm)
    return {
        "ok": True,
        "items": items,
        "totalElements": int((data or {}).get("totalElements") or len(items)),
        "totalPages": int((data or {}).get("totalPages") or 1),
        "page": params["page"],
    }


def fetch_cnmods_coc_detail(key_id: int, proxy_url: str | None = None) -> dict[str, Any] | None:
    payload = _cnmods_get_json("moduleDetail.do", params={"keyId": int(key_id)}, proxy_url=proxy_url)
    data = payload.get("data") if isinstance(payload, dict) else {}
    mod = (data or {}).get("module") if isinstance(data, dict) else None
    if not isinstance(mod, dict):
        return None
    if str(mod.get("moduleType") or "").strip().upper() != "COC":
        return None
    return _normalize_cnmods_item(mod)


def try_download_jianguoyun_direct(
    share_url: str,
    proxy_url: str | None = None,
) -> tuple[bytes, str] | None:
    """Download an unencrypted, no-signin Jianguoyun public share directly using its verified pubFileLink API."""
    if classify_cnmods_host(share_url) != "jianguoyun":
        return None
    attempts: list[str | None] = [None]
    if proxy_url:
        attempts.append(proxy_url)

    for p_url in attempts:
        try:
            with _make_client(p_url, timeout=20.0) as client:
                r1 = client.get(share_url, follow_redirects=True)
                if r1.status_code != 200:
                    continue
                body = r1.text
                if re.search(r"download_need_signin\s*:\s*true", body, re.I):
                    return None
                if re.search(r"need_password\s*:\s*true", body, re.I):
                    return None
                m_hash = re.search(r'(?:["\']?hash["\']?\s*[:=]\s*["\'])([A-Za-z0-9_-]{12,64})["\']', body)
                m_name = re.search(r'(?:["\']?name["\']?\s*[:=]\s*["\'])([^"\']{2,260})["\']', body)
                if not m_hash or not m_name:
                    continue
                file_hash = m_hash.group(1)
                raw_name = m_name.group(1)
                try:
                    file_name = json.loads(f'"{raw_name}"')
                except Exception:
                    file_name = raw_name
                api_url = (
                    "https://www.jianguoyun.com/d/ajax/fileops/pubFileLink"
                    f"?k={urllib.parse.quote(file_hash, safe='')}"
                    f"&name={urllib.parse.quote(file_name, safe='')}&wm=false"
                )
                r2 = client.get(api_url, headers={"Referer": share_url}, follow_redirects=True)
                if r2.status_code != 200:
                    continue
                j2 = r2.json()
                dl_url = str(j2.get("url") or "").strip()
                if not dl_url:
                    continue
                r3 = client.get(dl_url, headers={"Referer": share_url}, follow_redirects=True)
                if r3.status_code != 200 or len(r3.content) < 200:
                    continue
                # Guard against HTML login/error pages disguised as 200
                ctype = str(r3.headers.get("content-type") or "").lower()
                if "text/html" in ctype and r3.content[:64].lstrip().lower().startswith((b"<!doctype", b"<html")):
                    return None
                return r3.content, file_name
        except Exception:
            continue
    return None


def sample_cnmods_coc_module_live(
    exclude_titles: set[str] | None = None,
    proxy_url: str | None = None,
    specific_key_id: int | None = None,
    preference_hint: str = "",
) -> dict[str, Any]:
    """Fetch a CoC-only module from CNMods (either a specific `key_id` or a random unplayed blind-box draw).

    Returns:
      - `{"ok": True, "status": "ready", "module": {...}}` if direct download (e.g. Jianguoyun) succeeded;
      - `{"ok": True, "status": "needs_browser_download", "module_meta": {...}}` if the share host requires
        the user's browser (e.g. Lanzou WAF or sign-in protected share).
    """
    excluded = {_norm_title(t) for t in (exclude_titles or set()) if t}
    chosen: dict[str, Any] | None = None

    if specific_key_id:
        chosen = fetch_cnmods_coc_detail(int(specific_key_id), proxy_url=proxy_url)
        if not chosen or not chosen.get("url"):
            return {"ok": False, "error": f"未在魔都 TRPG 找到编号 #{specific_key_id} 的有效 CoC 模组。"}
    else:
        # First try a quick keyword match if user provided a short preference hint; otherwise sample randomly across all CoC pages!
        candidates: list[dict[str, Any]] = []
        hint = (preference_hint or "").strip()
        if hint and len(hint) <= 12:
            try:
                res_q = search_cnmods_coc_modules(query=hint, page=1, page_size=20, proxy_url=proxy_url)
                candidates = [
                    it for it in res_q.get("items") or []
                    if _norm_title(it["title"]) not in excluded and _norm_title(it["internalKey"]) not in excluded
                ]
            except Exception:
                candidates = []

        if not candidates:
            probe = search_cnmods_coc_modules(page=1, page_size=1, proxy_url=proxy_url)
            total_pages = max(1, min(int(probe.get("totalPages") or 1), 220))
            for _ in range(4):
                p = random.randint(1, total_pages)
                try:
                    res_p = search_cnmods_coc_modules(page=p, page_size=20, proxy_url=proxy_url)
                except Exception:
                    continue
                pool = [
                    it for it in res_p.get("items") or []
                    if _norm_title(it["title"]) not in excluded and _norm_title(it["internalKey"]) not in excluded
                ]
                if pool:
                    candidates = pool
                    break

        if not candidates:
            return {"ok": False, "error": "未能从魔都 TRPG 抽到可用的未游玩 CoC 模组，请稍后重试。"}
        chosen = random.choice(candidates)

    # Attempt direct Jianguoyun download when applicable; never bypass Lanzou WAF!
    if chosen.get("hostKind") == "jianguoyun":
        dl = try_download_jianguoyun_direct(chosen["url"], proxy_url=proxy_url)
        if dl is not None:
            raw_bytes, fname = dl
            try:
                text = extract_module_file_text(raw_bytes, fname, max_chars=80000)
                if len(text.strip()) >= 80:
                    return {
                        "ok": True,
                        "status": "ready",
                        "module": {
                            "title": chosen["title"],
                            "internalKey": chosen["internalKey"],
                            "source": chosen["source"],
                            "url": chosen["url"],
                            "article": chosen["article"],
                            "text": text,
                            "charCount": len(text),
                            "fileName": fname,
                        },
                    }
            except Exception:
                pass

    return {
        "ok": True,
        "status": "needs_browser_download",
        "module_meta": chosen,
    }


_FAIRFIELD_NAV_SLUGS = {
    "/contact",
    "/organizations",
    "/items",
    "/places",
    "/timeline",
    "/pro-fiction",
    "/green-boxes",
    "/handouts",
    "/pregens",
    "/links",
    "/start",
    "/join",
    "/forum",
    "/search",
    "/agents",
    "/threats",
    "/tomes",
    "/rituals",
    "/scenarios",
    "/shotgun-scenarios",
    "/system:list-all-pages",
}


def _fetch_reckoning_one_page_module(
    client: httpx.Client,
    excluded: set[str],
) -> dict[str, Any] | None:
    """Draw 1 random free pure-CoC One-Page Scenario PDF from Reckoning of the Dead."""
    r = client.get("https://reckoningofthedead.wordpress.com/one-page-scenarios/", follow_redirects=True)
    r.raise_for_status()
    pdf_urls = list(dict.fromkeys(re.findall(r'href="(https?://[^"]+\.pdf)"', r.text, re.I)))
    if not pdf_urls:
        return None
    random.shuffle(pdf_urls)
    for url in pdf_urls[:12]:
        stem = Path(url.split("?")[0]).stem
        pretty_title = re.sub(r"[-_]+", " ", stem).strip().title()
        if _norm_title(pretty_title) in excluded or _norm_title(f"mod:{stem}") in excluded:
            continue
        try:
            rp = client.get(url, follow_redirects=True)
            if rp.status_code != 200 or len(rp.content) < 1000:
                continue
            text = extract_module_file_text(rp.content, f"{stem}.pdf", max_chars=24000)
            if len(text) < 350:
                continue
            return {
                "title": pretty_title,
                "internalKey": f"mod:reckoning:{stem}",
                "source": "Reckoning of the Dead (Free CoC One-Page Scenario)",
                "url": url,
                "text": text,
                "charCount": len(text),
            }
        except Exception:
            continue
    return None


def _fetch_fairfield_shotgun_module(
    client: httpx.Client,
    excluded: set[str],
) -> dict[str, Any] | None:
    """Draw 1 random free complete Lovecraftian investigation scenario from Fairfield Project Shotgun Scenarios."""
    r = client.get("https://fairfieldproject.wikidot.com/shotgun-scenarios", follow_redirects=True)
    r.raise_for_status()
    m_pc = re.search(r'id="page-content"([\s\S]*?)<div class="page-tags"', r.text)
    pc = m_pc.group(1) if m_pc else r.text
    raw_links = re.findall(r'<a[^>]+href="(/[a-z0-9][a-z0-9\-]{2,})"[^>]*>([^<]{2,90})</a>', pc, re.I)
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    for slug, label in raw_links:
        low = slug.lower()
        if low in seen or low in _FAIRFIELD_NAV_SLUGS or low.startswith(("/shotgun-", "/system:", "/nav:", "/forum")):
            continue
        title = clean_text(label, max_len=100)
        if not title or _norm_title(title) in excluded or _norm_title(f"mod:shotgun:{low}") in excluded:
            continue
        seen.add(low)
        candidates.append((slug, title))

    random.shuffle(candidates)
    for slug, title in candidates[:12]:
        try:
            rs = client.get(f"https://fairfieldproject.wikidot.com{slug}", follow_redirects=True)
            if rs.status_code != 200:
                continue
            m2 = re.search(
                r'id="page-content"[^>]*>([\s\S]*?)(?:<div class="page-tags"|<div id="page-info-break"|<div id="action-area")',
                rs.text,
            )
            block = m2.group(1) if m2 else rs.text
            block = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", block, flags=re.I)
            block = re.sub(r"</(p|div|li|h[1-6]|tr|br)>", "\n", block, flags=re.I)
            text = html.unescape(_HTML_TAG_RE.sub(" ", block))
            text = re.sub(r"[ \t]+", " ", text)
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            if len(text) < 1200:
                continue
            return {
                "title": title,
                "internalKey": f"mod:shotgun:{slug.lower()}",
                "source": "Fairfield Project Shotgun Scenarios (Free Lovecraftian Investigation)",
                "url": f"https://fairfieldproject.wikidot.com{slug}",
                "text": text[:30000],
                "charCount": len(text[:30000]),
            }
        except Exception:
            continue
    return None


def sample_free_coc_module_live(
    mode: str = "faithful",
    exclude_titles: set[str] | None = None,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    """Fetch 1 complete zero-key free CoC/Lovecraftian scenario.

    - `mode == "faithful"`: prioritizes pure CoC One-Page Scenarios (Reckoning of the Dead, 73 scenarios) first.
    - `mode in ("reskin", "evolve")`: draws across both Reckoning of the Dead and Fairfield Shotgun Scenarios (670+ total).
    """
    excluded = {_norm_title(t) for t in (exclude_titles or set()) if t}
    m = (mode or "faithful").strip().lower()

    if m == "faithful":
        order = [_fetch_reckoning_one_page_module, _fetch_fairfield_shotgun_module]
    else:
        # Weighted slightly toward the larger 600+ pool while keeping classic CoC well-represented
        order = (
            [_fetch_fairfield_shotgun_module, _fetch_reckoning_one_page_module]
            if random.random() < 0.65
            else [_fetch_reckoning_one_page_module, _fetch_fairfield_shotgun_module]
        )

    def _try(p_url: str | None) -> dict[str, Any] | None:
        with _make_client(p_url, timeout=14.0) as client:
            for fn in order:
                try:
                    res = fn(client, excluded)
                    if res:
                        return res
                except Exception:
                    continue
        return None

    picked = _try(proxy_url)
    if not picked and proxy_url:
        picked = _try(None)
    if not picked:
        return {"ok": False, "error": "未能从免费公开模组源获取有效模组，请检查网络或改用本地导入。"}
    return {"ok": True, "module": picked}


# =========================================================================
# Structured 4-Dimensional Anti-Repeat Play History (`history.json` + `history.txt`)
# =========================================================================

def _structured_history_path(history_file: Path) -> Path:
    return history_file.with_suffix(".json")


def _collect_shelved_campaign_fingerprints(history_file: Path) -> dict[str, set[str]]:
    """Collect identifiers of user-shelved campaigns so they are excluded from anti-repeat dedup."""
    import sqlite3

    root = history_file.parent
    out: dict[str, set[str]] = {"ids": set(), "titles": set(), "moduleKeys": set(), "eras": set()}
    if not root.exists():
        return out
    for child in root.iterdir():
        if not child.is_dir():
            continue
        db_file = child / ".internal" / "state.db"
        if not db_file.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            row = conn.execute("SELECT value_json FROM kv_state WHERE key='campaign_meta'").fetchone()
            conn.close()
            if not row:
                continue
            meta = json.loads(row[0])
            if not bool(meta.get("shelved", False)):
                continue
            out["ids"].add(child.name)
            t = str(meta.get("title") or "").strip()
            if t and t != "未命名调查团":
                out["titles"].add(t)
            mk = str(meta.get("sourceModuleKey") or "").strip()
            if mk:
                out["moduleKeys"].add(mk)
            era = str(meta.get("era") or "").strip()
            if len(era) >= 6:
                out["eras"].add(era)
        except Exception:
            continue
    return out


def _record_belongs_to_shelved(rec: dict[str, Any], shelved: dict[str, set[str]]) -> bool:
    cid = str(rec.get("campaignId") or "").strip()
    if cid and cid in shelved["ids"]:
        return True
    sparks = [str(x).strip() for x in (rec.get("sparkTitles") or []) if str(x).strip()]
    if any(k in shelved["moduleKeys"] for k in sparks):
        return True
    summary = str(rec.get("summary") or "")
    if any(t in summary for t in shelved["titles"]):
        return True
    if any(e in summary for e in shelved["eras"]):
        return True
    return False


def _scan_sibling_campaigns_for_avoidance(
    history_file: Path,
    exclude_campaign_id: str = "",
) -> list[dict[str, str]]:
    """Auto-scan existing local campaign saves so older campaigns without history.json entries are still avoided."""
    import sqlite3

    root = history_file.parent
    if not root.exists():
        return []
    found: list[dict[str, str]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not child.is_dir() or child.name == exclude_campaign_id:
            continue
        db_file = child / ".internal" / "state.db"
        if not db_file.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            row = conn.execute("SELECT value_json FROM kv_state WHERE key='campaign_meta'").fetchone()
            truth_row = conn.execute("SELECT value_json FROM kv_state WHERE key='truth_archive'").fetchone()
            conn.close()
            if not row:
                continue
            meta = json.loads(row[0])
            if meta.get("status") == "prequel" or bool(meta.get("shelved", False)):
                continue
            truth_preview = ""
            if truth_row and truth_row[0]:
                try:
                    tv = json.loads(truth_row[0])
                    truth_preview = clean_text(tv, max_len=160)
                except Exception:
                    truth_preview = clean_text(truth_row[0], max_len=160)
            found.append(
                {
                    "campaignId": child.name,
                    "title": str(meta.get("title") or ""),
                    "era": str(meta.get("era") or ""),
                    "location": str(meta.get("location") or ""),
                    "realEventSeed": str(meta.get("realEventSeed") or ""),
                    "archiveRegion": str(meta.get("archiveRegion") or ""),
                    "truthExcerpt": truth_preview,
                }
            )
            if len(found) >= 8:
                break
        except Exception:
            continue
    return found


def _dedup_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        val = str(raw or "").strip()
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


def read_structured_history(
    history_file: Path,
    max_recent: int = 8,
    exclude_campaign_id: str = "",
    compact: bool = False,
) -> dict[str, Any]:
    shelved = _collect_shelved_campaign_fingerprints(history_file)
    legacy_text = ""
    if history_file.exists():
        legacy_text = history_file.read_text(encoding="utf-8").strip()
    legacy_lines = [ln.strip() for ln in legacy_text.splitlines() if ln.strip()]

    json_path = _structured_history_path(history_file)
    all_records: list[dict[str, Any]] = []
    if json_path.exists():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                all_records = [r for r in raw if isinstance(r, dict)]
        except Exception:
            all_records = []

    excluded_summaries: set[str] = set()
    records: list[dict[str, Any]] = []
    for r in all_records:
        if _record_belongs_to_shelved(r, shelved):
            s = str(r.get("summary") or "").strip()
            if s:
                excluded_summaries.add(s)
            continue
        records.append(r)

    filtered_legacy_lines = [
        ln
        for ln in legacy_lines
        if ln not in excluded_summaries
        and not any(t in ln for t in shelved["titles"])
        and not any(e in ln for e in shelved["eras"])
    ]
    filtered_legacy_text = "\n".join(filtered_legacy_lines)

    sibling_saves = _scan_sibling_campaigns_for_avoidance(
        history_file, exclude_campaign_id=exclude_campaign_id
    )
    recent = records[-max_recent:]
    avoid_dimensions = {
        "recent_regions": _dedup_keep_order(
            [r["region"] for r in recent if r.get("region")]
            + [s["era"] for s in sibling_saves if s.get("era")]
        ),
        "recent_decades": _dedup_keep_order([r["decade"] for r in recent if r.get("decade")]),
        "recent_settings": _dedup_keep_order(
            [r["settingType"] for r in recent if r.get("settingType")]
            + (
                [s["location"] for s in sibling_saves if s.get("location")]
                if compact
                else [s["title"] for s in sibling_saves if s.get("title")]
            )
        ),
        "recent_anomalies": _dedup_keep_order([r["anomalyType"] for r in recent if r.get("anomalyType")]),
        "recent_conflicts": _dedup_keep_order([r["conflictStructure"] for r in recent if r.get("conflictStructure")]),
        "recent_opening_hooks": _dedup_keep_order([r["openingHook"] for r in recent if r.get("openingHook")]),
        "recent_antagonist_patterns": _dedup_keep_order(
            [r["antagonistPattern"] for r in recent if r.get("antagonistPattern")]
        ),
        "recent_time_gap_tiers": [str(r.get("timeGapTier") or "").strip() for r in recent if r.get("timeGapTier")],
        "recent_causal_depth_tiers": [
            str(r.get("causalDepthTier") or "").strip() for r in recent if r.get("causalDepthTier")
        ],
        "used_spark_titles": _dedup_keep_order([t for r in records for t in (r.get("sparkTitles") or []) if t]),
    }

    if compact:
        _tag_keys = (
            "region",
            "decade",
            "settingType",
            "anomalyType",
            "conflictStructure",
            "openingHook",
            "antagonistPattern",
        )
        tagged_summaries = {
            str(r.get("summary") or "").strip()
            for r in records
            if any(str(r.get(k) or "").strip() for k in _tag_keys)
        }
        untagged_legacy_lines = [
            re.sub(r"《[^》\n]{1,24}》", "", ln).strip()
            for ln in filtered_legacy_lines
            if ln not in tagged_summaries
        ]
        history_out = "\n".join(ln for ln in untagged_legacy_lines if ln)
        records_out = [
            {k: str(r.get(k)).strip() for k in _tag_keys if str(r.get(k) or "").strip()}
            for r in recent
        ]
        records_out = [r for r in records_out if r]
        # Omit previous campaign titles & prose excerpts so KP doesn't mimic past title templates
        sibling_out = [
            {
                k: s[k]
                for k in ("era", "location", "archiveRegion")
                if str(s.get(k) or "").strip()
            }
            for s in sibling_saves
        ]
        sibling_out = [s for s in sibling_out if s]
    else:
        history_out = filtered_legacy_text
        records_out = recent
        sibling_out = sibling_saves

    return {
        "history": history_out,
        "count": max(len(filtered_legacy_lines), len(records), len(sibling_saves)),
        "structured_records": records_out,
        "existing_local_campaigns": sibling_out,
        "avoid_dimensions": avoid_dimensions,
    }


def append_structured_history(
    history_file: Path,
    summary_line: str,
    region: str = "",
    decade: str = "",
    setting_type: str = "",
    anomaly_type: str = "",
    conflict_structure: str = "",
    spark_titles: list[str] | None = None,
    campaign_id: str = "",
    opening_hook: str = "",
    antagonist_pattern: str = "",
    time_gap_tier: str = "",
    causal_depth_tier: str = "",
) -> dict[str, Any]:
    history_file.parent.mkdir(parents=True, exist_ok=True)
    clean_line = summary_line.strip().replace("\n", " ")
    if clean_line:
        with history_file.open("a", encoding="utf-8") as f:
            f.write(clean_line + "\n")

    json_path = _structured_history_path(history_file)
    records: list[dict[str, Any]] = []
    if json_path.exists():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                records = [r for r in raw if isinstance(r, dict)]
        except Exception:
            records = []

    entry = {
        "campaignId": campaign_id.strip(),
        "summary": clean_line,
        "region": region.strip(),
        "decade": decade.strip(),
        "settingType": setting_type.strip(),
        "anomalyType": anomaly_type.strip(),
        "conflictStructure": conflict_structure.strip(),
        "openingHook": opening_hook.strip(),
        "antagonistPattern": antagonist_pattern.strip(),
        "timeGapTier": time_gap_tier.strip(),
        "causalDepthTier": causal_depth_tier.strip(),
        "sparkTitles": [str(t).strip() for t in (spark_titles or []) if str(t).strip()],
    }
    records.append(entry)
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"appended": True, "line": clean_line, "record": entry}


def sample_prequel_time_gap(
    history_file: Path,
    exclude_campaign_id: str = "",
) -> dict[str, Any]:
    """Randomly sample a natural prequel-to-opening time gap (immediate -> weeks later),
    avoiding repeating the immediately previous campaign's tier."""
    hist = read_structured_history(
        history_file,
        max_recent=4,
        exclude_campaign_id=exclude_campaign_id,
        compact=False,
    )
    recent_tiers = hist.get("avoid_dimensions", {}).get("recent_time_gap_tiers") or []
    last_tier = str(recent_tiers[-1]).strip() if recent_tiers else ""

    specs = [
        ("immediate", 0.25),
        ("overnight", 0.30),
        ("days", 0.30),
        ("weeks", 0.15),
    ]
    eligible = [(t, w) for t, w in specs if t != last_tier] or specs
    tiers = [t for t, _ in eligible]
    weights = [w for _, w in eligible]
    chosen = random.choices(tiers, weights=weights, k=1)[0]

    if chosen == "immediate":
        mins = random.choice([5, 10, 15])
        return {
            "tier": "immediate",
            "label": "即时接入",
            "exactHint": f"约 {mins} 分钟内（前传尾声刚落定）",
            "instruction": (
                f"本局前传与调查员登场的时间差为【即时 · {mins} 分钟内】："
                "前传推演完成后，直接让调查员紧接最后一拍的余波或现状切入。"
            ),
        }
    if chosen == "overnight":
        hours = random.randint(8, 20)
        return {
            "tier": "overnight",
            "label": "半日/隔夜后",
            "exactHint": f"约 {hours} 小时后（半日/隔夜）",
            "instruction": (
                f"本局前传与调查员登场的时间差为【约 {hours} 小时后（半日/隔夜）】："
                f"请先完成前传起因推演，再将时间线客观推进约 {hours} 小时并补做一拍善后/散场结算"
                "（让当事方各自回到日常、遮掩痕迹或转入暗处推进下一步），"
                "最终以推进后的时间点与次日/半日后的现场状态作为 `kp_memo` 和 `update_campaign_meta` 的正式开局。"
            ),
        }
    if chosen == "days":
        days = random.randint(2, 5)
        return {
            "tier": "days",
            "label": "数日后",
            "exactHint": f"约 {days} 天后",
            "instruction": (
                f"本局前传与调查员登场的时间差为【约 {days} 天后】："
                f"请先完成前传起因推演，再将时间线客观推进 {days} 天并补做一拍冷却与善后结算"
                "（当事方早已各自散回常态生活、压下表层动静或处理完首批痕迹，现场表面回归平静、只留细微违和与滞后传闻），"
                "最终以 {days} 天后的真实世界状态作为 `kp_memo` 和 `update_campaign_meta` 的正式开局。".format(days=days)
            ),
        }
    weeks = random.randint(1, 3)
    return {
        "tier": "weeks",
        "label": "数周后",
        "exactHint": f"约 {weeks} 周后",
        "instruction": (
            f"本局前传与调查员登场的时间差为【约 {weeks} 周后】："
            f"请先完成前传起因推演，再将时间线客观推进约 {weeks} 周并补做一拍沉淀结算"
            "（当年风波已看似平息或被掩盖成旧事，当事方各安其位，直至迟来的次生异常、外围线索或委托把调查员引向此处），"
            "最终以沉淀后的时间点与世界现状作为 `kp_memo` 和 `update_campaign_meta` 的正式开局。"
        ),
    }


def sample_causal_depth(
    history_file: Path,
    campaign_scope: str = "standard",
    exclude_campaign_id: str = "",
) -> dict[str, Any]:
    """Randomly sample the temporal causal depth of an original campaign, avoiding
    repeating the immediately previous campaign's tier (short campaigns omit multi-generational depth)."""
    hist = read_structured_history(
        history_file,
        max_recent=4,
        exclude_campaign_id=exclude_campaign_id,
        compact=False,
    )
    recent_tiers = hist.get("avoid_dimensions", {}).get("recent_causal_depth_tiers") or []
    last_tier = str(recent_tiers[-1]).strip() if recent_tiers else ""

    if str(campaign_scope or "standard").strip().lower() == "short":
        specs = [
            ("recent_intrusion", 0.55),
            ("mid_term_debt", 0.45),
        ]
    else:
        specs = [
            ("recent_intrusion", 0.30),
            ("mid_term_debt", 0.35),
            ("deep_history", 0.35),
        ]
    eligible = [(t, w) for t, w in specs if t != last_tier] or specs
    tiers = [t for t, _ in eligible]
    weights = [w for _, w in eligible]
    chosen = random.choices(tiers, weights=weights, k=1)[0]

    pref_override = "（若玩家开局偏好已明确指定时间尺度，以玩家偏好优先；否则严格按本档纵深构思。）"

    if chosen == "recent_intrusion":
        return {
            "tier": "recent_intrusion",
            "label": "近期突发 / 无陈年旧账",
            "instruction": (
                "本局因果纵深为【近期突发 · 无陈年旧账】："
                "异常或危机的源头系近期（数日至数周内）才新近闯入、诞生或触发，舞台与人物此前维持着真正普通的日常；"
                "请把张力聚焦在各方面对全新未知变局时的仓促应对、误判、试探与利益争夺，不必强行编造跨代陈年秘史。"
                f"{pref_override}"
            ),
        }
    if chosen == "mid_term_debt":
        return {
            "tier": "mid_term_debt",
            "label": "数月至数年 · 中期旧账",
            "instruction": (
                "本局因果纵深为【数月至数年 · 中期旧账】："
                "近期导火索背后牵连着同辈人亲历期内埋下的未了旧账、隐蔽举动或旧日变故，部分核心人物亲身卷入或长期背负其客观余波；"
                "前传只推演近期导火索，中期旧账留作隐含线索，交由调查员通过记录断层、旧物痕迹与证词出入逐步倒推拼合。"
                f"{pref_override}"
            ),
        }
    return {
        "tier": "deep_history",
        "label": "跨代 / 地方陈年暗层",
        "instruction": (
            "本局因果纵深为【跨代 / 地方陈年暗层】："
            "近期导火索撬动了一层存在数十年乃至更久的结构性隐秘沿革或被日常掩埋的旧暗层，舞台环境、设施或地方习俗中早已留有陈旧痕迹；"
            "前传只推演近期导火索与善后，历史暗层不在开局明说，待调查员顺着年代差、旧档断层或老人口风往深处掘进时逐步揭开，使前半场的人物处境在更长的时间尺度下呈现新的重量。"
            f"{pref_override}"
        ),
    }


def pick_random_region_avoiding_recent(history_file: Path) -> str:
    """Pick from ('us', 'eu', 'cn'), avoiding the most recently used region when possible."""
    candidates = ["us", "eu", "cn"]
    hist = read_structured_history(history_file, max_recent=3)
    recent_regs = [str(r).lower() for r in hist["avoid_dimensions"].get("recent_regions", [])]
    # Map Chinese/English region strings to canonical codes
    used_codes: set[str] = set()
    for r in recent_regs[-2:]:
        if any(k in r for k in ("us", "美", "america", "united states")):
            used_codes.add("us")
        elif any(k in r for k in ("eu", "欧", "英", "法", "德", "britain", "uk", "france", "europe")):
            used_codes.add("eu")
        elif any(k in r for k in ("cn", "中", "民国", "china")):
            used_codes.add("cn")
    pool = [c for c in candidates if c not in used_codes] or candidates
    return random.choice(pool)


_ENTROPY_NOISE_RE = re.compile(
    r"[\d()（）·•\-:/]|列表|消歧义|目录|年|月|日|省|市|县|区|乡|镇|村|街道|车站|公路|机场|地铁|"
    r"大学|学院|中学|小学|公司|集团|企业|银行|协会|联赛|锦标赛|足球|篮球|排球|奥运|冠军|"
    r"电影|电视剧|动画|漫画|专辑|歌曲|单曲|游戏|软件|网站|政党|选区|议员|总统|国王|皇后|皇帝|主教"
)

_LOCAL_ENTROPY_NOUNS: tuple[str, ...] = (
    "蜂蜡印章", "潮汐表", "候鸟环志", "吹制玻璃", "天文钟摆", "暗房显影", "手摇风琴", "水银气压计",
    "旧地图刻版", "羊皮纸装帧", "灯塔菲涅耳透镜", "盐碱滩", "干草垛", "石拱水道桥", "铅字排印",
    "钟楼报时锤", "植物腊叶标本", "旧邮戳", "漆器阴干房", "织布梭子", "回声廊", "地下冰窖",
    "石灰窑", "古井辘轳", "星盘", "测风风向标", "木版年画", "陶器釉料", "渡口缆绳", "候车室长椅",
    "镜面镀银", "铜版蚀刻", "信鸽脚环", "留声机蜡筒", "折光棱镜", "手抄乐谱", "算盘珠", "旱船",
    "旧货拍卖槌", "木偶提线", "彩绘窗玻璃", "沙漏", "罗盘磁偏角", "染坊靛蓝缸", "造纸竹帘",
    "古琴断纹", "石膏翻模", "炭笔画", "蜂巢脾", "潮间带", "雪线", "雾笛", "风筝响弓", "油布伞",
    "旧钥匙串", "铸铁暖气片", "信封火漆", "活字模", "测绘三角架", "天平砝码", "干花香囊",
    "木桶箍", "桑皮纸", "运河船闸", "磨坊石磨", "温室玻璃顶", "旧藤箱", "丝绒幕布", "铜铃",
    "雪橇滑板", "羊角灯", "铜镜背纹", "浮标", "锚链", "风车帆布", "酿酒橡木桶", "茶砖",
    "剪影戏", "走马灯", "日晷", "象牙梳", "雕花门环", "石阶苔藓", "屋檐滴水", "炉灰",
)


def sample_random_entropy_seeds(
    count: int = 3,
    exclude_terms: set[str] | None = None,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    """Fetch `count` unrelated concrete nouns/concepts as zero-latency external entropy for original worldgen.

    Uses Wikipedia's open-world `list=random` endpoint (4s cap) and falls back seamlessly to a local
    cryptographic random pool so worldgen latency stays near-zero while breaking LLM mode collapse.
    """
    import secrets

    target_n = max(1, min(5, int(count)))
    excluded = {str(t).strip().lower() for t in (exclude_terms or set()) if str(t).strip()}
    online_picks: list[str] = []

    try:
        with _make_client(proxy_url, timeout=4.0) as client:
            resp = client.get(
                "https://zh.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "list": "random",
                    "rnnamespace": 0,
                    "rnlimit": 24,
                    "format": "json",
                },
            )
            resp.raise_for_status()
            rows = ((resp.json() or {}).get("query") or {}).get("random") or []
            for row in rows:
                title = clean_text(row.get("title"), max_len=40)
                if not title:
                    continue
                if len(title) < 2 or len(title) > 7:
                    continue
                if _ENTROPY_NOISE_RE.search(title):
                    continue
                if not all("\u4e00" <= ch <= "\u9fff" for ch in title):
                    continue
                if title.lower() in excluded or title in online_picks:
                    continue
                online_picks.append(title)
                if len(online_picks) >= target_n:
                    break
    except Exception:
        pass

    rng = secrets.SystemRandom()
    seeds = list(online_picks)
    if len(seeds) < target_n:
        avail = [w for w in _LOCAL_ENTROPY_NOUNS if w.lower() not in excluded and w not in seeds]
        rng.shuffle(avail)
        seeds.extend(avail[: target_n - len(seeds)])

    source = (
        "wikipedia_random"
        if len(online_picks) >= target_n
        else ("mixed" if online_picks else "local_entropy")
    )
    return {"seeds": seeds[:target_n], "source": source}

