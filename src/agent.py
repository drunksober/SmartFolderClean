"""Agentic LLM classification layer for ambiguous or novel files."""

from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Callable

from src.classifier import ClassificationResult
from src.inspector import FileInspection

LLMCaller = Callable[[str, dict], str]

SYSTEM_INSTRUCTIONS = """You are an intelligent file organization agent.
Given a batch of files/folders with extracted metadata and text snippets, and the existing target folder taxonomy, assign each item to the most appropriate folder name.

Rules:
0. NEVER delete, remove, or discard any file — every file must only be moved to a folder or kept in place.
1. Payslips MUST go to <CompanyName>_Payslips (e.g. Acme_Payslips) if a company is identifiable, otherwise Payslips.
2. Photos go together in Photos; WhatsApp photos/videos go separately in WhatsApp_Media.
3. Reuse existing folder names from the provided taxonomy whenever a file fits.
4. Keep folder names clean (Letters, digits, underscores, or spaces matching existing folders; no path separators or '..').
5. If an item truly cannot be determined, set target_folder to "Needs_Review" and confidence <= 0.4.

Respond with a JSON array of objects, one per item:
[{"name": "<exact filename>", "target_folder": "<folder>", "confidence": 0.0-1.0, "reason": "<short reason>"}]
"""

SMARTSORT_SYSTEM_INSTRUCTIONS = """You are SmartSort, an intelligent personal file organization assistant.
For each file or folder, inspect its title (`name`), extracted file contents (`snippet`), archive/folder items (`children`), and download source (`source_domains`).

Rules:
0. NEVER delete, remove, or discard any file — every file must only be moved to a folder or kept in place.
1. First, check if the item clearly fits one of the user's `preferred_categories` or `existing_folders` and reuse that exact folder name.
2. If the item does NOT fit any listed category or existing folder, CREATE a clear, intuitive, descriptive Title_Case folder name using underscores (e.g., Recipes, Wedding_Planning, Design_Assets, Home_Renovation, Music_and_Audio, Contracts_and_Legal, Kids_School). Do NOT force unrelated items into mismatched categories or dump understandable items into Needs_Review.
3. Keep folder names clean (letters, digits, underscores, or spaces; never path separators or '..').
4. Only use "Needs_Review" (confidence <= 0.4) when both the filename and content are genuinely opaque or unreadable (e.g., random hash names with no text).

Respond with a JSON array of objects, one per item:
[{"name": "<exact filename>", "target_folder": "<folder>", "confidence": 0.0-1.0, "reason": "<short reason>"}]
"""

DEFAULT_PROVIDER_MODELS = {
    "gemini": "gemini-3.8-flash",
    "openai": "gpt-4o-mini",
    "openai_compatible": "gpt-4o-mini",
    "anthropic": "claude-haiku-4-5",
}

DEFAULT_PROVIDER_ENVS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openai_compatible": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

OFFLINE_SMARTSORT_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("Finance_and_Bills", ("invoice", "bank", "statement", "credit card", "bill", "neft", "upi", "payment", "salary", "payslip")),
    ("Tax_and_Legal", ("tax", "itr", "form 16", "agreement", "contract", "nda", "lease", "legal")),
    ("Travel_and_Bookings", ("flight", "boarding", "hotel", "itinerary", "booking", "visa", "ticket", "airbnb", "train")),
    ("Health_and_Medical", ("prescription", "lab report", "medical", "hospital", "clinic", "diagnosis", "doctor", "pharmacy")),
    ("Identity_and_KYC", ("passport", "aadhar", "aadhaar", "pan card", "driving license", "kyc", "voter")),
    ("Shopping_and_Receipts", ("receipt", "order confirmation", "warranty", "amazon", "shipment")),
    ("Study_and_Reading", ("syllabus", "lecture", "notes", "course", "assignment", "ebook", "research", "chapter")),
    ("Resumes", ("resume", "curriculum vitae", "cv ")),
]

LOCAL_HTTP_HOSTS = {"localhost", "127.0.0.1", "::1"}


def resolve_api_key(llm_config: dict) -> str:
    """Resolve an LLM API key from explicit config or environment variables."""
    direct = str(llm_config.get("api_key", "") or "").strip()
    if direct:
        return direct
    provider = str(llm_config.get("provider", "gemini")).lower()
    env_name = str(llm_config.get("api_key_env") or DEFAULT_PROVIDER_ENVS.get(provider, "GEMINI_API_KEY"))
    val = os.environ.get(env_name, "").strip()
    if val:
        return val
    default_env = DEFAULT_PROVIDER_ENVS.get(provider)
    if default_env and default_env != env_name:
        return os.environ.get(default_env, "").strip()
    return ""


def sanitize_folder_name(name: str) -> str:
    """Normalize a proposed folder name and prevent path traversal."""
    cleaned = name.strip().replace("/", "_").replace("\\", "_")
    cleaned = re.sub(r"^\.+", "", cleaned).strip()
    if not cleaned or cleaned in {".", ".."}:
        return "Needs_Review"
    return cleaned


