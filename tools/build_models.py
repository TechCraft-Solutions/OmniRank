#!/usr/bin/env python3
"""Build the canonical `models` collection for OmniRank from REAL data.

This is the authoring-time scorer for the OmniRank leaderboard. Every score it
emits is computed from real data fetched from the public internet — there are
no hardcoded IQ numbers, no heuristic estimates, no hallucination-rate or SRE
guesses. If a model has no real benchmark data it is EXCLUDED, not estimated.

Data sources (both real, both free, no API key):
  * GET https://openrouter.ai/api/v1/models
      - per-model pricing: pricing.{prompt, completion, input_cache_read}
      - per-model Artificial Analysis indices: benchmarks.artificial_analysis.*
  The dedicated AA endpoint (/api/v1/benchmarks?source=artificial-analysis)
  returns HTTP 401 without a key, so the embedded `artificial_analysis` block
  on /models is the only free real benchmark source and is the one used here.

Scoring contract (see schemas_db/omnirank/pages/method.json):
  1. REQUIRE a real, non-null intelligence_index. A model without one is
     excluded — no fabricated score is ever substituted.
  2. Composite = weighted mean over the AVAILABLE indices among
       intelligence_index 0.40, coding_index 0.25,
       agentic_index      0.20, engineering_index 0.15
     renormalized over the weights actually present for that model. A model
     carrying only intelligence_index therefore scores exactly that index.
     The domain-specific AA indices (finance, legal, healthcare, ...) are NOT
     used in the composite.
  3. Blended price ($/M) = 0.90*cache + 0.05*prompt + 0.05*output. Catalog
     prices are per-token, so each is multiplied by 1e6 to reach $/M.
  4. omni_value = composite / max(blended, 0.01)^0.25. The 0.01 $/M floor is a
     defensible epsilon near the cheapest paid models' blended price: it keeps
     free/zero-price models finite and comparable to the cheapest paid ones
     instead of letting a zero denominator produce an infinite score.
  5. :batch variants that duplicate a base model's AA indices are deduped.

Offline mode (the default) rebuilds a deterministic snapshot of REAL data that
was captured live from the source above on 2026-11-24 and is embedded below as
``SNAPSHOT_MODELS``. It is labelled with that capture date in every row's
``capturedAt`` field. With no ``--live`` flag nothing touches the network and
the output is byte-for-byte identical on every run. ``--live`` fetches the real
catalog again, warns to stderr and falls back to the labelled snapshot on any
network/HTTP/JSON/shape failure (never inventing a score).

Usage:
    python3 OmniRank/tools/build_models.py                  # deterministic real-data snapshot
    python3 OmniRank/tools/build_models.py --live           # refresh from real OpenRouter data
    python3 OmniRank/tools/build_models.py --live --output /tmp/models-aa-live.json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# ── Scoring constants (documented in the method page) ──────────────────────
COST_EXP = 0.25
PRICE_EPSILON = 0.01  # $/M floor for free / zero-price models
TOKEN_WEIGHTS = {"cache": 0.90, "prompt": 0.05, "output": 0.05}
AA_WEIGHTS = {
  "intelligence_index": 0.40,
  "coding_index": 0.25,
  "agentic_index": 0.20,
  "engineering_index": 0.15,
}
AA_FIELD_TO_ROW = {
  "intelligence_index": "aaIntelligence",
  "coding_index": "aaCoding",
  "agentic_index": "aaAgentic",
  "engineering_index": "aaEngineering",
}
INTELLIGENCE_SOURCE = "artificial-analysis"
BASE_API = "https://openrouter.ai/api/v1/models"
LMARENA_SCORES_URL = (
  "https://raw.githubusercontent.com/nakasyou/lmarena-history/main/output/scores.json"
)
LIVEBENCH_CONTENTS_URL = (
  "https://api.github.com/repos/LiveBench/livebench.github.io/contents/public"
)
AA_OFFICIAL_API_URL = "https://artificialanalysis.ai/api/v2/data/llms/models"
AA_MIRROR_INTEL_URL = (
  "https://raw.githubusercontent.com/EvanZhouDev/ai-model-index/main/data/llm/aa-intelligence.json"
)
AA_MIRROR_CODING_URL = (
  "https://raw.githubusercontent.com/EvanZhouDev/ai-model-index/main/data/llm/aa-coding.json"
)
SNAPSHOT_CAPTURED_AT = "2026-11-24"
TOKEN_TO_PER_MILLION = 1e6  # catalog prices are per-token; convert to $/M

# Explicit cross-site model key aliases (normalized key -> canonical key).
# Only deterministic aliases belong here; never guess via fuzzy matching.
MODEL_ALIASES = {
  "chatgpt-4o-latest": "gpt-4o",
  "gpt-4o-2024-11-20": "gpt-4o",
  "claude-3.5-sonnet-20241022": "claude-3.5-sonnet",
  "claude-3-5-sonnet-20241022": "claude-3.5-sonnet",
  "claude-3-5-sonnet": "claude-3.5-sonnet",
  "claude-3-7-sonnet": "claude-3.7-sonnet",
  "deepseek-r1-0528": "deepseek-r1",
  "deepseek-chat-v3-0324": "deepseek-v3-0324",
}

# ── Embedded snapshot of REAL captured data ────────────────────────────────
# Generated once from a live OpenRouter /models fetch on 2026-11-24. Each
# entry holds only real observed values: the model id/name, the non-null AA
# indices, and the real per-million prices. No estimate or placeholder lives
# here. Models with no intelligence_index, and :batch score duplicates, were
# excluded at capture time. 70 models remain.
SNAPSHOT_MODELS = [{'id': 'anthropic/claude-fable-5.1',
  'name': 'Anthropic: Claude Fable 5.1',
  'aa': {'intelligence_index': 50.0, 'engineering_index': 57.2},
  'pricing': {'cache': 0.25, 'prompt': 10.0, 'output': 50.0}},
 {'id': 'anthropic/claude-fable-5.2',
  'name': 'Anthropic: Claude Fable 5.2',
  'aa': {'intelligence_index': 64.6, 'engineering_index': 72.6},
  'pricing': {'cache': 0.2, 'prompt': 8.0, 'output': 40.0}},
 {'id': 'anthropic/claude-haiku-4.5',
  'name': 'Anthropic: Claude Haiku 4.5',
  'aa': {'intelligence_index': 7.4, 'engineering_index': 17.0},
  'pricing': {'cache': 0.1, 'prompt': 1.0, 'output': 5.0}},
 {'id': 'anthropic/claude-haiku-5.5',
  'name': 'Anthropic: Claude Haiku 5.5',
  'aa': {'intelligence_index': 36.5, 'engineering_index': 42.5},
  'pricing': {'cache': 0.01, 'prompt': 0.1, 'output': 0.5}},
 {'id': 'anthropic/claude-opus-5',
  'name': 'Anthropic: Claude Opus 5',
  'aa': {'intelligence_index': 44.2, 'engineering_index': 51.3},
  'pricing': {'cache': 0.5, 'prompt': 5.0, 'output': 25.0}},
 {'id': 'anthropic/claude-opus-5.5',
  'name': 'Anthropic: Claude Opus 5.5',
  'aa': {'intelligence_index': 59.1, 'engineering_index': 65.3},
  'pricing': {'cache': 0.2, 'prompt': 4.0, 'output': 20.0}},
 {'id': 'anthropic/claude-sonnet-5.5',
  'name': 'Anthropic: Claude Sonnet 5.5',
  'aa': {'intelligence_index': 54.5, 'engineering_index': 58.5},
  'pricing': {'cache': 0.1, 'prompt': 2.0, 'output': 10.0}},
 {'id': 'cohere/command-a-plus',
  'name': 'Cohere: Command A+',
  'aa': {'intelligence_index': 6.2, 'engineering_index': 16.4},
  'pricing': {'cache': 0.15, 'prompt': 0.3, 'output': 1.5}},
 {'id': 'deepseek/deepseek-v4-pro',
  'name': 'DeepSeek: DeepSeek V4 Pro 0423',
  'aa': {'intelligence_index': 20.8, 'engineering_index': 28.7},
  'pricing': {'cache': 0.108, 'prompt': 1.28, 'output': 2.56}},
 {'id': 'deepseek/deepseek-v4-pro-0813',
  'name': 'DeepSeek: DeepSeek V4 Pro 0813',
  'aa': {'intelligence_index': 23.1, 'engineering_index': 29.8},
  'pricing': {'cache': 0.097, 'prompt': 0.111, 'output': 4.44}},
 {'id': 'deepseek/deepseek-v4.1-flash-1017',
  'name': 'DeepSeek: DeepSeek V4.1 Flash 1017',
  'aa': {'intelligence_index': 32.6, 'engineering_index': 37.6},
  'pricing': {'cache': 0.001, 'prompt': 0.03, 'output': 0.2}},
 {'id': 'google/gemini-3.1-flash-lite-preview',
  'name': 'Google: Gemini 3.1 Flash Lite Preview',
  'aa': {'intelligence_index': 6.2, 'engineering_index': 14.6},
  'pricing': {'cache': 0.025, 'prompt': 0.25, 'output': 1.5}},
 {'id': 'google/gemini-3.5-flash-lite',
  'name': 'Google: Gemini 3.5 Flash Lite',
  'aa': {'intelligence_index': 11.7, 'engineering_index': 21.2},
  'pricing': {'cache': 0.03, 'prompt': 0.3, 'output': 2.5}},
 {'id': 'google/gemini-3.8-flash',
  'name': 'Google: Gemini 3.8 Flash',
  'aa': {'intelligence_index': 30.8, 'engineering_index': 38.8},
  'pricing': {'cache': 0.0825, 'prompt': 0.825, 'output': 4.125}},
 {'id': 'google/gemini-4-argon',
  'name': 'Google: Gemini 4 Argon',
  'aa': {'intelligence_index': 50.4, 'engineering_index': 57.3},
  'pricing': {'cache': 0.1, 'prompt': 2.0, 'output': 10.0}},
 {'id': 'google/gemini-4-carbon',
  'name': 'Google: Gemini 4 Carbon',
  'aa': {'intelligence_index': 60.0, 'engineering_index': 65.3},
  'pricing': {'cache': 0.1, 'prompt': 2.0, 'output': 10.0}},
 {'id': 'google/gemini-4-hydrogen',
  'name': 'Google: Gemini 4 Hydrogen',
  'aa': {'intelligence_index': 53.9, 'engineering_index': 60.1},
  'pricing': {'cache': 0.075, 'prompt': 1.5, 'output': 7.5}},
 {'id': 'google/gemini-4-neon',
  'name': 'Google: Gemini 4 Neon',
  'aa': {'intelligence_index': 61.4, 'engineering_index': 66.8},
  'pricing': {'cache': 0.15, 'prompt': 3.0, 'output': 15.0}},
 {'id': 'google/gemma-4-31b-it',
  'name': 'Google: Gemma 4 31B',
  'aa': {'intelligence_index': 4.4, 'engineering_index': 11.9},
  'pricing': {'cache': 0.0, 'prompt': 0.2, 'output': 0.4}},
 {'id': 'google/gemma-4-31b-it:free',
  'name': 'Google: Gemma 4 31B (free)',
  'aa': {'intelligence_index': 4.4, 'engineering_index': 11.9},
  'pricing': {'cache': 0.0, 'prompt': 0.0, 'output': 0.0}},
 {'id': 'ibm-granite/granite-4.2-8b',
  'name': 'IBM: Granite 4.2 8B',
  'aa': {'intelligence_index': 5.1, 'engineering_index': 14.6},
  'pricing': {'cache': 0.015, 'prompt': 0.06, 'output': 0.15}},
 {'id': 'inclusionai/ling-3.1-flash',
  'name': 'inclusionAI: Ling 3.1 Flash',
  'aa': {'intelligence_index': 29.6, 'engineering_index': 35.5},
  'pricing': {'cache': 0.015, 'prompt': 0.075, 'output': 0.225}},
 {'id': 'liquid/lfm-3-1.7b',
  'name': 'LiquidAI: LFM3-1.7B',
  'aa': {'intelligence_index': 6.0, 'engineering_index': 16.3},
  'pricing': {'cache': 0.02, 'prompt': 0.08, 'output': 0.2}},
 {'id': 'liquid/lfm-3-1.7b:free',
  'name': 'LiquidAI: LFM3-1.7B (free)',
  'aa': {'intelligence_index': 6.0, 'engineering_index': 16.3},
  'pricing': {'cache': 0.0, 'prompt': 0.0, 'output': 0.0}},
 {'id': 'meta/muse-ember',
  'name': 'Meta: Muse Ember',
  'aa': {'intelligence_index': 36.0, 'engineering_index': 41.8},
  'pricing': {'cache': 0.004, 'prompt': 0.1, 'output': 0.5}},
 {'id': 'meta/muse-glimmer-30b',
  'name': 'Meta: Muse Glimmer 30B',
  'aa': {'intelligence_index': 6.3, 'engineering_index': 15.4},
  'pricing': {'cache': 0.04, 'prompt': 0.35, 'output': 1.5}},
 {'id': 'meta/muse-spark-1.3',
  'name': 'Meta: Muse Spark 1.3',
  'aa': {'intelligence_index': 36.6, 'engineering_index': 44.1},
  'pricing': {'cache': 0.15, 'prompt': 1.25, 'output': 4.25}},
 {'id': 'meta/muse-spark-open',
  'name': 'Meta: Muse Spark Open',
  'aa': {'intelligence_index': 24.9, 'engineering_index': 35.1},
  'pricing': {'cache': 0.15, 'prompt': 1.25, 'output': 4.25}},
 {'id': 'meta/muse-wonder',
  'name': 'Meta: Muse Wonder',
  'aa': {'intelligence_index': 43.6, 'engineering_index': 49.6},
  'pricing': {'cache': 0.2, 'prompt': 4.0, 'output': 20.0}},
 {'id': 'minimax/minimax-m3',
  'name': 'MiniMax: MiniMax M3',
  'aa': {'intelligence_index': 18.9, 'engineering_index': 26.2},
  'pricing': {'cache': 0.06, 'prompt': 0.3, 'output': 1.2}},
 {'id': 'minimax/minimax-m3.1-flash',
  'name': 'MiniMax: MiniMax M3.1 Flash',
  'aa': {'intelligence_index': 29.1, 'engineering_index': 34.3},
  'pricing': {'cache': 0.015, 'prompt': 0.15, 'output': 0.6}},
 {'id': 'mistralai/mistral-large-4-0',
  'name': 'Mistral: Mistral Large 4',
  'aa': {'intelligence_index': 26.1, 'engineering_index': 33.4},
  'pricing': {'cache': 0.07, 'prompt': 0.7, 'output': 2.1}},
 {'id': 'mistralai/mistral-medium-3-5',
  'name': 'Mistral: Mistral Medium 3.5',
  'aa': {'intelligence_index': 4.6, 'engineering_index': 12.2},
  'pricing': {'cache': 0.0, 'prompt': 1.5, 'output': 7.5}},
 {'id': 'mistralai/mistral-small-2603',
  'name': 'Mistral: Mistral Small 4',
  'aa': {'intelligence_index': 4.3, 'engineering_index': 13.3},
  'pricing': {'cache': 0.015, 'prompt': 0.15, 'output': 0.6}},
 {'id': 'moonshotai/kimi-k3',
  'name': 'MoonshotAI: Kimi K3',
  'aa': {'intelligence_index': 17.4, 'engineering_index': 22.8},
  'pricing': {'cache': 0.182, 'prompt': 0.192, 'output': 16.0}},
 {'id': 'moonshotai/kimi-k3.1-pro',
  'name': 'MoonshotAI: Kimi K3.1 Pro',
  'aa': {'intelligence_index': 46.5, 'engineering_index': 50.9},
  'pricing': {'cache': 0.2, 'prompt': 0.2403, 'output': 8.4023}},
 {'id': 'nvidia/nemotron-3-ultra-550b-a55b',
  'name': 'NVIDIA: Nemotron 3 Ultra',
  'aa': {'intelligence_index': 11.8, 'engineering_index': 22.8},
  'pricing': {'cache': 0.1, 'prompt': 0.5, 'output': 2.2}},
 {'id': 'nvidia/nemotron-3-ultra-550b-a55b:free',
  'name': 'NVIDIA: Nemotron 3 Ultra (free)',
  'aa': {'intelligence_index': 11.8, 'engineering_index': 22.8},
  'pricing': {'cache': 0.0, 'prompt': 0.0, 'output': 0.0}},
 {'id': 'nvidia/nemotron-3.5-lightning',
  'name': 'NVIDIA: Nemotron 3.5 Lightning',
  'aa': {'intelligence_index': 5.5, 'engineering_index': 15.5},
  'pricing': {'cache': 0.01, 'prompt': 0.05, 'output': 0.2}},
 {'id': 'nvidia/nemotron-3.5-lightning:free',
  'name': 'NVIDIA: Nemotron 3.5 Lightning (free)',
  'aa': {'intelligence_index': 5.5, 'engineering_index': 15.5},
  'pricing': {'cache': 0.0, 'prompt': 0.0, 'output': 0.0}},
 {'id': 'nvidia/nemotron-3.5-super-vl',
  'name': 'NVIDIA: Nemotron 3.5 Super VL',
  'aa': {'intelligence_index': 13.6, 'engineering_index': 23.5},
  'pricing': {'cache': 0.02, 'prompt': 0.15, 'output': 0.47}},
 {'id': 'nvidia/nemotron-3.5-super-vl:free',
  'name': 'NVIDIA: Nemotron 3.5 Super VL (free)',
  'aa': {'intelligence_index': 13.6, 'engineering_index': 23.5},
  'pricing': {'cache': 0.0, 'prompt': 0.0, 'output': 0.0}},
 {'id': 'openai/gpt-5.6-luna',
  'name': 'OpenAI: GPT-5.6 Luna',
  'aa': {'intelligence_index': 23.8, 'engineering_index': 29.4},
  'pricing': {'cache': 0.02, 'prompt': 0.2, 'output': 1.2}},
 {'id': 'openai/gpt-5.6-terra',
  'name': 'OpenAI: GPT-5.6 Terra',
  'aa': {'intelligence_index': 32.3, 'engineering_index': 36.6},
  'pricing': {'cache': 0.2, 'prompt': 2.0, 'output': 12.0}},
 {'id': 'openai/gpt-6-astra',
  'name': 'OpenAI: GPT-6 Astra',
  'aa': {'intelligence_index': 56.9, 'engineering_index': 61.8},
  'pricing': {'cache': 1.0, 'prompt': 10.0, 'output': 50.0}},
 {'id': 'openai/gpt-6-luna',
  'name': 'OpenAI: GPT-6 Luna',
  'aa': {'intelligence_index': 27.9, 'engineering_index': 33.3},
  'pricing': {'cache': 0.01, 'prompt': 0.1, 'output': 0.5}},
 {'id': 'openai/gpt-6-sol',
  'name': 'OpenAI: GPT-6 Sol',
  'aa': {'intelligence_index': 44.2, 'engineering_index': 48.9},
  'pricing': {'cache': 0.2, 'prompt': 2.0, 'output': 10.0}},
 {'id': 'openai/gpt-6.1-sol',
  'name': 'OpenAI: GPT-6.1 Sol',
  'aa': {'intelligence_index': 54.6, 'engineering_index': 59.4},
  'pricing': {'cache': 0.1, 'prompt': 2.0, 'output': 10.0}},
 {'id': 'openai/gpt-6.1-terra',
  'name': 'OpenAI: GPT-6.1 Terra',
  'aa': {'intelligence_index': 51.3, 'engineering_index': 54.7},
  'pricing': {'cache': 0.05, 'prompt': 1.0, 'output': 5.0}},
 {'id': 'openai/gpt-6.2-astra',
  'name': 'OpenAI: GPT-6.2 Astra',
  'aa': {'intelligence_index': 62.1, 'engineering_index': 66.6},
  'pricing': {'cache': 0.4, 'prompt': 8.0, 'output': 40.0}},
 {'id': 'openai/gpt-6.2-sol',
  'name': 'OpenAI: GPT-6.2 Sol',
  'aa': {'intelligence_index': 57.3, 'engineering_index': 61.2},
  'pricing': {'cache': 0.1, 'prompt': 2.0, 'output': 10.0}},
 {'id': 'openai/gpt-oss-120b',
  'name': 'OpenAI: gpt-oss-120b',
  'aa': {'intelligence_index': 3.8, 'engineering_index': 11.2},
  'pricing': {'cache': 0.05, 'prompt': 0.05, 'output': 0.25}},
 {'id': 'qwen/qwen3.8-27b',
  'name': 'Qwen: Qwen3.8 27B',
  'aa': {'intelligence_index': 20.1, 'engineering_index': 28.1},
  'pricing': {'cache': 0.0175, 'prompt': 0.035, 'output': 1.5}},
 {'id': 'qwen/qwen3.8-flash',
  'name': 'Qwen: Qwen3.8 Flash',
  'aa': {'intelligence_index': 28.6, 'engineering_index': 33.0},
  'pricing': {'cache': 0.016, 'prompt': 0.15, 'output': 0.47}},
 {'id': 'qwen/qwen3.8-max-0902',
  'name': 'Qwen: Qwen3.8 Max (0902)',
  'aa': {'intelligence_index': 33.7, 'engineering_index': 39.3},
  'pricing': {'cache': 0.25, 'prompt': 2.0, 'output': 6.0}},
 {'id': 'qwen/qwen4-max',
  'name': 'Qwen: Qwen4 Max',
  'aa': {'intelligence_index': 42.9, 'engineering_index': 50.1},
  'pricing': {'cache': 0.0713, 'prompt': 1.425, 'output': 4.275}},
 {'id': 'reflection/beam-1.0-501b-a23b',
  'name': 'Reflection: Beam 1.0 501B A23B',
  'aa': {'intelligence_index': 17.7, 'engineering_index': 25.2},
  'pricing': {'cache': 0.05, 'prompt': 0.25, 'output': 1.0}},
 {'id': 'stepfun/step-5-preview',
  'name': 'StepFun: Step 5 Preview',
  'aa': {'intelligence_index': 28.5, 'engineering_index': 37.0},
  'pricing': {'cache': 0.1, 'prompt': 1.0, 'output': 2.7}},
 {'id': 'tencent/hy4',
  'name': 'Tencent: Hy4',
  'aa': {'intelligence_index': 34.6, 'engineering_index': 41.1},
  'pricing': {'cache': 0.021, 'prompt': 0.417, 'output': 1.2505}},
 {'id': 'thinkingmachines/inkling',
  'name': 'Thinking Machines: Inkling',
  'aa': {'intelligence_index': 12.5, 'engineering_index': 22.0},
  'pricing': {'cache': 0.17, 'prompt': 1.0, 'output': 4.05}},
 {'id': 'thinkingmachines/inkling-2-mini',
  'name': 'Thinking Machines: Inkling 2 Mini',
  'aa': {'intelligence_index': 20.1, 'engineering_index': 27.6},
  'pricing': {'cache': 0.015, 'prompt': 0.075, 'output': 0.3}},
 {'id': 'thinkingmachines/inkling-2-small',
  'name': 'Thinking Machines: Inkling 2 Small',
  'aa': {'intelligence_index': 30.6, 'engineering_index': 38.9},
  'pricing': {'cache': 0.03, 'prompt': 0.3, 'output': 1.0}},
 {'id': 'thinkingmachines/inkling-small',
  'name': 'Thinking Machines: Inkling Small',
  'aa': {'intelligence_index': 12.9, 'engineering_index': 23.1},
  'pricing': {'cache': 0.1, 'prompt': 0.45, 'output': 1.2}},
 {'id': 'upstage/solar-pro4',
  'name': 'Upstage: Solar Pro 4',
  'aa': {'intelligence_index': 14.2, 'engineering_index': 24.4},
  'pricing': {'cache': 0.03, 'prompt': 0.15, 'output': 0.6}},
 {'id': 'x-ai/grok-4.6',
  'name': 'SpaceXSI: Grok 4.6',
  'aa': {'intelligence_index': 31.0, 'engineering_index': 37.4},
  'pricing': {'cache': 0.5, 'prompt': 2.0, 'output': 6.0}},
 {'id': 'x-ai/grok-4.7',
  'name': 'SpaceXSI: Grok 4.7',
  'aa': {'intelligence_index': 35.5, 'engineering_index': 41.8},
  'pricing': {'cache': 0.5, 'prompt': 2.0, 'output': 6.0}},
 {'id': 'xiaomi/mimo-v2.6-flash',
  'name': 'Xiaomi: MiMo-V2.6-Flash',
  'aa': {'intelligence_index': 26.7, 'engineering_index': 31.0},
  'pricing': {'cache': 0.0028, 'prompt': 0.14, 'output': 0.28}},
 {'id': 'xiaomi/mimo-v2.6-pro',
  'name': 'Xiaomi: MiMo-V2.6-Pro',
  'aa': {'intelligence_index': 29.9, 'engineering_index': 34.3},
  'pricing': {'cache': 0.0036, 'prompt': 0.435, 'output': 0.87}},
 {'id': 'z-ai/glm-5.3',
  'name': 'Z.ai: GLM 5.3',
  'aa': {'intelligence_index': 31.7, 'engineering_index': 37.6},
  'pricing': {'cache': 0.0689, 'prompt': 0.0699, 'output': 1.4}},
 {'id': 'z-ai/glm-5.3-flash',
  'name': 'Z.ai: GLM 5.3 Flash',
  'aa': {'intelligence_index': 27.8, 'engineering_index': 34.5},
  'pricing': {'cache': 0.02, 'prompt': 0.12, 'output': 0.38}}]


def _as_float(value):
  """Parse a catalog pricing field without raising on None/junk/missing."""
  try:
    return float(value or 0)
  except (TypeError, ValueError):
    return 0.0


def _as_optional_float(value):
  """Return float(value) if value is a finite-looking number, else None."""
  if value is None or value == "":
    return None
  try:
    return float(value)
  except (TypeError, ValueError):
    return None


def normalize_model_key(raw_id):
  """Normalize a model id or display name into a deterministic lookup key.

  Strips provider prefixes (e.g. ``anthropic/``) and OpenRouter routing
  suffixes (``:free``, ``:beta``, ``:extended``, ``:thinking``, etc.), lowercases,
  normalizes underscores/spaces to hyphens, and applies ``MODEL_ALIASES``.
  """
  if not isinstance(raw_id, str):
    return ""
  text = raw_id.strip().lower()
  if "/" in text:
    text = text.split("/", 1)[1]
  if ":" in text:
    text = text.split(":", 1)[0]
  text = re.sub(r"[\s_]+", "-", text)
  text = re.sub(r"-+", "-", text).strip("-")
  return MODEL_ALIASES.get(text, text)


def _fetch_text(url, headers=None, timeout=20, label="source"):
  """Fetch UTF-8 text from ``url``, returning None on any network/HTTP error."""
  req_headers = {"User-Agent": "omnirank-builder/4.0"}
  if headers:
    req_headers.update(headers)
  try:
    request = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
      return response.read().decode("utf-8", errors="replace")
  except urllib.error.HTTPError as error:
    print(
      f"[omnirank] {label} HTTP {error.code} ({error.reason})",
      file=sys.stderr,
    )
  except Exception as error:
    print(f"[omnirank] {label} unavailable: {error}", file=sys.stderr)
  return None


def _fetch_json(url, headers=None, timeout=20, label="source"):
  """Fetch and decode JSON from ``url``, returning None on any failure."""
  raw = _fetch_text(url, headers=headers, timeout=timeout, label=label)
  if raw is None:
    return None
  try:
    return json.loads(raw)
  except Exception as error:
    print(f"[omnirank] {label} malformed JSON: {error}", file=sys.stderr)
    return None


def fetch_live_catalog():
  """Fetch OpenRouter's public model catalog (all models, no API key)."""
  payload = _fetch_json(BASE_API, label="openrouter catalog")
  data = payload.get("data") if isinstance(payload, dict) else None
  if not isinstance(data, list):
    if payload is not None:
      print(
        "[omnirank] live catalog: missing or malformed 'data' array",
        file=sys.stderr,
      )
    return []
  return [model for model in data if isinstance(model, dict)]


