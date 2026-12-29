import json

import notebook

PARTS = ["Green LED", "VEML7700 ambient light sensor"]


def test_add_dedupes_and_caps():
    notes = {}
    assert notebook.add(notes, "Green LED", "Use 25 bit/s.", "success")
    assert not notebook.add(notes, "Green LED", "use 25  bit/s", "success")  # same text, different case/spacing
    assert not notebook.add(notes, "Green LED", "   ", "success")
    for i in range(notebook.MAX_NOTES_PER_PART + 5):
        notebook.add(notes, "Green LED", f"lesson {i}", "success")
    assert len(notes["Green LED"]) == notebook.MAX_NOTES_PER_PART
    assert notes["Green LED"][-1]["note"] == f"lesson {notebook.MAX_NOTES_PER_PART + 4}"  # newest kept


def test_long_notes_are_trimmed():
    notes = {}
    notebook.add(notes, "general", "x" * 1000, "failure")
    assert len(notes["general"][0]["note"]) == notebook.MAX_NOTE_CHARS


def test_prompt_section_only_shows_bench_parts_and_general():
    notes = {}
    notebook.add(notes, "Green LED", "green works", "success", "2026-01-01")
    notebook.add(notes, "Old part", "not on the bench any more", "success")
    notebook.add(notes, "general", "Pi has no internet", "failure", "2026-01-02")
    text = notebook.prompt_section(notes, PARTS)
    assert "green works" in text and "from a success run" in text
    assert "Pi has no internet" in text and "from a failure run" in text
    assert "not on the bench" not in text


def test_empty_notebook_message():
    assert "No notes yet" in notebook.prompt_section({}, PARTS)


def test_parse_lessons_formats_and_unknown_parts():
    text = ("- Green LED: 25 bit/s works\n"
            "2. **VEML7700 ambient light sensor**: wait one IT before reading\n"
            "general: the Pi has no internet\n"
            "Mystery Widget: unknown part, dropped\n"
            "OUTCOME: GOAL MET\n"
            "this line has no colon so it is ignored")
    assert notebook.parse_lessons(text, PARTS) == [
        ("Green LED", "25 bit/s works"),
        ("VEML7700 ambient light sensor", "wait one IT before reading"),
        ("general", "the Pi has no internet"),
    ]
    assert notebook.parse_lessons("NONE", PARTS) == []


def test_load_and_save_round_trip(tmp_path, monkeypatch):
    path = tmp_path / "nb" / "notes.json"
    monkeypatch.setenv("NOTEBOOK_FILE", str(path))
    assert notebook.load() == {}
    notes = {}
    notebook.add(notes, "Green LED", "hello", "success")
    notebook.save(notes)
    assert notebook.load()["Green LED"][0]["note"] == "hello"
    path.write_text("{broken")
    assert notebook.load() == {}  # a damaged file never breaks a run


def test_transcript_keeps_newest_part():
    messages = [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "goal"},
                {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "run_on_pi", "arguments": json.dumps({"code": "print(1)"})}}]},
                {"role": "tool", "content": "x" * 50000 + "THE END"}]
    text = notebook.transcript(messages, limit=1000)
    assert "SYSTEM" not in text and text.endswith("THE END") and "cut" in text


def test_hedged_guesses_are_not_saved():
    text = ("VEML7700 ambient light sensor: interrupt flags may be latching and blocking conversions\n"
            "VEML7700 ambient light sensor: high bits set suggest the sensor is stuck\n"
            "Green LED: probably needs more current\n"
            "Green LED: adds +252 counts at x2/100 ms when bent over the sensor")
    assert notebook.parse_lessons(text, PARTS) == [("Green LED", "adds +252 counts at x2/100 ms when bent over the sensor")]
