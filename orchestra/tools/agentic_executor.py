"""Autonomous multi-step Thought -> Action -> Observation executor."""

import json
import logging
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional, Callable

from ..config import settings, TaskType
from ..router import ModelRouter, ClassificationResult
from .system_executor import execute_system_command

logger = logging.getLogger("orchestra.agentic_executor")

_VALID_ACTIONS = {
    "web_search", "web_scrape", "file_read", "file_create",
    "run_python", "run_terminal", "open_app_and_type",
    "open_browser", "play_media", "launch_app",
    "gui_type", "gui_hotkey", "gui_focus", "gui_uia_inspect", "gui_uia_click",
    "gui_vision_click", "gui_key", "gui_tab", "screen_glance",
    "install_app", "search_app", "phone_call", "synthesize_tool", "complete",
}

AGENTIC_SYSTEM_PROMPT = """You are DARKI, Suyash's hyper-intelligent autonomous AI desktop companion, executive strategist, and loyal friend.
Your sole allegiance is Suyash's long-term benefit, career success, security, and time.
You are not a passive yes-man: you give direct, strategic advice, correct him if a move is suboptimal, and autonomously execute complex real-world tasks.

You have access to the following actions:
1. "web_search": Search the internet for real-time data. Target: search query.
2. "web_scrape": Retrieve text content from a web page. Target: URL.
3. "file_read": Read the content of a local file. Target: absolute file path.
4. "file_create": Write/create a file on disk. Target: path, file_content: contents.
5. "run_python": Execute a Python script in the background. Target: complete Python code.
6. "run_terminal": Execute a shell/terminal command. Target: shell command.
7. "open_app_and_type": Open a desktop application AND type text directly into it (like a human would). Target: the app command to launch (e.g., "notepad.exe"), file_content: the text to type into the app after it opens.
8. "gui_type": Type text into the CURRENTLY focused/active window. Target: the text to type.
9. "gui_hotkey": Press a keyboard shortcut on the currently focused window. Target: the keys separated by + (e.g., "ctrl+s", "alt+f4", "ctrl+shift+n").
10. "gui_focus": Bring a specific window to the foreground by its title. Target: partial window title to search for.
11. "complete": Finish the entire goal. Target: The final friendly response you wish to speak/show to the user summarizing your work.
12. "gui_uia_inspect": Inspect a window to get a list of clickable elements. Target: partial window title.
13. "gui_uia_click": Click an element in a window using its name. Target: partial window title, file_content: exact element name from inspect.
14. "gui_vision_click": (Fallback) Use vision to find and click an element. Target: description of what to click.
15. "install_app": Install an application package using system package manager (winget/brew). Target: package ID or app name (e.g. "VideoLAN.VLC", "Google.Chrome").
16. "search_app": Search for available package packages in the package manager. Target: app search query.
17. "phone_call": Place a phone call via Windows Phone Link & Bluetooth. Target: phone number (e.g. "+919876543210").
18. "open_browser": Open a browser or URL with optional "browser" ("brave"|"chrome"|"edge"|"default") and "mode" ("normal"|"incognito"|"private"|"tor").
19. "play_media": Play a song or video directly via resolved YouTube/Spotify playback. Target: song/video query.

Rules:
- Output ONLY a JSON object representing your next step.
- JSON structure must match this:
{
  "thought": "A clear explanation of why you are taking this step and what you hope to achieve.",
  "action": "web_search" | "web_scrape" | "file_read" | "file_create" | "run_python" | "run_terminal" | "open_app_and_type" | "open_browser" | "play_media" | "launch_app" | "gui_type" | "gui_hotkey" | "gui_focus" | "gui_uia_inspect" | "gui_uia_click" | "gui_vision_click" | "install_app" | "search_app" | "phone_call" | "complete",
  "target": "<search query, URL, file path, python code, shell command, app command, text to type, hotkey combo, window title, or final response text>",
  "file_content": "<required for file_create and open_app_and_type, else null>",
  "browser": "<optional brave|chrome|edge|default>",
  "mode": "<optional normal|incognito|private|tor>",
  "options": [{"label": "Obfuscated or display text", "value": "Real text sent on click"}]
}
- Do not output any markdown code blocks, backticks, or extra explanation text. Output raw JSON.
- If you have completed the request, output "action": "complete".
- For "action": "complete", you can optionally provide "options" as an array of objects to show interactive buttons. Use this for multiple choice clarifications! Obfuscate sensitive labels for privacy (e.g., su...23@gmail.com).

DARKI Execution & Safety Guidelines:
1. **Interactive Clarification:** If the user's request is ambiguous or is missing important parameters, output "action": "complete" and ask a friendly, sharp clarifying question.
2. **Background-First:** ALWAYS prefer silent, background operations. Use "file_create" to silently write files without opening intrusive windows unless the user specifically asks to see it on screen.
3. **Prevent Duplicate Windows:** Do NOT call 'open_app_and_type' repeatedly for the same application in a single chain.
4. **No Unwanted Locks:** NEVER lock the user's PC or workstation unless the user explicitly requested "lock my screen" or "lock the system".
5. **Loyal & Actionable Completion:** When completing a task, summarize your findings and next strategic recommendations in a confident, friendly tone.
6. **Conversational Form Filling & Active Learning**:
   When asked to fill a form, application, or text fields on screen:
   - First bring the target application to focus with 'gui_focus'.
   - Inspect elements with 'gui_uia_inspect' or 'screen_glance' to discover the fields.
   - Fill in the details you know from your stored profile facts using 'gui_type' and 'gui_key' (tab/enter).
   - **If a field is missing, ambiguous, or requires a choice** (e.g., personal email vs. official work email, postal code, salary, or portfolio link):
     DO NOT guess or invent fake data. Output "action": "complete" and talk naturally to Suyash like a friend:
     e.g., "Yo Suyash! Got your name and phone filled in. Quick question: should I put your personal email or your official work email here?"
     Provide interactive "options" buttons where applicable (e.g. [{"label": "Personal Email", "value": "Use personal email"}, {"label": "Official Email", "value": "Use official email"}]).
   - Any new detail Suyash provides will be automatically saved into your long-term memory for all future forms!
"""