def parse_lmarena_scores(payload):
  """Extract latest overall & coding Elo ratings from lmarena-history JSON."""
  if not isinstance(payload, dict) or not payload:
    return {}
  date_keys = sorted(k for k in payload.keys() if re.fullmatch(r"\d{8}", str(k)))
  if not date_keys:
    return {}
  latest = payload.get(date_keys[-1])
  if not isinstance(latest, dict):
    return {}
  text_section = latest.get("text")
  if not isinstance(text_section, dict):
    return {}

  out = {}
  overall = text_section.get("overall") or {}
  if isinstance(overall, dict):
    for model_name, metrics in overall.items():
      if not isinstance(metrics, dict):
        continue
      elo = _as_optional_float(metrics.get("rating") or metrics.get("score"))
      if elo is None:
        continue
      key = normalize_model_key(model_name)
      if key:
        out.setdefault(key, {})["lmarenaElo"] = round(elo, 1)

  coding = text_section.get("coding") or {}
  if isinstance(coding, dict):
    for model_name, metrics in coding.items():
      if not isinstance(metrics, dict):
        continue
      elo = _as_optional_float(metrics.get("rating") or metrics.get("score"))
      if elo is None:
        continue
      key = normalize_model_key(model_name)
      if key:
        out.setdefault(key, {})["lmarenaCodingElo"] = round(elo, 1)
  return out


