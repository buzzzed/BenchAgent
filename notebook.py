"""Lab notebook: short lessons about the bench's parts, carried from one run to the next.

Each run starts with no memory, so a trick that worked yesterday ("read once per bit, after one full
integration period") would be forgotten. After every run the agent writes down a few durable,
measured lessons per part. They're stored in notebook/notes.json (plain JSON, fine to edit or
delete by hand) and shown to the model at the start of the next run, under the part they belong to.

Notes are written by the model, so they're hints, not ground truth: the prompt says to trust fresh
measurements over a note that disagrees.
"""
import json
import os
import re
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
GENERAL = "general"
MAX_NOTES_PER_PART = 12
MAX_NOTE_CHARS = 300


def notebook_path() -> Path:
    return Path(os.getenv("NOTEBOOK_FILE") or HERE / "notebook" / "notes.json")


def load(path: Path | None = None) -> dict:
    path = path or notebook_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save(notes: dict, path: Path | None = None):
    path = path or notebook_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(notes, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def add(notes: dict, part: str, note: str, outcome: str, when: str | None = None) -> bool:
    """Add one lesson. Returns False if it's empty or already there. Keeps the newest MAX_NOTES_PER_PART."""
    note = " ".join(note.split())[:MAX_NOTE_CHARS]
    if not note:
        return False
    entries = notes.setdefault(part, [])
    if any(_norm(e["note"]) == _norm(note) for e in entries):
        return False
    entries.append({"note": note, "outcome": outcome, "date": when or date.today().isoformat()})
    del entries[:-MAX_NOTES_PER_PART]
    return True


def _source(entry: dict) -> str:
    outcome = entry.get("outcome", "")
    return f"from a {outcome} run" if outcome in ("success", "failure") else outcome


def prompt_section(notes: dict, part_names: list[str]) -> str:
    """Notes for the parts on this bench (plus general ones), formatted for the system prompt."""
    lines = []
    for part in part_names + [GENERAL]:
        entries = notes.get(part) or []
        if not entries:
            continue
        lines.append(f"- **{part}**")
        lines += [f"  - {e['note']} _({_source(e)}, {e['date']})_" for e in entries]
    if not lines:
        return "No notes yet. This is the first run with these parts."
    return "\n".join(lines)


EXTRACT_PROMPT = """You keep a lab notebook for a hardware bench. Read the run below and write down
lessons that will help a FUTURE run with the same parts reach its goal faster.

Rules:
- Only facts this run's output actually demonstrated (with numbers), or mistakes that wasted steps AND the
  fix that was then shown to work. No generic advice ("check the wiring"), nothing already in the notes.
- Never record explanations or causes the run didn't confirm. If the run failed without finding the cause,
  record only what was observed ("readings stayed identical at 1713 with zero noise across 10 reads"),
  not a theory about why. Words like "may", "might", "suggests", "probably", "likely" mean it's a guess:
  leave it out.
- Don't contradict an existing note unless this run's output directly disproved it.
- Each lesson is one line, specific and reusable: settings that worked, limits that were measured, traps hit.
- At most 5 lessons. If there's nothing new and solid, reply with exactly: NONE
- Format each line as   <part name>: <lesson>
  where <part name> is exactly one of: {parts}
  (use "general" for lessons about the Pi, timing, or the tools rather than one part).

Existing notes:
{existing}"""

# A lesson containing any of these is a guess, not a measured fact, so it's dropped.
HEDGES = re.compile(r"\b(may|might|maybe|suggests?|probably|likely|possibly|perhaps|seems?|appears? to|could be|"
                    r"presumably|unclear|i think|not sure)\b", re.I)

LINE = re.compile(r"^\s*(?:[-*\d.)]+\s*)?\**([^:*]{1,80}?)\**\s*:\s*(.+)$")


def parse_lessons(text: str, part_names: list[str]) -> list[tuple[str, str]]:
    """Turn '<part>: <lesson>' lines into (part, lesson) pairs. Dropped: lines naming an unknown part (so
    stray 'Label: value' text can't sneak in) and hedged lessons (guesses, not measured facts)."""
    if not text or text.strip().upper().startswith("NONE"):
        return []
    known = {_norm(p): p for p in part_names + [GENERAL]}
    lessons = []
    for line in text.splitlines():
        match = LINE.match(line)
        if not match:
            continue
        part = known.get(_norm(match.group(1)))
        lesson = match.group(2).strip()
        if part and lesson and lesson.upper() != "NONE" and not HEDGES.search(lesson):
            lessons.append((part, lesson))
    return lessons[:5]


def transcript(messages: list, limit: int = 30000) -> str:
    """A compact text version of the run for the extraction call (newest material kept if too long)."""
    out = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        content = m.get("content") or ""
        if role == "assistant" and m.get("tool_calls"):
            for call in m["tool_calls"]:
                fn = call.get("function", {})
                content += f"\n[calls {fn.get('name')}] {fn.get('arguments', '')[:3000]}"
        out.append(f"### {role}\n{content}")
    text = "\n\n".join(out)
    return text if len(text) <= limit else "...(earlier part of the run cut)...\n" + text[-limit:]