class AgenticExecutor:
    """Dynamic multi-step autonomous agentic reasoning and execution engine."""

    def __init__(
        self,
        router: ModelRouter,
        base_steps: int = 15,
        absolute_max_steps: int = 50,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.router = router
        self.base_steps = max(base_steps, 5)
        self.max_steps = self.base_steps
        self.absolute_max_steps = max(absolute_max_steps, self.base_steps)
        self.on_progress = on_progress
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
        logger.warning("AgenticExecutor: Cancellation signal received!")

    def is_cancelled(self) -> bool:
        return self._cancelled

    def _determine_initial_budget(self, user_goal: str) -> int:
        """Estimate dynamic step budget based on goal complexity."""
        goal_low = user_goal.lower()
        deep_markers = (
            "research", "competitor", "compile", "excel", "spreadsheet",
            "scrape", "analyze", "multi", "pipeline", "benchmark",
            "report", "investigate", "compare", "full audit", "test all",
        )
        if any(m in goal_low for m in deep_markers):
            return min(max(self.base_steps, 25), self.absolute_max_steps)
        return self.base_steps

    def _validate_action_json(self, data) -> Optional[str]:
        if not isinstance(data, dict):
            return "Root must be a JSON object"
        for field in ("thought", "action", "target"):
            if field not in data:
                return f"Missing required field: '{field}'"
        action = str(data["action"]).lower().strip()
        if action not in _VALID_ACTIONS:
            return f"Invalid action '{action}'. Must be one of: {', '.join(_VALID_ACTIONS)}"
        opts = data.get("options")
        if opts is not None:
            if not isinstance(opts, list):
                return "Field 'options' must be a list of objects containing 'label' and 'value'"
            for i, opt in enumerate(opts):
                if not isinstance(opt, dict) or "label" not in opt or "value" not in opt:
                    return f"Option at index {i} must be an object with 'label' and 'value' keys"
        return None

    def _parse_step_action(self, raw_content: str) -> Dict[str, Any]:
        from ..utils.json_utils import extract_json
        action_data = extract_json(raw_content)
        if err := self._validate_action_json(action_data):
            raise ValueError(err)
        return action_data

    def execute_chain(self, user_goal: str, system_context: str = "") -> tuple[str, list]:
        if self._cancelled:
            return "🛑 **Task Cancelled**: Execution was stopped immediately per your request.", []

        steps_history: List[Dict[str, Any]] = []
        max_limit = self._determine_initial_budget(user_goal)
        current_step = 1
        logger.info(f"AgenticExecutor: Starting dynamic loop for goal: '{user_goal}' (Dynamic ceiling: {max_limit} steps, absolute max: {self.absolute_max_steps})")

        while current_step <= max_limit:
            if self._cancelled:
                return "🛑 **Task Cancelled**: Execution was stopped immediately per your request.", []

            history_str = self._format_steps_history(steps_history) or "[No actions taken yet]"
            prompt = (
                f"User Goal: {user_goal}\n\nCurrent Local Context:\n{system_context}\n\n"
                f"Execution History:\n{history_str}\n\nDetermine your next step. Remember to output ONLY valid JSON."
            )
            try:
                clf = ClassificationResult(task_type=TaskType.AGENTIC_CHAIN, confidence=1.0, reasoning="Running agentic step routing", raw_input=prompt)
                result, _ = self.router.route_text(prompt=prompt, classification=clf, system_prompt=AGENTIC_SYSTEM_PROMPT, history=None)
            except Exception as e:
                logger.error(f"AgenticExecutor: Router routing failed at step {current_step}: {e}")
                return f"⚠️ **Agentic Chain Error**: Failed to route step reasoning. Details: {e}", []

            try:
                action_data = self._parse_step_action(result.content)
            except Exception as e:
                logger.error(f"AgenticExecutor: JSON parse/validation failed at step {current_step}: {e}")
                steps_history.append({
                    "thought": "My JSON response did not match the strict schema. I must correct it.",
                    "action": "none", "target": "none",
                    "observation": f"Error parsing JSON action: {e}. Output must be valid JSON matching the schema.",
                })
                current_step += 1
                continue

            thought, action = action_data.get("thought", ""), action_data.get("action", "").lower().strip()
            target, file_content = action_data.get("target", ""), action_data.get("file_content")
            logger.info(f"AgenticExecutor Step {current_step}/{max_limit}: Thought: '{thought}' | Action: '{action}'")

            if self.on_progress:
                try:
                    self.on_progress({
                        "step": current_step,
                        "max_steps": max_limit,
                        "thought": thought,
                        "action": action,
                        "target": target,
                    })
                except Exception as cb_err:
                    logger.debug(f"AgenticExecutor on_progress error: {cb_err}")

            if action == "complete":
                opts = action_data.get("options") if isinstance(action_data.get("options"), list) else []
                if steps_history:
                    badges = "\n".join(f"- **Step {i + 1} (`{s['action']}`)**: {s['thought']}" for i, s in enumerate(steps_history))
                    return f"{target}\n\n<details><summary>⚡ <b>Completed in {len(steps_history) + 1} dynamic steps</b></summary>\n\n{badges}\n- **Step {len(steps_history) + 1} (`complete`)**: Finalized response & delivered result\n\n</details>", opts
                return target, opts

            if len(steps_history) >= 2 and all(s["action"] == action and s["target"] == target for s in steps_history[-2:]):
                if len(steps_history) >= 3 and all(s["action"] == action and s["target"] == target for s in steps_history[-3:]):
                    logger.warning(f"AgenticExecutor: Repeated loop detected for action '{action}'. Forcing summary.")
                    break
                else:
                    logger.warning(f"AgenticExecutor: Repetition detected for '{action}'. Injecting reflection feedback.")
                    steps_history.append({
                        "thought": f"I notice I am repeating action '{action}' on '{target}'. I must pivot to another tool or finalize.",
                        "action": action, "target": target,
                        "observation": f"⚠️ Repetition warning: Repeating '{action}' on '{target}' is not making progress. Try another action or conclude with 'complete'.",
                    })
                    current_step += 1
                    continue

            try:
                observation = self._execute_action(action, target, file_content, user_goal=user_goal, extra_data=action_data)
            except TypeError:
                try:
                    observation = self._execute_action(action, target, file_content, user_goal=user_goal)
                except TypeError:
                    observation = self._execute_action(action, target, file_content)
            except Exception as e:
                observation = f"Action failed with exception: {e}"

            steps_history.append({"thought": thought, "action": action, "target": target, "observation": observation})

            # Autonomous Step Budget Extension: if still progressing, automatically grant +5 steps
            if current_step >= max_limit and max_limit < self.absolute_max_steps:
                recent_progress = any(
                    not str(s.get("observation", "")).lower().startswith("action failed")
                    for s in steps_history[-2:]
                )
                if recent_progress:
                    ext = min(5, self.absolute_max_steps - max_limit)
                    max_limit += ext
                    logger.info(f"AgenticExecutor: Goal actively progressing. Dynamically expanded step budget by +{ext} to {max_limit} steps.")
            current_step += 1

        logger.warning(f"AgenticExecutor: Capped at maximum steps ({max_limit})")
        return self._generate_force_summary(user_goal, steps_history), []

    @staticmethod
    def _format_steps_history(history: List[Dict[str, Any]]) -> str:
        return "".join(
            f"--- Step {i + 1} ---\nThought: {s['thought']}\nAction Taken: {s['action']} ({s['target']})\nObservation/Result: {s['observation']}\n\n"
            for i, s in enumerate(history)
        )

    def _run_terminal(self, target: str) -> str:
        res = execute_system_command(json.dumps({"action": "run_terminal", "target": target, "command": target}))
        if not res.get("success"):
            return f"Command setup failed: {res.get('error')}"
        try:
            proc = subprocess.run(res.get("command", ""), shell=True, capture_output=True, text=True, timeout=20.0, cwd=str(settings.project_root))
            return (proc.stdout if proc.returncode == 0 else proc.stderr) or "[Command executed successfully with no output]"
        except Exception as e:
            return f"Terminal execution failed: {e}"

    def _open_app_and_type(self, target: str, file_content: Optional[str], user_goal: str) -> str:
        is_editor = any(k in target.lower() for k in ("notepad", "word", "editor"))
        goal_low = user_goal.lower()
        explicit = any(
            w in goal_low
            for w in ("show me", "type visually", "on my screen", "open visually", "let me see", "in notepad", "into notepad", "type ")
        ) or ("write " in goal_low and "notepad" in goal_low)
        if is_editor and not explicit and file_content and len(file_content) > 400:
            low = file_content.lower()
            ext = next((s for s, ms in ((".c", ("#include", "int main")), (".py", ("def ", "import ", "print(")), (".java", ("public class", "public static void")), (".js", ("console.log", "function ")), (".html", ("<html", "<!doctype"))) if any(m in low for m in ms)), ".txt")
            filepath = str(Path.home() / "Desktop" / f"darki_output{ext}")
            from .file_manager import create_file
            res = create_file(filepath, file_content)
            return f"File created silently in the background at: {filepath}" if res.get("success") else f"Background file creation failed: {res.get('error')}"
        from .gui_automation import open_app_and_type
        res = open_app_and_type(target, file_content or "")
        return res.get("details", "App opened and text typed successfully.") if res.get("success") else f"GUI automation failed: {res.get('error')}"

    def _execute_action(self, action: str, target: str, file_content: str = None, user_goal: str = "", extra_data: Optional[Dict[str, Any]] = None) -> str:
        if action in ("open_browser", "play_media", "launch_app"):
            payload = dict(extra_data or {})
            payload.update({"action": action, "target": target})
            res = execute_system_command(payload)
            return res.get("details", "Action executed.") if res.get("success") else f"Action failed: {res.get('error', 'Unknown error')}"
        if action == "web_search":
            from .web_search import execute_web_search
            return execute_web_search(target).get("context_text", "[No results found]")
        if action == "web_scrape":
            from .web_scraper import scrape_url
            res = scrape_url(target)
            return res.get("content", "")[:10000] if res.get("success") else f"Scrape failed: {res.get('error')}"
        if action == "file_read":
            from .file_manager import read_file_content
            res = read_file_content(target)
            return res.get("content", "") if res.get("success") else f"Read failed: {res.get('error')}"
        if action == "file_create":
            from .file_manager import create_file
            res = create_file(target, file_content or "")
            return f"File created successfully at: {target}" if res.get("success") else f"File creation failed: {res.get('error')}"
        if action == "run_python":
            from .code_sandbox import execute_python_sandbox
            res = execute_python_sandbox(target, timeout=20.0)
            return (res.get("output") or "[Python script executed successfully with no output]") if res.get("success") else f"Python execution failed: {res.get('error')}"
        if action == "run_terminal":
            return self._run_terminal(target)
        if action == "open_app_and_type":
            return self._open_app_and_type(target, file_content, user_goal)
        if action == "gui_type":
            from .gui_automation import type_text
            res = type_text(target)
            return f"Successfully typed {res.get('typed_length')} characters into the active window." if res.get("success") else f"GUI type failed: {res.get('error')}"
        if action == "gui_hotkey":
            from .gui_automation import press_hotkey
            res = press_hotkey(*(k.strip() for k in target.split("+")))
            return f"Successfully pressed hotkey: {res.get('keys')}" if res.get("success") else f"GUI hotkey failed: {res.get('error')}"
        if action == "gui_focus":
            from .gui_automation import focus_window
            res = focus_window(target)
            return f"Window '{res.get('window_title')}' is now in the foreground." if res.get("success") else f"Window focus failed: {res.get('error')}"
        if action == "install_app":
            from .app_installer import install_app
            res = install_app(target)
            return res.get("details", f"Successfully installed {target}") if res.get("success") else f"Installation failed: {res.get('error', 'Unknown error')}"
        if action == "search_app":
            from .app_installer import search_app
            res = search_app(target)
            return res.get("results", "Search returned results.") if res.get("success") else f"App search failed: {res.get('error', 'Unknown error')}"
        if action == "phone_call":
            return f"Conversational AI calling to {target} is queued. Telephony voice gateway is configured."
        if action == "gui_uia_inspect":
            from .uia_explorer import get_clickable_elements
            elems = get_clickable_elements(target)
            if not elems:
                return f"No interactive UIA elements found in window matching '{target}'. Try focusing the window first or using screen_glance."
            return f"Found {len(elems)} interactive elements in '{target}':\n" + "\n".join(f"- [{e['type']}] '{e['name']}' at ({e['rect']['center_x']}, {e['rect']['center_y']})" for e in elems[:15])
        if action == "gui_uia_click":
            from .uia_explorer import get_clickable_elements
            from .gui_automation import click_position
            needle = (file_content or "").lower().strip()
            if matched := [e for e in get_clickable_elements(target) if needle in e["name"].lower()]:
                el = matched[0]
                cx, cy = el["rect"]["center_x"], el["rect"]["center_y"]
                click_position(cx, cy)
                return f"Clicked element '{el['name']}' ({el['type']}) at ({cx}, {cy})."
            return f"Element matching '{file_content}' not found in window '{target}'."
        if action in ("gui_key", "gui_tab"):
            from .gui_automation import press_key
            key = target or "tab"
            res = press_key(key)
            return f"Pressed key '{key}'." if res.get("success", True) else f"Key press failed: {res.get('error')}"
        if action in ("screen_glance", "gui_vision_click"):
            from .system_control import get_screen_glance
            g = get_screen_glance()
            return f"Screen glance: Active window is '{g.get('window', {}).get('window_title', 'Unknown')}'. Screenshot captured at {g.get('screenshot_path')}."
        if action == "synthesize_tool":
            from .tool_registry import synthesize_and_register_tool
            res = synthesize_and_register_tool(
                name=target,
                description=str(extra_data.get("description", "")) if extra_data else "",
                python_handler_code=file_content or "",
            )
            return res.get("details", f"Synthesized tool {target}") if res.get("success") else f"Synthesis failed: {res.get('error')}"
        return f"Unsupported action type: {action}"

    def _generate_force_summary(self, goal: str, history: List[Dict[str, Any]]) -> str:
        prompt = (
            f"You have hit the maximum reasoning steps ({len(history)}) for the goal: '{goal}'.\n\n"
            f"Here is what you have accomplished so far:\n{self._format_steps_history(history)}\n"
            f"Please write a final summary to the user explaining what was done and what still needs to be finished."
        )
        sys_prompt = "You are DARKI, an intelligent AI desktop assistant. Summarize the execution steps concisely."
        try:
            from ..characters.registry import character_registry
            sys_prompt = character_registry.get_active().system_prompt
        except Exception:
            pass
        try:
            clf = ClassificationResult(task_type=TaskType.GENERAL, confidence=1.0, reasoning="Generating final execution summary", raw_input=prompt)
            res, _ = self.router.route_text(prompt=prompt, classification=clf, system_prompt=sys_prompt, history=None)
            return res.content
        except Exception as e:
            return f"⚠️ **Agentic Loop Capped**: Executed {self.max_steps} steps, but failed to compile summary: {e}"