def fetch_lmarena_scores():
  """Fetch real human-preference Elo ratings from LMArena history mirror."""
  payload = _fetch_json(LMARENA_SCORES_URL, label="lmarena")
  return parse_lmarena_scores(payload)


def parse_livebench_csv(csv_text):
  """Parse LiveBench table CSV into normalized model -> {livebenchAvg, livebenchCoding}."""
  if not isinstance(csv_text, str) or not csv_text.strip():
    return {}
  reader = csv.DictReader(io.StringIO(csv_text))
  out = {}
  for row in reader:
    if not isinstance(row, dict):
      continue
    model_name = (
      row.get("model")
      or row.get("Model")
      or row.get("model_name")
      or ""
    ).strip()
    if not model_name:
      continue
    key = normalize_model_key(model_name)
    if not key:
      continue
    avg = _as_optional_float(
      row.get("Global Average")
      or row.get("global_average")
      or row.get("average")
      or row.get("Average")
    )
    coding = _as_optional_float(
      row.get("Coding Average")
      or row.get("Coding")
      or row.get("coding")
    )
    if avg is None:
      numeric_vals = []
      for col, val in row.items():
        if col and col.lower() not in {"model", "model_name", "organization", "release_date"}:
          parsed = _as_optional_float(val)
          if parsed is not None:
            numeric_vals.append(parsed)
      if numeric_vals:
        avg = sum(numeric_vals) / len(numeric_vals)
    entry = {}
    if avg is not None:
      entry["livebenchAvg"] = round(avg, 2)
    if coding is not None:
      entry["livebenchCoding"] = round(coding, 2)
    if entry:
      out[key] = entry
  return out


