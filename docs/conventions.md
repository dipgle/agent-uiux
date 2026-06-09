# Conventions — UI/UX Multi-Agent Pipeline

## Quy tắc vàng (rút từ PLAYBOOK, không-thương-lượng)

### Model selection
1. **Không dùng instruct model cho autocomplete** — phải `:base` variant (có FIM tokens). Instruct sẽ generate thừa và chậm.
2. **Reviewer phải khác family executor** — qwen3-coder → deepseek-r1 (KHÔNG qwen Reviewer). Cùng family hay đồng tình lỗi của nhau.
3. **Ưu tiên MoE** (qwen3-coder) cho agent loop — latency thấp dù model lớn (chỉ 3.3B active/token).
4. **Vision chỉ cho Researcher** — Executor không cần. Dùng text spec từ Planner.
5. **Không hold 4 model cùng lúc trên 32GB RAM** — chia 2 cluster (alive + on-demand swap).

### Hybrid (CLI/API/Local)
1. **Local-first cascade** — luôn try local trước, escalate có rule rõ.
2. **Frontier chỉ cho judgment + taste** — không lãng phí Opus cho gen `<li>`.
3. **Adjudicator chỉ gọi khi disagree** — Executor + Reviewer thường consensus → 90% case không cloud.
4. **Autocomplete TUYỆT ĐỐI local** — latency cloud (200-500ms) phá UX gõ phím.
5. **Set spend cap** — LiteLLM `max_budget`. Mỗi feature cap $5.
6. **Cache aggressive** — Claude prompt caching 90% discount.
7. **Multi-vote chỉ ở vai S** — Adjudicator/Architect mới ensemble nhiều model.
8. **CLI/API tự do trong cùng pipeline** — 1 API key dùng chung.

### Evaluation
1. **Mọi call đi qua wrapper logging** — không "untracked call".
2. **Golden set bất biến** — không sửa golden để model mới pass.
3. **Primary metric khách quan** — build pass, test pass, Lighthouse. KHÔNG "vibe tốt hơn".
4. **Canary trước promote** — không swap 100% traffic ngay.
5. **Save failure verbatim** — prompt + output đầy đủ cho regression test.
6. **Reject reason rõ ràng** — log `reason='latency_regression_8pct'`.

### Privacy (Web chat tier W)
1. **KHÔNG paste client code + brand asset vào free web chat** — train data leak.
2. **Redaction guard cứng** trước mỗi dispatch — grep API key / client name / project path → block.
3. **Throwaway accounts only** cho web chat farm.

## FE coding conventions

### Stack mặc định
- **Framework**: Vite + React + TypeScript (HOẶC vanilla HTML/Tailwind cho landing static)
- **Styling**: Tailwind CSS v4 + shadcn/ui components
- **State**: Zustand (small) / TanStack Query (server state)
- **Routing**: TanStack Router / React Router
- **Forms**: React Hook Form + Zod
- **Test**: Vitest + Playwright (e2e)

### Naming
- Component file: PascalCase `Button.tsx`
- Hook: `useXxx.ts`
- Util: `lib/<domain>.ts`
- Type: `types/<domain>.ts`, prefer `type` over `interface`
- CSS: Tailwind utility first; custom CSS chỉ khi animation phức tạp

### Folder
```
src/
├── components/
│   ├── ui/           # shadcn primitives
│   └── <domain>/     # feature components
├── pages/ hoặc routes/
├── hooks/
├── lib/
├── types/
└── styles/
```

### Code style
- Code comments in **English** (memory: `feedback_code_comments_english`)
- TypeScript strict, `noUncheckedIndexedAccess: true`
- ESLint + Prettier auto-fix on save
- Import order: react → external lib → @/ alias → relative
- Component: function declaration, named export

### Accessibility
- Interactive elements có `aria-label` hoặc visible text
- Focus ring KHÔNG remove (`focus-visible:` không phải `focus:`)
- Color contrast WCAG AA tối thiểu
- Keyboard nav: action có shortcut

### Performance
- Lighthouse: Performance ≥90, A11y ≥95
- Bundle initial cap: 200KB gzipped; code split mọi route
- Image: WebP/AVIF + `loading="lazy"`
- KHÔNG ship `console.log` production

## Output discipline

### Executor gen code
- Chỉ generate ở `src/`, không sửa config (`vite.config.ts`, `tsconfig.json`) trừ khi spec yêu cầu.
- Mỗi component có ≥1 test (Vitest) + screenshot test (Playwright).
- File mới phải có TC trong devlog (`create_test_case`).

### Reviewer critique — JSON structured
```json
{
  "verdict": "approved|rejected",
  "score": 0-100,
  "issues": [
    {"severity": "critical|major|minor", "file": "...", "line": 12, "msg": "..."}
  ],
  "suggestions": ["..."]
}
```
Severity:
- **critical**: build fail, security, a11y violation
- **major**: perf regression, broken UX, brand violation
- **minor**: style nit, naming

### Adjudicator tie-break
- Ghi quyết định vào `docs/decision-log.md` (`kind=decision`).
- KHÔNG override Reviewer khi critical issue rõ ràng.
