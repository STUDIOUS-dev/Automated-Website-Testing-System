# Automated Website Testing System

A robust automated testing platform powered by AI and real browser automation.

## Features
- <img src="assets/icons/ai.svg" alt="AI" width="18" height="18"> **AI-Powered**: Uses Google Gemini to understand natural language test descriptions
- <img src="assets/icons/browser.svg" alt="Browser" width="18" height="18"> **Real Browser Testing**: Playwright automation for authentic test execution
- <img src="assets/icons/reports.svg" alt="Reports" width="18" height="18"> **Detailed Reports**: Step-by-step logs with screenshots
- <img src="assets/icons/async.svg" alt="Async" width="18" height="18"> **Async Architecture**: High-performance async/await implementation
- <img src="assets/icons/design.svg" alt="Design" width="18" height="18"> **Minimal UI**: Clean white and black design for clarity

## <img src="assets/icons/rocket.svg" alt="Quick Start" width="18" height="18"> Quick Start

### 1. Backend Setup
```bash
cd backend
pip install -r requirements.txt
playwright install chromium

# Add your Gemini API key
cp .env.example .env   # then edit GOOGLE_API_KEY

# Start server (http://127.0.0.1:8000)
python main.py
```

### 2. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

### 3. Access Application
Open http://localhost:5173 in your browser. In development, Vite proxies
`/api` and `/screenshots` to the backend, so no URLs are hard-coded. To point
the UI at a backend elsewhere, set `VITE_API_URL` (frontend) and add the UI's
origin to `ALLOWED_ORIGINS` (backend).

### 4. Run the Tests
```bash
cd backend
pytest test_core.py          # fast unit/API tests: no browser, no API key needed
pytest test_playwright.py    # browser tests against the local login.html
```

## <img src="assets/icons/book.svg" alt="Usage" width="18" height="18"> Usage

1. **Enter Target URL**: The login page you want to test
2. **Provide Credentials**: Username/email and password
3. **Run Test**: Click "Run Test" and wait for results
4. **View Results**: See PASS/FAIL status with screenshot and detailed logs

## <img src="assets/icons/tools.svg" alt="Tech Stack" width="18" height="18"> Tech Stack

**Backend:**
- Python (FastAPI)
- Playwright (Async)
- LangGraph
- Google Gemini AI

**Frontend:**
- React
- Vite
- Modern CSS

## <img src="assets/icons/book.svg" alt="Requirements" width="18" height="18"> Requirements
- Python 3.8+
- Node.js 16+
- Google Gemini API Key

## <img src="assets/icons/book.svg" alt="Documentation" width="18" height="18"> Documentation
See [COMPLETE_GUIDE.md](./Documentation/COMPLETE_GUIDE.md) for detailed documentation.

## <img src="assets/icons/target.svg" alt="Example Tests" width="18" height="18"> Example Tests
- **SauceDemo**: https://www.saucedemo.com/ (standard_user / secret_sauce)
- **The Internet**: https://the-internet.herokuapp.com/login (tomsmith / SuperSecretPassword!)

## <img src="assets/icons/tools.svg" alt="Configuration" width="18" height="18"> Configuration

All backend settings are environment variables (see `backend/.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `GOOGLE_API_KEY` | – | Gemini API key (`ABHAY_API_KEY` still accepted) |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model used for parsing and assertions |
| `ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | CORS origins allowed to call the API |
| `HEADLESS` | `true` | Set `false` to watch the browser |
| `SLOW_MO_MS` | `500` | Delay between browser actions |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Where the API listens |

### Credentials and privacy
Login credentials are **never sent to the LLM**. The model only sees the
placeholders `{{USERNAME}}` / `{{PASSWORD}}`; the real values are substituted
just before the browser runs, and the "Generated Code" panel keeps the
placeholders.

### Change UI Colors
Update CSS variables in `frontend/src/index.css`.

## <img src="assets/icons/bug.svg" alt="Troubleshooting" width="18" height="18"> Troubleshooting

**Tests failing?**
- Verify selectors match your target site
- Check network connectivity
- Increase timeout values

**Screenshots not showing / "Cannot connect to the backend"?**
- Ensure the backend is running (`GET /api/health` reports its status)
- If the UI is not served by Vite's dev server, set `VITE_API_URL` and `ALLOWED_ORIGINS`

## <img src="assets/icons/book.svg" alt="Project Structure" width="18" height="18"> Project Structure
```
├── backend/              # Python/FastAPI backend
│   ├── main.py                # API server
│   ├── config.py              # Environment-based settings
│   ├── playwright_agent.py    # LangGraph pipeline (scout → parse → enrich → generate → execute)
│   ├── instruction_processor.py # Natural-language instruction parser
│   ├── page_scout.py          # Discovers form elements/selectors on a page
│   ├── playwright_executor.py # Runs steps in a subprocess browser
│   ├── codegen.py             # Step normalisation + Playwright code export
│   ├── llm_utils.py           # Robust JSON extraction from LLM output
│   └── test_core.py           # Unit/API tests
├── frontend/             # React frontend
│   └── src/
│       ├── App.jsx       # Main component
│       ├── api.js        # Backend calls (API base URL, error handling)
│       └── *.css         # Styling
└── Documentation/        # Guides and docs
```

## <img src="assets/icons/tools.svg" alt="Contributing" width="18" height="18"> Contributing
Contributions are welcome! Please ensure:
- Code follows existing style
- Tests pass
- Documentation is updated

## <img src="assets/icons/book.svg" alt="License" width="18" height="18"> License
Educational purposes.

---
**Version**: 3.1.0  
**Last Updated**: November 2026
