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
import json
import os
import random
import re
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


def _extract_plot_section(full_text: str, max_len: int = 420) -> str:
    """Prefer the Plot / Plot summary / Synopsis / 剧情 section over bibliographic intro."""
    text = str(full_text or "").strip()
    if not text:
        return ""
    m = re.search(
        r"(?:^|\n)\s*(?:Plot\s+summary|Plot|Synopsis|Storyline|剧情简介|剧情|故事梗概|內容簡介|内容简介)\s*\n+(.+)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m:
        body = m.group(1)
        # Stop before next major heading like Reception / Themes / Adaptations / See also
        stop = re.search(
            r"\n\s*(?:Reception|Themes|Analysis|Publication|Adaptations|References|See also|External links|"
            r"评价|反响|出版|改编|参考|外部链接)\s*\n",
            body,
            flags=re.IGNORECASE,
        )
        if stop:
            body = body[: stop.start()]
        cleaned = clean_text(body, max_len=max_len)
        if len(cleaned) >= 40:
            return cleaned
    return clean_text(text, max_len=max_len)


_NON_STORY_TITLE_RE = re.compile(
    r"(\blist\s+of\b|\(film\)|\(movie\)|\(tv\b|\(episode\)|\(comic|\(series\)|"
    r"\banthology\b|\bcollection\b|\bmagazine\b|列表|电影|电视剧|漫画|杂志)",
    re.IGNORECASE,
)
_STORY_LEAD_OK_RE = re.compile(
    r"(short\s+story|novella|novelette|science\s+fiction|speculative\s+fiction|weird\s+fiction|"
    r"horror\s+story|story\s+by|科幻短篇|科幻小说|中篇小说|短篇小说)",
    re.IGNORECASE,
)
_STORY_LEAD_BAD_RE = re.compile(
    r"(comic\s+book|crossover\s+storyline|limited\s+series|is\s+a\s+\d{4}\s+.*film|"
    r"television\s+episode|statistical\s+hypothesis|probability\s+distribution|research\s+design|"
    r"short\s+story\s+collection|collection\s+of\s+(?:science\s+fiction|short)\s+stories|is\s+an?\s+anthology)",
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


def sample_scifi_sparks_live(
    count: int = 3,
    topic_hint: str = "",
    exclude_titles: set[str] | None = None,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    """Draw `count` (1..6) random obscure sci-fi / weird short-story plot summaries from Wikipedia (no API key)."""
    target_n = max(1, min(6, int(count)))
    hint = str(topic_hint or "").strip()
    excluded = {_norm_title(t) for t in (exclude_titles or set()) if t}
    use_zh = bool(hint and _CJK_RE.search(hint))
    host = "zh.wikipedia.org" if use_zh else "en.wikipedia.org"

    if use_zh:
        search_q = f'deepcat:"科幻小说" {hint} -intitle:列表 -intitle:电影'
        offset = random.randint(0, 30)
    else:
        base_q = 'deepcat:"Science fiction short stories" -intitle:"List of"'
        search_q = f"{base_q} {hint}" if hint else base_q
        offset = random.randint(0, 60) if hint else random.randint(0, 1400)

    def _run(client: httpx.Client) -> list[dict[str, str]]:
        # Pull from two independent random offsets to prevent single-author clustering in Wikipedia deepcat results
        if hint or use_zh:
            offsets = [offset]
        else:
            o1 = random.randint(0, 1650)
            o2 = (o1 + random.randint(250, 900)) % 1700
            offsets = [o1, o2]

        hits: list[dict[str, Any]] = []
        seen_pids: set[int] = set()
        per_batch = min(20, max(10, target_n * 3))
        for off in offsets:
            r = client.get(
                f"https://{host}/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": search_q,
                    "srlimit": per_batch,
                    "sroffset": off,
                    "format": "json",
                },
            )
            r.raise_for_status()
            for h in (r.json().get("query") or {}).get("search") or []:
                pid = int(h.get("pageid") or 0)
                if pid and pid not in seen_pids:
                    seen_pids.add(pid)
                    hits.append(h)

        if len(hits) < target_n and offsets[0] > 0:
            r = client.get(
                f"https://{host}/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": search_q,
                    "srlimit": 20,
                    "sroffset": 0,
                    "format": "json",
                },
            )
            r.raise_for_status()
            for h in (r.json().get("query") or {}).get("search") or []:
                pid = int(h.get("pageid") or 0)
                if pid and pid not in seen_pids:
                    seen_pids.add(pid)
                    hits.append(h)

        candidates: list[dict[str, Any]] = []
        for h in hits:
            title = str(h.get("title") or "").strip()
            if not title or _NON_STORY_TITLE_RE.search(title):
                continue
            if _norm_title(title) in excluded:
                continue
            candidates.append(h)

        random.shuffle(candidates)
        results: list[dict[str, str]] = []
        for h in candidates:
            if len(results) >= target_n:
                break
            pid = str(h["pageid"])
            r2 = client.get(
                f"https://{host}/w/api.php",
                params={
                    "action": "query",
                    "pageids": pid,
                    "prop": "extracts",
                    "explaintext": 1,
                    "exsectionformat": "plain",
                    "exchars": 1800,
                    "format": "json",
                },
            )
            r2.raise_for_status()
            pages = (r2.json().get("query") or {}).get("pages") or {}
            page = next(iter(pages.values()), {})
            title = clean_text(page.get("title") or h.get("title"), max_len=120)
            full_ext = str(page.get("extract") or "")
            if not _is_valid_scifi_story(title, full_ext):
                continue
            plot = _extract_plot_section(full_ext, max_len=420)
            if not plot:
                continue
            results.append(
                {
                    "title": title,
                    "source": "ZH Wikipedia 科幻库" if use_zh else "EN Wikipedia Sci-Fi Short Stories",
                    "url": f"https://{host}/wiki/{title.replace(' ', '_')}",
                    "plot": plot,
                }
            )
        return results

    sparks: list[dict[str, str]] = []
    err_msg = ""
    try:
        with _make_client(proxy_url, timeout=10.0) as client:
            sparks = _run(client)
    except Exception as exc:
        if proxy_url:
            try:
                with _make_client(None, timeout=8.0) as client:
                    sparks = _run(client)
            except Exception as exc2:
                err_msg = f"{type(exc2).__name__}"
        else:
            err_msg = f"{type(exc).__name__}"

    return {
        "allowed": True,
        "requestedCount": target_n,
        "count": len(sparks),
        "topicHint": hint,
        "sparks": sparks,
        "error": err_msg,
        "guidance": (
            "本局科幻脑洞盲盒已抽取完毕（限 1 次）。多抽几篇仅用于扩大挑选面，严禁为了“不浪费”把抽到的多篇硬凑在一起，"
            "更严禁照抄原故事的未来/太空外壳或人名：短团与标准团最多只取 1 个核心点子“去科幻壳”降维缝合；"
            "仅长篇沙盒在两项点子逻辑天然互补时才可合并最多 2 个（没有合适组合绝不硬缝）；若均不契合请直接全部舍弃。"
        ),
    }


# =========================================================================
# Structured 4-Dimensional Anti-Repeat Play History (`history.json` + `history.txt`)
# =========================================================================

def _structured_history_path(history_file: Path) -> Path:
    return history_file.with_suffix(".json")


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
            if meta.get("status") == "prequel":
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


def read_structured_history(
    history_file: Path,
    max_recent: int = 8,
    exclude_campaign_id: str = "",
) -> dict[str, Any]:
    legacy_text = ""
    if history_file.exists():
        legacy_text = history_file.read_text(encoding="utf-8").strip()
    legacy_lines = [ln.strip() for ln in legacy_text.splitlines() if ln.strip()]

    json_path = _structured_history_path(history_file)
    records: list[dict[str, Any]] = []
    if json_path.exists():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                records = [r for r in raw if isinstance(r, dict)]
        except Exception:
            records = []

    sibling_saves = _scan_sibling_campaigns_for_avoidance(
        history_file, exclude_campaign_id=exclude_campaign_id
    )
    recent = records[-max_recent:]
    avoid_dimensions = {
        "recent_regions": [r["region"] for r in recent if r.get("region")]
        + [s["era"] for s in sibling_saves if s.get("era")],
        "recent_decades": [r["decade"] for r in recent if r.get("decade")],
        "recent_settings": [r["settingType"] for r in recent if r.get("settingType")]
        + [s["title"] for s in sibling_saves if s.get("title")],
        "recent_anomalies": [r["anomalyType"] for r in recent if r.get("anomalyType")],
        "recent_conflicts": [r["conflictStructure"] for r in recent if r.get("conflictStructure")],
        "used_spark_titles": [t for r in records for t in (r.get("sparkTitles") or []) if t],
    }
    return {
        "history": legacy_text,
        "count": max(len(legacy_lines), len(records), len(sibling_saves)),
        "structured_records": recent,
        "existing_local_campaigns": sibling_saves,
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
        "summary": clean_line,
        "region": region.strip(),
        "decade": decade.strip(),
        "settingType": setting_type.strip(),
        "anomalyType": anomaly_type.strip(),
        "conflictStructure": conflict_structure.strip(),
        "sparkTitles": [str(t).strip() for t in (spark_titles or []) if str(t).strip()],
    }
    records.append(entry)
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"appended": True, "line": clean_line, "record": entry}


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