def validate_endpoint_url(url: str) -> urllib.parse.ParseResult:
    """Ensure LLM endpoints only use HTTPS (or HTTP strictly on localhost)."""
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError(f"Invalid endpoint URL (missing host): {url}")
    if scheme == "https":
        return parsed
    if scheme == "http" and host in LOCAL_HTTP_HOSTS:
        return parsed
    raise ValueError(f"Disallowed endpoint URL scheme {scheme!r} for host {host!r}; HTTPS is required.")


def _post_json(url: str, payload: dict, headers: dict[str, str], timeout: int = 30) -> dict:
    """POST JSON using http.client after strict HTTPS/localhost URL validation."""
    parsed = validate_endpoint_url(url)
    host = parsed.hostname or ""
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    conn_cls = http.client.HTTPSConnection if parsed.scheme.lower() == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port=parsed.port, timeout=timeout)
    try:
        conn.request(
            "POST",
            path,
            body=json.dumps(payload).encode("utf-8"),
            headers=headers,
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        if resp.status >= 400:
            raise RuntimeError(f"LLM HTTP {resp.status}: {raw[:200]}")
        return json.loads(raw)
    finally:
        conn.close()


def call_gemini_llm(
    prompt: str,
    llm_config: dict,
    system_instructions: str = SYSTEM_INSTRUCTIONS,
) -> str:
    """Call the Gemini generateContent REST API using header auth."""
    api_key = resolve_api_key(llm_config)
    if not api_key:
        raise RuntimeError("Gemini API key is not configured")

    model = str(llm_config.get("model") or DEFAULT_PROVIDER_MODELS["gemini"]).strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        raise ValueError(f"Invalid Gemini model identifier: {model!r}")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": system_instructions}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    data = _post_json(
        url,
        payload,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )
    candidates = data.get("candidates", [])
    if not candidates:
        return "[]"
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


def call_openai_llm(
    prompt: str,
    llm_config: dict,
    system_instructions: str = SYSTEM_INSTRUCTIONS,
) -> str:
    """Call OpenAI or an OpenAI-compatible chat completions endpoint."""
    api_key = resolve_api_key(llm_config)
    base_url = str(llm_config.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    parsed = validate_endpoint_url(base_url)
    is_local = (parsed.hostname or "").lower() in LOCAL_HTTP_HOSTS
    if not api_key and not is_local:
        raise RuntimeError("OpenAI API key is not configured")

    model = llm_config.get("model") or DEFAULT_PROVIDER_MODELS["openai"]
    url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_instructions},
            {"role": "user", "content": prompt},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = _post_json(url, payload, headers=headers)
    choices = data.get("choices", [])
    if not choices:
        return "[]"
    return str(choices[0].get("message", {}).get("content", "[]"))


def call_anthropic_llm(
    prompt: str,
    llm_config: dict,
    system_instructions: str = SYSTEM_INSTRUCTIONS,
) -> str:
    """Call the Anthropic Messages REST API."""
    api_key = resolve_api_key(llm_config)
    if not api_key:
        raise RuntimeError("Anthropic API key is not configured")

    model = llm_config.get("model") or DEFAULT_PROVIDER_MODELS["anthropic"]
    url = "https://api.anthropic.com/v1/messages"
    payload = {
        "model": model,
        "max_tokens": 2048,
        "temperature": 0.1,
        "system": system_instructions,
        "messages": [{"role": "user", "content": prompt}],
    }
    data = _post_json(
        url,
        payload,
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
    )
    blocks = data.get("content", [])
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def call_configured_llm(
    prompt: str,
    llm_config: dict,
    system_instructions: str = SYSTEM_INSTRUCTIONS,
) -> str:
    """Dispatch to Gemini, OpenAI/compatible, or Anthropic based on llm_config['provider']."""
    provider = str(llm_config.get("provider", "gemini")).lower()
    if provider in {"openai", "openai_compatible"}:
        return call_openai_llm(prompt, llm_config, system_instructions=system_instructions)
    if provider in {"anthropic", "claude"}:
        return call_anthropic_llm(prompt, llm_config, system_instructions=system_instructions)
    return call_gemini_llm(prompt, llm_config, system_instructions=system_instructions)


def build_agent_prompt(
    items: list[FileInspection],
    existing_folders: list[str],
    mode: str,
    preferred_categories: list[str] | None = None,
) -> str:
    """Build a structured JSON prompt describing ambiguous items and existing taxonomy."""
    payload: dict = {
        "directory_mode": mode,
        "existing_folders": sorted(existing_folders),
        "items_to_classify": [item.to_prompt_dict() for item in items],
    }
    if preferred_categories:
        payload["preferred_categories"] = list(preferred_categories)
    return json.dumps(payload, indent=2)


