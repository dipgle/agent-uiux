#!/usr/bin/env bash
# Pull all Ollama models for UI/UX pipeline (Tier B + C).
# Idempotent — ollama pull is no-op if already present.

set -e

MODELS=(
  # Tier B — Local Frontier
  "qwen3-coder:30b"          # Executor (MoE, agent loop)
  "deepseek-r1:14b"          # Reviewer (different family vs executor)
  "qwen3:32b"                # Planner (with thinking mode)

  # Tier C — Local Fast
  "qwen2.5-vl:7b"            # Researcher vision
  "qwen3:8b"                 # Researcher text reason
  "qwen2.5-coder:3b-base"    # Autocomplete (FIM tokens — base variant!)
  "nomic-embed-text"         # Embed @codebase
)

for m in "${MODELS[@]}"; do
  echo "Pulling: $m"
  ollama pull "$m"
done

echo ""
echo "All models pulled. Boot Ollama:"
echo "  ollama serve &"
echo ""
echo "Verify:"
echo "  ollama list"
