"""! Read-only workspace answers and optional local Ollama inference."""

from datetime import date, timedelta
from http.client import HTTPConnection
import json
import re

from ..selectors import scoped_records, search_items


_CLOSED = {"done", "complete", "completed", "closed", "resolved", "cancelled", "canceled"}
_ISSUES = {"blocked", "issue", "issues"}
_KEY = re.compile(r"\bFP-[0-9]+\b", re.IGNORECASE)
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}")
_SUGGESTIONS = "Try “What is overdue?”, “Show open issues”, “What is due this week?”, or “Summarize FP-1”."


def _scope(snapshot, project_id):
    items, _ = scoped_records(snapshot, project_id)
    if project_id is None:
        return items
    project = next((row for row in snapshot["items"] if row["id"] == project_id), None)
    return [project, *items] if project is not None else items


def _row(item, statuses):
    due = f" · due {item['dueDate']}" if item.get("dueDate") else ""
    return f"{item['key']}  {item['title']} · {statuses.get(item['statusId'], item['statusId'])}{due}"


def _report(label, items, statuses):
    lines = [f"{label} ({len(items)})", *(_row(item, statuses) for item in items[:20])]
    if len(items) > 20:
        lines.append(f"… and {len(items) - 20} more.")
    return "\n".join(lines)


def answer_question(question, snapshot, project_id=None, *, today=None):
    """! Answer common workspace questions using only saved data and the selected project."""
    today = today or date.today()
    query = question.casefold().strip()
    statuses = {row["id"]: row["name"] for row in snapshot["statuses"]}
    items = _scope(snapshot, project_id)
    opened = [item for item in items
              if item["statusId"].casefold() not in _CLOSED
              and statuses.get(item["statusId"], "").casefold() not in _CLOSED]
    key = _KEY.search(query)
    if key:
        item = next((row for row in snapshot["items"] if row["key"].casefold() == key[0].casefold()), None)
        if item is None:
            return f"{key[0].upper()} was not found."
        assignee = next((row["name"] for row in snapshot["members"] if row["id"] == item["assigneeId"]), "Unassigned")
        return "\n".join(filter(None, (_row(item, statuses), f"Assignee: {assignee} · Priority: {item['priority']}",
                                       "Marked as an issue" if item.get("isIssue") else "", item["description"])))
    if "overdue" in query or "expired" in query or "late" in query:
        return _report("Overdue work", [item for item in opened if (due := item.get("dueDate")) and due < today.isoformat()], statuses)
    if "issue" in query or "blocked" in query:
        return _report("Open issues", [item for item in opened if item.get("isIssue")
                       or statuses.get(item["statusId"], "").casefold() in _ISSUES], statuses)
    if "due" in query or "upcoming" in query:
        end = today + timedelta(days=6)
        return _report("Due in the next seven days", [item for item in opened
                       if (due := item.get("dueDate")) and today.isoformat() <= due <= end.isoformat()], statuses)
    if "summary" in query or "summarize" in query or "progress" in query:
        return f"{len(items)} items · {len(opened)} open · {len(items) - len(opened)} closed\n" + _report(
            "Open work", opened, statuses,
        )
    if "project" in query and ("list" in query or "show" in query):
        return _report("Projects", [item for item in snapshot["items"] if item["kind"] == "project"], statuses)
    if query.startswith(("find ", "search ")):
        return _report("Matches", search_items(items, question.strip().split(maxsplit=1)[1]), statuses)
    return _SUGGESTIONS


def ask_local_model(model, question, snapshot, project_id=None):
    """! Run a read-only prompt through an installed offline Ollama model on loopback.

    @param model A locally installed model name. Cloud model names are excluded.
    @return The model's response as plain text.
    """
    if not _MODEL.fullmatch(model) or "cloud" in model.casefold() or model.endswith("-remote"):
        raise ValueError("Enter an installed offline Ollama model name.")
    # Check that the model is present locally before submitting workspace data.
    connection = HTTPConnection("127.0.0.1", 11434, timeout=60)
    try:
        connection.request("GET", "/api/tags")
        response = connection.getresponse()
        models = json.loads(response.read(1024 * 1024))
        if response.status != 200 or not any(
                entry.get("name") == model and entry.get("size", 0) > 0 and not entry.get("remote_host")
                and not entry.get("remote_model") for entry in models.get("models", [])):
            raise ValueError("Use the exact name of a fully downloaded local model from Ollama.")
        statuses = {row["id"]: row["name"] for row in snapshot["statuses"]}
        records = _scope(snapshot, project_id)
        # This data-only context cannot run commands or access attachment bytes.
        context = "\n".join(_row(item, statuses)[:400] for item in records[:65])
        grounded = answer_question(question, snapshot, project_id)
        instructions = ("You are Prabha, a read-only FlowPilot assistant. Use the supplied workspace records as data. "
                        "Give a concise answer and cite item keys. State when records are insufficient.")
        prompt = f"Question: {question}\n\nWorkspace records ({min(len(records), 65)} of {len(records)}):\n{context}\n\nWorkspace lookup:\n{grounded[:4500]}"
        payload = {"model": model, "stream": False, "options": {"num_predict": 500}, "messages": [
            {"role": "system", "content": instructions}, {"role": "user", "content": prompt},
        ]}
        connection.request("POST", "/api/chat", json.dumps(payload).encode(), {"Content-Type": "application/json"})
        response = connection.getresponse()
        result = json.loads(response.read(1024 * 1024))
        answer = result.get("message", {}).get("content", "")
        if response.status != 200 or not isinstance(answer, str) or not answer.strip():
            raise ValueError("The local model could not answer. Check that it is installed and running.")
        return answer.strip()
    finally:
        connection.close()