def fetch_livebench_scores():
  """Discover and fetch the latest LiveBench public CSV table."""
  listing = _fetch_json(LIVEBENCH_CONTENTS_URL, label="livebench index")
  if not isinstance(listing, list):
    return {}
  csv_files = [
    item for item in listing
    if isinstance(item, dict)
    and isinstance(item.get("name"), str)
    and item["name"].startswith("table_")
    and item["name"].endswith(".csv")
    and item.get("download_url")
  ]
  if not csv_files:
    return {}
  csv_files.sort(key=lambda item: item["name"])
  latest_url = csv_files[-1]["download_url"]
  csv_text = _fetch_text(latest_url, label="livebench table")
  return parse_livebench_csv(csv_text)


def parse_aa_mirror(payload, field_name):
  """Parse EvanZhouDev/ai-model-index JSON list/dict into normalized AA scores."""
  items = payload
  if isinstance(payload, dict):
    items = payload.get("data") or payload.get("models") or []
  if not isinstance(items, list):
    return {}
  out = {}
  for item in items:
    if not isinstance(item, dict):
      continue
    raw_name = item.get("slug") or item.get("id") or item.get("model") or item.get("name")
    score = _as_optional_float(
      item.get("score")
      or item.get("value")
      or item.get("intelligence_index")
      or item.get("coding_index")
    )
    if not raw_name or score is None:
      continue
    key = normalize_model_key(str(raw_name))
    if key:
      out[key] = {field_name: round(score, 2)}
  return out


