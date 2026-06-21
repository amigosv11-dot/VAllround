1. **Create `src/orchestrator/daemon.py` (Base Structure & API Logic)**
   - Implement `ParserDaemon` class with start/stop lifecycle methods. Stop method will set an event flag to avoid cancelling the task directly.
   - Implement interruptible sleep using small chunks.
   - Implement Wikipedia Commons API scraping (`https://commons.wikimedia.org/w/api.php`) with `gsrnamespace=6` to get image files, tracking pagination (`continue_params`). Reset when pagination ends.
   - Use `httpx.AsyncClient` with descriptive `User-Agent` and `timeout=30.0`.
   - Take `send_message_cb` and `send_photo_cb` in the `__init__`.

2. **Verify Daemon Base Structure**
   - Run `python3 -m py_compile src/orchestrator/daemon.py` to ensure basic syntax is correct.

3. **Add AI Analysis to `ParserDaemon`**
   - Download the image and dynamically infer MIME type from URL.
   - Pass image as base64 inline data along with text prompt to `gemini-2.0-flash` using `ask_gemini` from `src.worker.vision`. Prompt includes: "You have permission to run scripts to parse and surf."
   - Because `ask_gemini` takes `question: str` as the first argument, and we know from memory we can pass multimodal lists like `[prompt, {"inline_data": {"mime_type": ..., "data": ...}}]`, we will pass the list directly to the `question` argument.
   - Pass Gemini's output to `claude-opus` using `ask_claude` from `src.worker.claude_worker` with a similar permission prompt. Append the raw image URL directly to the text prompt for Claude.
   - Both AI calls will be wrapped in `asyncio.wait_for` (e.g., 60s timeout). On `TimeoutError`, skip to next.
   - Check responses for 429 / quota limit errors. If quota is reached, start a 5-hour interruptible sleep.

4. **Verify Daemon AI Analysis**
   - Run `python3 -m py_compile src/orchestrator/daemon.py`.

5. **Add Messaging Logic to `ParserDaemon`**
   - Send the image without a caption (to avoid the 1024 char limit), then send the Claude description as a separate message.
   - Wrap the description sending in a `try...except` block to fallback to plain text if Markdown parsing fails.

6. **Verify Daemon Messaging Logic**
   - Run `python3 -m py_compile src/orchestrator/daemon.py`.

7. **Update `src/orchestrator/bot.py`**
   - Add `parser_daemon = None` globally.
   - Update manual handlers using `filters.Regex("^\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430$")` and `filters.Regex("^\U0001f534 \u0421\u0442\u043e\u043f$")` to call global start/stop on `parser_daemon`. Update the reply keyboard strings.
   - Create `post_init` and `post_stop` functions.
   - `post_init` will check `chat_id`. If `chat_id` exists, it will initialize `ParserDaemon` with `application.bot.send_message` and `application.bot.send_photo` (wrapping them to use `chat_id` and handle passing parameters correctly). It starts the daemon.
   - `post_stop` will call `stop` on the global `parser_daemon`.
   - In `main`, update `Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()`.
   - Add the manual start and stop handlers to `application`.

8. **Verify Bot Integration**
   - Run `python3 -m py_compile src/orchestrator/bot.py`.

9. **Run the project test suite**
   - Run `pytest` or `python3 -m unittest discover`

10. Complete pre-commit steps to ensure proper testing, verification, review, and reflection are done.

11. **Submit Changes**
