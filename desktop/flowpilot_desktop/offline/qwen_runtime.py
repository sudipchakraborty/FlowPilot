"""! Run one local Qwen inference without a server or a Qt dependency."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def _object(pairs):
    """! Reject repeated fields instead of accepting a later command override."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid_number(_value):
    raise ValueError


def _decode(output):
    """! Accept exactly one object and the optional llama-completion end marker."""
    try:
        text = output.decode("utf-8").strip().removesuffix("[end of text]")
        result = json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_number)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (ValueError, RecursionError):
        raise ValueError("Qwen returned an invalid command. Try a shorter request.") from None


@dataclass(frozen=True)
class QwenRuntime:
    """! A local llama.cpp runner and a ChatML-compatible Qwen GGUF model.

    @param executable Absolute path to llama-completion.
    @param model Absolute path to the downloaded GGUF weights.
    """

    executable: Path
    model: Path

    @classmethod
    def configured(cls):
        """! Use the per-user installation unless the host supplies explicit paths."""
        local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        folder = Path(local) / "FlowPilot" / "qwen"
        location = os.environ.get("FLOWPILOT_QWEN_HOME")
        if not location:
            # A local pointer shares an existing installation without copying a model into each app.
            try:
                location = (folder / "runtime.txt").read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError):
                location = None
        home = Path(location) if location else folder
        return cls(
            Path(os.environ.get("FLOWPILOT_QWEN_RUNNER") or home / "llama" / "llama-completion.exe"),
            Path(os.environ.get("FLOWPILOT_QWEN_MODEL") or home / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
        )

    def available(self) -> bool:
        """! Check local files only. Reject UNC paths before any file access."""
        paths = (self.executable, self.model)
        if any(not path.is_absolute() or path.as_posix().startswith("//") for path in paths):
            return False
        if os.name == "nt" and self.executable.suffix.lower() != ".exe":
            return False
        return self.model.suffix.lower() == ".gguf" and all(path.is_file() for path in paths)

    def complete(self, system: str, request: str, schema: dict) -> dict:
        """! Generate a JSON proposal. The caller must validate it against the workspace.

        @param system Trusted task instructions.
        @param request User text, kept out of the process command line.
        @param schema Host-supplied JSON schema constraining generation.
        @return One parsed proposal, never an executable command.
        """
        if not self.available():
            raise ValueError("Local Qwen is unavailable. Check the runner and model paths or type help.")
        # A pasted ChatML delimiter must stay inside the user turn.
        user = request.replace("<|", r"\u003c|")
        prompt = (f"<|im_start|>system\n{system}<|im_end|>\n"
                  f"<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n")
        # Inherit OS essentials only. In particular, llama.cpp environment settings
        # must not introduce a remote model, extra logging or a prompt cache.
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH", "USERPROFILE")
               if key in os.environ}
        try:
            with TemporaryDirectory(prefix="qwen-command-") as folder:
                source = Path(folder) / "input.txt"
                source.write_bytes(prompt.encode("utf-8"))
                args = [
                    str(self.executable), "-m", str(self.model), "-t", "3", "-tb", "3", "-ngl", "0",
                    "-c", "1536", "-b", "128", "-ub", "128", "-n", "170", "--no-warmup",
                    "--no-conversation", "--no-display-prompt", "--no-escape", "--simple-io", "--temp", "0",
                    "--json-schema", json.dumps(schema, separators=(",", ":")), "-f", str(source),
                    "--log-verbosity", "1", "--color", "off",
                ]
                completed = subprocess.run(
                    args, cwd=self.executable.parent, env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except subprocess.TimeoutExpired:
            raise ValueError("Local Qwen timed out. Retry with a shorter request.") from None
        except (OSError, subprocess.CalledProcessError):
            raise ValueError("Could not run local Qwen. Check the runner and model installation.") from None
        return _decode(completed.stdout)