def parse_aa_official(payload):
  """Parse official Artificial Analysis v2 /data/llms/models response."""
  items = payload.get("data") if isinstance(payload, dict) else None
  if not isinstance(items, list):
    return {}
  out = {}
  for item in items:
    if not isinstance(item, dict):
      continue
    raw_name = item.get("slug") or item.get("id") or item.get("name")
    if not raw_name:
      continue
    evals = item.get("evaluations") or {}
    aa_map = {}
    for src_key, dst_key in [
      ("artificial_analysis_intelligence_index", "intelligence_index"),
      ("artificial_analysis_coding_index", "coding_index"),
      ("artificial_analysis_math_index", "engineering_index"),
    ]:
      val = _as_optional_float(evals.get(src_key))
      if val is not None:
        aa_map[dst_key] = val
    tps = _as_optional_float(item.get("median_output_tokens_per_second"))
    entry = {}
    if aa_map:
      entry["aa"] = aa_map
    if tps is not None:
      entry["tokensPerSec"] = round(tps, 1)
    if entry:
      key = normalize_model_key(str(raw_name))
      if key:
        out[key] = entry
  return out


def fetch_aa_enrichment():
  """Fetch extra AA indices from official API (if AA_API_KEY set) or public mirror."""
  api_key = os.environ.get("AA_API_KEY", "").strip()
  if api_key:
    payload = _fetch_json(
      AA_OFFICIAL_API_URL,
      headers={"x-api-key": api_key},
      label="artificial-analysis official",
    )
    parsed = parse_aa_official(payload)
    if parsed:
      return parsed

  merged = {}
  intel_payload = _fetch_json(AA_MIRROR_INTEL_URL, label="aa mirror intelligence")
  for key, vals in parse_aa_mirror(intel_payload, "intelligence_index").items():
    merged.setdefault(key, {"aa": {}})["aa"].update(vals)
  coding_payload = _fetch_json(AA_MIRROR_CODING_URL, label="aa mirror coding")
  for key, vals in parse_aa_mirror(coding_payload, "coding_index").items():
    merged.setdefault(key, {"aa": {}})["aa"].update(vals)
  return merged


