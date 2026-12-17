#!/usr/bin/env python3
"""Unit tests for OmniRank multi-source real-data model builder."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_models  # noqa: E402


class BuildModelsTest(unittest.TestCase):
  def test_normalize_model_key_strips_provider_and_suffix(self):
    self.assertEqual(
      build_models.normalize_model_key("anthropic/claude-3.5-sonnet:beta"),
      "claude-3.5-sonnet",
    )
    self.assertEqual(
      build_models.normalize_model_key("deepseek/deepseek-r1:free"),
      "deepseek-r1",
    )
    self.assertEqual(
      build_models.normalize_model_key("openai/chatgpt-4o-latest"),
      "gpt-4o",
    )

  def test_eligible_models_keeps_unbenchmarked_and_dedupes_batch(self):
    catalog = [
      {"id": "openai/gpt-4o", "pricing": {"prompt": "0.0000025", "completion": "0.00001"}},
      {"id": "openai/gpt-4o:batch", "pricing": {"prompt": "0.00000125", "completion": "0.000005"}},
      {"id": "mistralai/mistral-small", "pricing": {"prompt": "0.0000002", "completion": "0.0000006"}},
    ]
    eligible = build_models.eligible_models(catalog)
    ids = [m["id"] for m in eligible]
    self.assertEqual(ids, ["openai/gpt-4o", "mistralai/mistral-small"])

  def test_parse_lmarena_scores_picks_latest_date(self):
    payload = {
      "20261101": {"text": {"overall": {"gpt-4o": {"rating": 1250.0}}}},
      "20261128": {
        "text": {
          "overall": {"gpt-4o": {"rating": 1288.4}},
          "coding": {"gpt-4o": {"rating": 1310.2}},
        }
      },
    }
    parsed = build_models.parse_lmarena_scores(payload)
    self.assertEqual(parsed["gpt-4o"]["lmarenaElo"], 1288.4)
    self.assertEqual(parsed["gpt-4o"]["lmarenaCodingElo"], 1310.2)

  def test_parse_livebench_csv(self):
    csv_text = (
      "model,Global Average,Coding Average,Reasoning\n"
      "claude-3.5-sonnet,64.25,71.40,60.1\n"
      "gpt-4o,61.8,65.0,59.5\n"
    )
    parsed = build_models.parse_livebench_csv(csv_text)
    self.assertEqual(parsed["claude-3.5-sonnet"]["livebenchAvg"], 64.25)
    self.assertEqual(parsed["claude-3.5-sonnet"]["livebenchCoding"], 71.4)
    self.assertEqual(parsed["gpt-4o"]["livebenchAvg"], 61.8)

  def test_merge_external_stats_and_no_fabrication_for_unbenchmarked(self):
    unbench_model = {
      "id": "acme/unbenchmarked-model",
      "name": "Acme: Unbenchmarked",
      "context_length": 131072,
      "pricing": {"prompt": "0.000001", "completion": "0.000002", "input_cache_read": "0"},
    }
    entry = build_models.normalized_from_catalog(unbench_model)
    build_models.merge_external_stats(entry, {}, {}, {})
    row = build_models.build_row(entry, "2026-12-04")
    self.assertEqual(row["hasBenchmark"], "no")
    self.assertEqual(row["valueDisplay"], "—")
    self.assertNotIn("omniValueScore", row)
    self.assertNotIn("aaComposite", row)
    self.assertEqual(row["contextLength"], 131072)
    self.assertEqual(row["sources"], "openrouter")

  def test_merge_external_stats_multi_source(self):
    model = {
      "id": "openai/gpt-4o",
      "name": "OpenAI: GPT-4o",
      "context_length": 128000,
      "pricing": {"prompt": "0.0000025", "completion": "0.00001", "input_cache_read": "0.00000125"},
      "benchmarks": {"artificial_analysis": {"intelligence_index": 40.0}},
    }
    entry = build_models.normalized_from_catalog(model)
    lmarena = {"gpt-4o": {"lmarenaElo": 1288.4}}
    livebench = {"gpt-4o": {"livebenchAvg": 61.8, "livebenchCoding": 65.0}}
    aa_enrich = {"gpt-4o": {"aa": {"coding_index": 44.0}, "tokensPerSec": 110.5}}
    build_models.merge_external_stats(entry, lmarena, livebench, aa_enrich)
    row = build_models.build_row(entry, "2026-12-04")
    self.assertEqual(row["hasBenchmark"], "yes")
    self.assertEqual(row["lmarenaElo"], 1288.4)
    self.assertEqual(row["livebenchAvg"], 61.8)
    self.assertEqual(row["aaCoding"], 44.0)
    self.assertEqual(row["tokensPerSec"], 110.5)
    self.assertEqual(row["sources"], "openrouter, aa, lmarena, livebench")
    self.assertIsNotNone(row["omniValueScore"])

  def test_offline_snapshot_build(self):
    rows = build_models.build(use_live=False)
    self.assertEqual(len(rows), len(build_models.SNAPSHOT_MODELS))
    self.assertTrue(all(r["hasBenchmark"] == "yes" for r in rows))


if __name__ == "__main__":
  unittest.main()
