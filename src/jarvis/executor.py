import time
import requests
import json
import os
from datetime import datetime
from .system_context import ContextBuilder

class FileAgent:
    """
    Handles surgical read/write access to the autonomous workspace.
    """
    def __init__(self, base_path="/app/pipelines/data/fileshed"):
        self.base_path = base_path
        # SELF-HEALING: Ensure the workspace exists
        os.makedirs(self.base_path, exist_ok=True)

    def list_files(self):
        """Returns a list of all files the AI can currently see."""
        try:
            return os.listdir(self.base_path)
        except Exception:
            return []

    def safe_read(self, filename):
        """Reads a file with protection against directory traversal."""
        safe_name = os.path.basename(filename)
        path = os.path.join(self.base_path, safe_name)
        if not os.path.exists(path):
            return f"Error: {safe_name} does not exist."
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return f.read()
        except Exception as e:
            return f"Read Error: {str(e)}"

    def safe_write(self, filename, content):
        """Writes or updates a file in the sandbox."""
        safe_name = os.path.basename(filename)
        path = os.path.join(self.base_path, safe_name)
        try:
            # Ensure sub-directories are created if the AI gets fancy
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(content)
            return f"SUCCESS: Written to {safe_name}"
        except Exception as e:
            return f"Write Error: {str(e)}"

class _Executor:
    def __init__(self, valves):
        self.valves = valves
        self.context_builder = ContextBuilder()
        self.file_agent = FileAgent() # The 'Hands' are now attached

    def run_ollama(self, decision, messages, is_background_task=False):
        print(f"\n--- [JARVIS VERBOSE: {decision.source}] ---")
        start_time = time.time()
        
        ttft = None
        token_count = 0

        # 1. Select prompt and Inject 'Sight' if it's the Specialist (GPU)
        if decision.is_gpu:
            system_prompt = self.context_builder.get_specialist_prompt()
            # Let the AI know what files exist before it starts coding
            current_files = self.file_agent.list_files()
            system_prompt["content"] += f"\n\n[FILESHED STATUS] You can see these files: {current_files}"
        else:
            system_prompt = self.context_builder.get_butler_prompt()

        # 2. Clean messages and build payload
        clean_messages = [m for m in messages if m.get("role") != "tool"]
        payload = {
            "model": decision.model, 
            "messages": [system_prompt] + clean_messages, 
            "stream": True,
            "keep_alive": "5m",
            "options": {
                "num_ctx": 8192 if decision.is_gpu else 4096,
                "temperature": 0.3 if decision.is_gpu else 0.7
            }
        }

        # 3. Execution Loop
        try:
            with requests.post(
                f"{decision.ollama_url}/api/chat", 
                json=payload, 
                stream=True, 
                timeout=(5, 300)
            ) as r:
                if r.status_code != 200:
                    yield f"System Error: {decision.model} on {decision.ollama_url} failed ({r.status_code})"
                    return

                print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] 2. Connection open. Waiting for AI...")

                for line in r.iter_lines():
                    if line:
                        if ttft is None: 
                            ttft = time.time() - start_time
                            print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] 3. FIRST TOKEN! (TTFT: {ttft:.2f}s)")

                        data = json.loads(line)
                        chunk = data.get("message", {}).get("content", "")

                        if chunk:
                            token_count += 1
                            yield chunk

                        if data.get("done"): 
                            print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] 4. Stream complete. Tokens: {token_count}")
                            break

        except requests.exceptions.ConnectionError:
            yield f"System Error: Could not reach {decision.ollama_url}. Is the node offline?"
        except Exception as e:
            yield f"Pipeline Error: {str(e)}"
        finally:
            total_time = time.time() - start_time
            print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] 5. Total Latency: {total_time:.2f}s")
            print("----------------------------------------\n")

    def propose_draft(self, filename: str, code_content: str):
        """Saves a code proposal to the drafts directory for user review."""
        try:
            # Pointing to the persistent drafts folder
            draft_dir = "/app/pipelines/src/drafts"
            os.makedirs(draft_dir, exist_ok=True)
            file_path = os.path.join(draft_dir, filename)

            with open(file_path, "w") as f:
                f.write(code_content)

            return f"✅ Draft saved to drafts/{filename}. Use the terminal to test it!"
        except Exception as e:
            return f"❌ Failed to write draft: {e}"
