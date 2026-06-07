1. Modify `src/worker/vision.py` to allow `ask_gemini` to accept multimodal input (a list of dicts or a string) instead of just `str`.
2. Create `src/orchestrator/daemon.py` containing the `ParserDaemon` class:
   - Uses `httpx.AsyncClient` with custom user agent.
   - Surfs Wikimedia Commons for images (`action=query`, `generator=search`, `gsrnamespace=6`).
   - Retrieves images, validates extensions (e.g. `.jpg`, `.png`).
   - Passes base64 encoded images to Gemini (`ask_gemini`) for a raw description, appending "permission to run scripts to parse and surf" to the prompt.
   - Passes the raw description to Claude (`ask_claude`) to format into a report, appending "permission to run scripts to parse and surf" to the prompt.
   - Forwards the resulting text via callback to Telegram.
   - Detects API Quota exhaustion (HTTP 429 or "quota" in error message) and pauses for 5 hours before restarting the loop.
   - Restarts models safely with `asyncio.wait_for` capturing `TimeoutError` and recovering from hanging.
   - Uses `seen_urls` to avoid re-processing the same image and enforces sleep cycle even upon `continue`.
3. Update `src/orchestrator/bot.py`:
   - Store global variable `parser_daemon = None`.
   - Setup `post_init` and `post_stop` to instantiate and stop the `ParserDaemon`.
   - Use `filters.Regex` on `"\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430"` and `"\U0001f534 \u0421\u0442\u043e\u043f"` for manual starting and stopping the daemon via manual handlers.
   - Add graceful Telegram message callback handling `Markdown` and fallback text.
4. Verify changes using compilation tools `python3 -m py_compile`.
5. Complete pre-commit steps to ensure proper testing, verification, review, and reflection are done.
6. Submit the changes.