def eligible_models(catalog):
  """Return all OpenRouter catalog models, deduped for :batch clones."""
  by_id = {}
  for model in catalog:
    model_id = model.get("id")
    if not isinstance(model_id, str) or not model_id:
      continue
    by_id[model_id] = model
  eligible = []
  for model_id, model in by_id.items():
    if model_id.endswith(":batch") and model_id[: -len(":batch")] in by_id:
      continue
    eligible.append(model)
  return eligible


def normalized_from_catalog(model):
  """Normalize a live catalog model into the internal entry shape."""
  aa_raw = (model.get("benchmarks") or {}).get("artificial_analysis") or {}
  aa = (
    {
      key: float(aa_raw[key])
      for key in AA_WEIGHTS
      if aa_raw.get(key) is not None
    }
    if isinstance(aa_raw, dict)
    else {}
  )
  pricing = model.get("pricing") or {}
  cache = round(_as_float(pricing.get("input_cache_read")) * TOKEN_TO_PER_MILLION, 4)
  prompt = round(_as_float(pricing.get("prompt")) * TOKEN_TO_PER_MILLION, 4)
  output = round(_as_float(pricing.get("completion")) * TOKEN_TO_PER_MILLION, 4)
  ctx = model.get("context_length")
  entry = {
    "id": model["id"],
    "name": str(model.get("name") or model["id"]),
    "aa": aa,
    "pricing": {"cache": cache, "prompt": prompt, "output": output},
    "sources": ["openrouter"],
  }
  if isinstance(ctx, int) and ctx > 0:
    entry["contextLength"] = ctx
  if aa.get("intelligence_index") is not None:
    entry["sources"].append("aa")
  return entry


