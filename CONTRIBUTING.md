# Contributing to uiux

Cảm ơn bạn quan tâm. Document này outline development workflow, testing requirements, và style conventions.

## Development Setup

### Prerequisites
- Python 3.10+
- Git
- Node.js 20+ + npm (cho FE output build verification)
- Ollama (cho local models)
- For GPU acceleration: Apple Metal (M-series) hoặc NVIDIA CUDA 12.1+

### Clone and Bootstrap

```bash
git clone <repo-url>
cd uiux

# Virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Verify environment
python scripts/check_env.py --verbose
```

### OS-Specific Setup

Follow the relevant installation guide:
- **macOS M-series**: [docs/INSTALL-MAC.md](docs/INSTALL-MAC.md)
- **Linux (Ubuntu/Debian)**: [docs/INSTALL-LINUX.md](docs/INSTALL-LINUX.md)
- **Windows 10/11**: TBD — port từ agent-mv pattern khi cần

## Testing

### TDD Cycle (mandatory)

Project enforces RED → GREEN → REFACTOR. Xem [CLAUDE.md](CLAUDE.md) "TDD CYCLE" section.

```bash
# Run all tests
pytest

# Run with verbose output
pytest -v

# Run integration only (chậm hơn — touch real Ollama)
pytest -m integration
```

Mọi UC mới phải có ≥1 TC RED trước khi viết implementation. Mirror UC/TC mới vào `docs/use-cases.md` + `docs/test-cases.md` và seed vào `logs/devlog.sqlite` qua MCP project-agent.

## Code Style

- Python: PEP8, type hints, `from __future__ import annotations`, dataclasses preferred over dicts cho structured data
- Comments: **English only** (Vietnamese chat OK, code comments không)
- Default to **no comments** — chỉ viết WHY-comments khi logic non-obvious
- No backwards-compat hacks (rename unused `_var`, leftover `# removed` comments)
- Avoid speculative abstractions; 3 similar lines beats a premature helper

## Branching

- `main` — stable
- `feat/<short-name>` — feature branch
- `fix/<short-name>` — bug fix branch
- PR yêu cầu: tests pass, lint pass, docs/use-cases.md + docs/test-cases.md sync với sqlite

## Devlog Discipline

Mọi session activity persist vào `logs/devlog.sqlite` qua MCP `log_event`:
- `kind=message` mỗi user message
- `kind=decision` mỗi quyết định
- `kind=action` mỗi concrete action (file write, command run, URL opened)
- `kind=artifact` mỗi file created / materially changed
- `kind=source` mỗi external URL/doc consulted (Question Discipline rule)

When in doubt, log. Cost is one MCP call; loss is permanent.

## License

(Determine in kickoff.md or root LICENSE — TBD)
