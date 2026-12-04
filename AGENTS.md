# FreePlay: Agent Rules (always on)

Before ANY task, read these two files completely and treat the repo as the source of truth, not prior chat history:
@[Master Rules](docs/AGENT_RULES.md)
@[Progress Log](docs/PROGRESS.md)

## Non-negotiable constraints (summary)
- NEVER use Baileys / whatsapp-web.js / any unofficial WhatsApp library or client emulation.
- NEVER scrape any website (no BeautifulSoup, Selenium, Playwright, Puppeteer, Cheerio, Scrapy). No Reddit, no unofficial Epic endpoints.
- Data sources: GamerPower API, CheapShark API, official RSS feeds ONLY. GamerPower attribution is mandatory.
- Stack is fixed: Python 3.13 + FastAPI + SQLAlchemy, React (Vite + Tailwind), Gemini Flash, Telegram, Discord. Meta/WhatsApp are Phase 6 only, behind feature flags.
- No scope creep. No new dependencies without telling me why.
- Never commit secrets. Never print secret values. Only .env.example with placeholders.
- Plan first and wait for my approval. Verify external APIs against official docs. Write and run tests. Give "Defence Notes" after each module.
- All code, comments, docs, README and commit messages in professional English.