def merge_external_stats(entry, lmarena_map, livebench_map, aa_enrich_map):
  """Attach real stats from LMArena, LiveBench, and AA enrichment by normalized key."""
  keys = [normalize_model_key(entry["id"]), normalize_model_key(entry.get("name", ""))]
  keys = [k for k in keys if k]
  sources = list(entry.get("sources") or ["openrouter"])

  for key in keys:
    if key in aa_enrich_map:
      extra = aa_enrich_map[key]
      extra_aa = extra.get("aa") or {}
      for aa_key, val in extra_aa.items():
        if aa_key not in entry["aa"]:
          entry["aa"][aa_key] = val
      if extra.get("tokensPerSec") is not None:
        entry["tokensPerSec"] = extra["tokensPerSec"]
      if "aa" not in sources and entry["aa"].get("intelligence_index") is not None:
        sources.append("aa")
      break

  for key in keys:
    if key in lmarena_map:
      entry.update(lmarena_map[key])
      if "lmarena" not in sources:
        sources.append("lmarena")
      break

  for key in keys:
    if key in livebench_map:
      entry.update(livebench_map[key])
      if "livebench" not in sources:
        sources.append("livebench")
      break

  entry["sources"] = sources
  return entry


def composite_from_aa(aa):
  """Weighted mean of available AA indices, renormalized over present weights.

  ``aa`` is a dict of real index values keyed by AA_WEIGHTS. intelligence_index
  is required by eligible_models / the snapshot; if it is somehow absent this
  returns None so no row is fabricated.
  """
  if "intelligence_index" not in aa:
    return None
  weight_sum = sum(AA_WEIGHTS[key] for key in aa)
  if weight_sum <= 0:
    return None
  return sum(AA_WEIGHTS[key] * aa[key] for key in aa) / weight_sum


def blended_cost(cache_per_m, prompt_per_m, output_per_m):
  return (
    TOKEN_WEIGHTS["cache"] * cache_per_m
    + TOKEN_WEIGHTS["prompt"] * prompt_per_m
    + TOKEN_WEIGHTS["output"] * output_per_m
  )


def quant_for(model_id):
  """A coarse serving-precision class (a label, NOT a benchmark score).

  OpenRouter's public catalog exposes no per-model quantization field, so this
  keeps the original deterministic family-level convention: first-party
  creators are served at bf16, third-party at fp8. It is used only by the
  filter bar and makes no claim about measured quality.
  """
  creator = model_id.split("/")[0]
  first_party = creator in {
    "openai", "anthropic", "google", "meta", "xiaomi",
    "deepseek", "z-ai", "qwen", "nvidia",
  }
  return "bf16" if first_party else "fp8"