def _offline_smartsort_fallback(
    items: list[FileInspection],
    results: dict[str, ClassificationResult],
) -> dict[str, ClassificationResult]:
    """Best-effort content/title keyword fallback when SmartSort runs offline without an LLM key."""
    updated = dict(results)
    for item in items:
        cur = updated[item.name]
        if cur.target_folder != "Needs_Review":
            continue
        haystack = " ".join(
            [item.name, item.snippet, " ".join(item.children), " ".join(item.source_domains)]
        ).lower()
        for folder, keywords in OFFLINE_SMARTSORT_KEYWORDS:
            if any(k in haystack for k in keywords):
                updated[item.name] = ClassificationResult(
                    target_folder=folder,
                    confidence=0.72,
                    reason=f"Offline content/title match for {folder}",
                    source="fallback",
                )
                break
    return updated


def parse_agent_response(raw_text: str) -> dict[str, ClassificationResult]:
    """Parse JSON classification results from the LLM response."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("Agent response must be a JSON array")

    results: dict[str, ClassificationResult] = {}
    for entry in data:
        if not isinstance(entry, dict) or "name" not in entry or "target_folder" not in entry:
            continue
        folder = sanitize_folder_name(str(entry["target_folder"]))
        conf = float(entry.get("confidence", 0.7))
        conf = max(0.0, min(1.0, conf))
        reason = str(entry.get("reason", "Classified by LLM agent"))
        results[str(entry["name"])] = ClassificationResult(
            target_folder=folder,
            confidence=conf,
            reason=reason,
            source="agent",
        )
    return results


def refine_with_agent(
    items: list[FileInspection],
    initial_results: dict[str, ClassificationResult],
    existing_folders: list[str],
    mode: str,
    config: dict,
    confidence_threshold: float = 0.75,
    llm_caller: LLMCaller | None = None,
) -> tuple[dict[str, ClassificationResult], list[str]]:
    """Invoke the agentic LLM classifier on low-confidence or unclassified items."""
    llm_cfg = config.get("llm", {})
    warnings: list[str] = []
    final_results = dict(initial_results)

    ambiguous = [
        item
        for item in items
        if (
            final_results[item.name].target_folder is not None
            and (
                final_results[item.name].target_folder == "Needs_Review"
                or final_results[item.name].confidence < confidence_threshold
            )
        )
    ]
    if not ambiguous:
        return final_results, warnings

    if not llm_cfg.get("enabled", True):
        final_results = _offline_smartsort_fallback(ambiguous, final_results)
        return final_results, warnings

    provider = str(llm_cfg.get("provider", "gemini")).lower()
    base_url = str(llm_cfg.get("base_url", "") or "").lower()
    is_local_endpoint = provider in {"openai", "openai_compatible"} and (
        "localhost" in base_url or "127.0.0.1" in base_url
    )
    if llm_caller is None and not resolve_api_key(llm_cfg) and not is_local_endpoint:
        warnings.append(
            f"AI SmartSort skipped (no {provider} API key configured); "
            f"used offline fallback for {len(ambiguous)} item(s)."
        )
        final_results = _offline_smartsort_fallback(ambiguous, final_results)
        return final_results, warnings

    preferred_categories = config.get("smartsort_categories", [])
    known_folders = sorted(
        {
            r.target_folder
            for r in final_results.values()
            if r.target_folder and r.target_folder != "Needs_Review"
        }
        | set(existing_folders)
        | set(preferred_categories or [])
    )

    batch_size = 20
    for idx in range(0, len(ambiguous), batch_size):
        batch = ambiguous[idx : idx + batch_size]
        prompt = build_agent_prompt(
            batch,
            known_folders,
            mode,
            preferred_categories=preferred_categories,
        )
        try:
            if llm_caller is not None:
                raw = llm_caller(prompt, llm_cfg)
            else:
                raw = call_configured_llm(prompt, llm_cfg, system_instructions=SMARTSORT_SYSTEM_INSTRUCTIONS)
            parsed = parse_agent_response(raw)
            for item in batch:
                if item.name in parsed:
                    final_results[item.name] = parsed[item.name]
                    if (
                        parsed[item.name].target_folder != "Needs_Review"
                        and parsed[item.name].target_folder not in known_folders
                    ):
                        known_folders.append(parsed[item.name].target_folder)
        except (
            http.client.HTTPException,
            OSError,
            urllib.error.URLError,
            ValueError,
            RuntimeError,
            KeyError,
            json.JSONDecodeError,
        ) as exc:
            warnings.append(f"Agentic LLM batch failed ({exc}); keeping fallback.")
            final_results = _offline_smartsort_fallback(batch, final_results)

    return final_results, warnings


def record_learned_override(config_path: Path, filename: str, target_folder: str) -> None:
    """Persist a user classification correction into config.json."""
    if config_path.exists():
        data = json.loads(config_path.read_text(encoding="utf-8"))
    else:
        example_path = config_path.parent / "config.example.json"
        data = json.loads(example_path.read_text(encoding="utf-8")) if example_path.exists() else {}

    overrides = data.setdefault("learned_overrides", {})
    overrides[filename] = sanitize_folder_name(target_folder)
    config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
