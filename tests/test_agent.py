"""Tests for the LLM agent classification layer, URL validation, and learned overrides."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agent import (
    call_configured_llm,
    parse_agent_response,
    record_learned_override,
    refine_with_agent,
    sanitize_folder_name,
    validate_endpoint_url,
)
from src.classifier import ClassificationResult, DEFAULT_CONFIG, build_smartsort_default_config, load_config
from src.inspector import FileInspection
from src.planner import build_plan


class AgentTests(unittest.TestCase):
    def test_sanitize_folder_name_prevents_traversal(self) -> None:
        self.assertEqual(sanitize_folder_name("../Evil/Path"), "_Evil_Path")
        self.assertEqual(sanitize_folder_name(".."), "Needs_Review")
        self.assertEqual(sanitize_folder_name("  My_Folder  "), "My_Folder")

    def test_validate_endpoint_url_rejects_file_and_remote_http(self) -> None:
        self.assertEqual(validate_endpoint_url("https://api.openai.com/v1").scheme, "https")
        self.assertEqual(validate_endpoint_url("http://localhost:11434/v1").scheme, "http")
        self.assertEqual(validate_endpoint_url("http://127.0.0.1:11434/v1").scheme, "http")
        with self.assertRaises(ValueError):
            validate_endpoint_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            validate_endpoint_url("http://example.com/v1")

    def test_refine_with_mock_llm_only_runs_on_ambiguous_items(self) -> None:
        items = [
            FileInspection(Path("/tmp/mystery.pdf"), "mystery.pdf", False, 500, ".pdf", "h1", snippet="Acme Invoice"),
            FileInspection(Path("/tmp/known.jpg"), "known.jpg", False, 500, ".jpg", "h2"),
        ]
        initial = {
            "mystery.pdf": ClassificationResult("Needs_Review", 0.35, "fallback", "fallback"),
            "known.jpg": ClassificationResult("Photos", 0.9, "rule", "rule"),
        }
        calls = []

        def fake_llm(prompt: str, llm_cfg: dict) -> str:
            calls.append(prompt)
            return json.dumps([
                {
                    "name": "mystery.pdf",
                    "target_folder": "Acme_Invoices",
                    "confidence": 0.92,
                    "reason": "Invoice from Acme",
                }
            ])

        refined, warnings = refine_with_agent(
            items=items,
            initial_results=initial,
            existing_folders=["Photos"],
            mode="downloads",
            config=DEFAULT_CONFIG,
            llm_caller=fake_llm,
        )
        self.assertEqual(warnings, [])
        self.assertEqual(len(calls), 1)
        self.assertIn("mystery.pdf", calls[0])
        self.assertNotIn("known.jpg", calls[0])
        self.assertEqual(refined["mystery.pdf"].target_folder, "Acme_Invoices")
        self.assertEqual(refined["mystery.pdf"].source, "agent")

    def test_parse_agent_response_strips_markdown_fences(self) -> None:
        raw = '```json\n[{"name": "a.pdf", "target_folder": "Tax_and_Legal", "confidence": 0.9, "reason": "tax"}]\n```'
        parsed = parse_agent_response(raw)
        self.assertEqual(parsed["a.pdf"].target_folder, "Tax_and_Legal")

    def test_record_learned_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            record_learned_override(cfg_path, "strange.pdf", "Custom_Bucket")
            loaded = load_config(cfg_path)
            self.assertEqual(loaded["learned_overrides"]["strange.pdf"], "Custom_Bucket")

    def test_smartsort_creates_new_category_and_stays_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Sourdough_Starter.txt").write_text("Flour and water fermentation recipe", encoding="utf-8")
            (root / "User_Created_Folder").mkdir()
            (root / "User_Created_Folder" / "keep.txt").write_text("untouched", encoding="utf-8")

            cfg = build_smartsort_default_config()

            def fake_llm(prompt: str, llm_cfg: dict) -> str:
                self.assertIn("preferred_categories", prompt)
                self.assertIn("fermentation recipe", prompt)
                return json.dumps([
                    {
                        "name": "Sourdough_Starter.txt",
                        "target_folder": "Recipes",
                        "confidence": 0.91,
                        "reason": "Baking recipe based on title and content",
                    }
                ])

            plan = build_plan(root, "downloads", cfg, use_agent=True, llm_caller=fake_llm)
            by_name = {a.name: a for a in plan.actions}
            self.assertEqual(by_name["Sourdough_Starter.txt"].target_folder, "Recipes")
            self.assertEqual(by_name["User_Created_Folder"].action, "keep")

    def test_smartsort_offline_fallback_without_key(self) -> None:
        cfg = build_smartsort_default_config()
        item = FileInspection(
            Path("/tmp/doc1.pdf"),
            "doc1.pdf",
            False,
            512,
            ".pdf",
            "h1",
            snippet="City General Hospital blood test lab report",
        )
        initial = {"doc1.pdf": ClassificationResult("Needs_Review", 0.35, "fallback", "fallback")}
        with patch.dict("os.environ", {}, clear=True):
            refined, warnings = refine_with_agent([item], initial, [], "downloads", cfg)
        self.assertEqual(refined["doc1.pdf"].target_folder, "Health_and_Medical")
        self.assertTrue(warnings)

    def test_multi_provider_dispatch_gemini_openai_and_anthropic(self) -> None:
        captured: list[tuple[str, dict]] = []

        def fake_post_json(url: str, payload: dict, headers: dict, timeout: int = 30) -> dict:
            lowered = {k.lower(): v for k, v in headers.items()}
            captured.append((url, lowered))
            if "generativelanguage.googleapis.com" in url:
                return {"candidates": [{"content": {"parts": [{"text": "[]"}]}}]}
            if "anthropic" in url:
                return {"content": [{"type": "text", "text": "[]"}]}
            return {"choices": [{"message": {"content": "[]"}}]}

        with patch("src.agent._post_json", side_effect=fake_post_json):
            out_gem = call_configured_llm(
                "hi",
                {"provider": "gemini", "model": "gemini-3.8-flash", "api_key": "gm-test"},
            )
            out_oai = call_configured_llm(
                "hi",
                {"provider": "openai", "model": "gpt-4o-mini", "api_key": "sk-test"},
            )
            out_ant = call_configured_llm(
                "hi",
                {"provider": "anthropic", "model": "claude-haiku-4-5", "api_key": "ak-test"},
            )

        self.assertEqual(out_gem, "[]")
        self.assertEqual(out_oai, "[]")
        self.assertEqual(out_ant, "[]")
        self.assertNotIn("gm-test", captured[0][0])
        self.assertEqual(captured[0][1]["x-goog-api-key"], "gm-test")
        self.assertTrue(captured[1][0].endswith("/chat/completions"))
        self.assertEqual(captured[1][1]["authorization"], "Bearer sk-test")
        self.assertEqual(captured[2][0], "https://api.anthropic.com/v1/messages")
        self.assertEqual(captured[2][1]["x-api-key"], "ak-test")


if __name__ == "__main__":
    unittest.main()