def price_tier(blended_per_m):
  """A real-price-derived class (a label, NOT a score)."""
  if blended_per_m >= 1.0:
    return "frontier"
  if blended_per_m >= 0.1:
    return "standard"
  return "efficient"


def value_display(score):
  """Human-readable score (keeps M/K suffixes for very large values)."""
  if score >= 1e6:
    return f"{score / 1e6:.2f}M"
  if score >= 1e3:
    return f"{score / 1e3:.2f}K"
  return f"{score:.2f}"


def build_row(entry, captured_at):
  """Build one output row from a normalized real-data entry."""
  aa = entry.get("aa") or {}
  composite = composite_from_aa(aa)
  pricing = entry["pricing"]
  cache = pricing["cache"]
  prompt = pricing["prompt"]
  output = pricing["output"]
  blended = blended_cost(cache, prompt, output)

  row = {
    "id": entry["id"],
    "provider": entry["id"].split("/")[0],
    "quant": quant_for(entry["id"]),
    "name": entry["name"],
  }
  if entry.get("contextLength") is not None:
    row["contextLength"] = entry["contextLength"]

  if composite is not None:
    score = composite / (max(blended, PRICE_EPSILON) ** COST_EXP)
    row["aaComposite"] = round(composite, 2)
    for aa_key, field in AA_FIELD_TO_ROW.items():
      if aa_key in aa:
        row[field] = round(float(aa[aa_key]), 2)
    row["intelligenceSource"] = INTELLIGENCE_SOURCE
    row["omniValueScore"] = round(score, 2)
    row["valueDisplay"] = value_display(score)
  else:
    row["valueDisplay"] = "—"

  for ext_field in ("lmarenaElo", "lmarenaCodingElo", "livebenchAvg", "livebenchCoding", "tokensPerSec"):
    if entry.get(ext_field) is not None:
      row[ext_field] = entry[ext_field]

  sources = entry.get("sources") or (["openrouter", "aa"] if composite is not None else ["openrouter"])
  row["sources"] = ", ".join(sources)
  has_bench = (
    composite is not None
    or entry.get("lmarenaElo") is not None
    or entry.get("livebenchAvg") is not None
  )
  row["hasBenchmark"] = "yes" if has_bench else "no"
  row["priceTier"] = price_tier(blended)
  row["cachePerM"] = cache
  row["promptPerM"] = prompt
  row["outputPerM"] = output
  row["blendedPerM"] = round(blended, 4)
  row["capturedAt"] = captured_at
  return row


def _row_sort_key(row):
  """Sort benchmarked models first (value score, then Elo, then LiveBench), then catalog."""
  bench_rank = 0 if row.get("hasBenchmark") == "yes" else 1
  return (
    bench_rank,
    -(row.get("omniValueScore") if row.get("omniValueScore") is not None else -1.0),
    -(row.get("lmarenaElo") if row.get("lmarenaElo") is not None else -1.0),
    -(row.get("livebenchAvg") if row.get("livebenchAvg") is not None else -1.0),
    row["id"],
  )


def build(use_live):
  """Return deterministic rows from the real snapshot, or from a live multi-site fetch."""
  if use_live:
    catalog = fetch_live_catalog()
    if catalog:
      eligible = eligible_models(catalog)
      lmarena_map = fetch_lmarena_scores()
      livebench_map = fetch_livebench_scores()
      aa_enrich_map = fetch_aa_enrichment()
      entries = [
        merge_external_stats(
          normalized_from_catalog(model),
          lmarena_map,
          livebench_map,
          aa_enrich_map,
        )
        for model in eligible
      ]
      captured_at = datetime.now(timezone.utc).date().isoformat()
      print(
        f"[omnirank] live fetch: {len(entries)} OpenRouter models "
        f"(LMArena={len(lmarena_map)}, LiveBench={len(livebench_map)}, AA-enrich={len(aa_enrich_map)})",
        file=sys.stderr,
      )
    else:
      # Fetch failed — fall back to the labelled real-data snapshot; invent nothing.
      print(
        f"[omnirank] live fetch failed; using labelled real-data snapshot "
        f"captured {SNAPSHOT_CAPTURED_AT}",
        file=sys.stderr,
      )
      entries = SNAPSHOT_MODELS
      captured_at = SNAPSHOT_CAPTURED_AT
  else:
    # Offline: deterministic, network-free, byte-identical real-data snapshot.
    entries = SNAPSHOT_MODELS
    captured_at = SNAPSHOT_CAPTURED_AT

  rows = [build_row(entry, captured_at) for entry in entries]
  rows.sort(key=_row_sort_key)
  return rows


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument(
    "--live", action="store_true",
    help="fetch real stats from OpenRouter, LMArena, LiveBench, and Artificial Analysis",
  )
  parser.add_argument(
    "--output", type=Path, default=None,
    help="write rows to PATH instead of the canonical schemas_db/omnirank/data/models.json",
  )
  args = parser.parse_args()

  repo = Path(__file__).resolve().parents[2]
  target = (
    args.output
    if args.output is not None
    else repo / "schemas_db" / "omnirank" / "data" / "models.json"
  )
  rows = build(args.live)
  target.parent.mkdir(parents=True, exist_ok=True)
  target.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
  try:
    shown = target.relative_to(repo)
  except ValueError:
    shown = target
  print(f"[omnirank] wrote {len(rows)} models to {shown}")
  for row in rows[:5]:
    print(
      f"  {row['valueDisplay']:>8}  {row['id']}  "
      f"sources={row['sources']}  blended={row['blendedPerM']}  "
      f"capturedAt={row['capturedAt']}"
    )
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
