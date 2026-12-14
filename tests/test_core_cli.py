import json
import subprocess
import sys
from pathlib import Path

import pytest

from lecturesum import cli, config, core

@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "_home"
    home.mkdir()
    monkeypatch.setenv("LECTURE_SUM_HOME", str(home))
    monkeypatch.delenv("LECTURE_SUM_VAULT", raising=False)


SEGS = [
    {"start": 0, "end": 5, "text": " Hello world "},
    {"start": 5, "end": 6, "text": "."},
    {"start": 6, "end": 7, "text": "..."},
    {"start": 7, "end": 8, "text": "…"},
]


def test_fmt_ts():
    assert core.fmt_ts(0) == "0:00:00"
    assert core.fmt_ts(65) == "0:01:05"
    assert core.fmt_ts(3725.9) == "1:02:05"


def test_clean_drops_punct_only():
    out = core.clean_segments(SEGS)
    assert [s["text"] for s in out] == ["Hello world"]


def test_clean_collapses_repeats():
    out = core.clean_segments([{"start": 0, "end": 1, "text": "ก " + "ของ" * 20}])
    assert out[0]["text"] == "ก ของ"


def test_clean_drops_consecutive_dupes():
    segs = [{"start": i, "end": i + 1, "text": t} for i, t in enumerate(["a b", "a b", "c", "a b"])]
    assert [s["text"] for s in core.clean_segments(segs)] == ["a b", "c", "a b"]


def test_clean_normal_untouched():
    segs = [{"start": 0, "end": 1, "text": "The duty cycle is 50 percent."}]
    assert core.clean_segments(segs)[0]["text"] == "The duty cycle is 50 percent."


def test_course_single_and_case_insensitive(tmp_path):
    (tmp_path / "Lectures" / "CS101 Circuits").mkdir(parents=True)
    d = core.resolve_output_dir(tmp_path, "lecture", "circuits", config.load()["folders"])
    assert d == tmp_path / "Lectures" / "CS101 Circuits" / "Lectures"
    d = core.resolve_output_dir(tmp_path, "lecture", "CS101", config.load()["folders"])
    assert d.parent.name == "CS101 Circuits"


def test_course_multiple_error(tmp_path):
    res = tmp_path / "Lectures"
    (res / "Math A").mkdir(parents=True)
    (res / "Math B").mkdir()
    with pytest.raises(core.CliError) as e:
        core.resolve_output_dir(tmp_path, "lecture", "math", config.load()["folders"])
    assert "Math A" in str(e.value) and "Math B" in str(e.value)


def test_course_none_created(tmp_path):
    d = core.resolve_output_dir(tmp_path, "lecture", "NewCourse", config.load()["folders"])
    assert d == tmp_path / "Lectures" / "NewCourse" / "Lectures" and d.is_dir()


def test_other_types(tmp_path):
    assert core.resolve_output_dir(tmp_path, "meeting", None, config.load()["folders"]) == tmp_path / "Meetings"
    assert core.resolve_output_dir(tmp_path, "memo", None, config.load()["folders"]) == tmp_path / "Voice Memos"
    assert core.resolve_output_dir(tmp_path, "lecture", None, config.load()["folders"]) == tmp_path / "Lectures"


def test_unique_names(tmp_path):
    s, t = core.unique_names(tmp_path, "2026-01-01", "A/B: c")
    assert s.name == "2026-01-01 A-B- c.md"
    s.write_text("x")
    s2, t2 = core.unique_names(tmp_path, "2026-01-01", "A/B: c")
    assert s2.name.endswith("(2).md") and t2.name.endswith("(2) - transcript.md")
    s2.write_text("x")
    s3, t3 = core.unique_names(tmp_path, "2026-01-01", "A/B: c")
    assert "(3)" in s3.name and "(3)" in t3.name


@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    audio = tmp_path / "talk.m4a"
    audio.write_bytes(b"fake")
    monkeypatch.setenv("LECTURE_SUM_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(core, "find_ffprobe", lambda: "/x/ffprobe")
    monkeypatch.setattr(core, "find_claude", lambda: "/x/claude")
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-12-12", 3725.0))
    calls = {"n": 0}

    def fake_transcribe(a, m, lang):
        calls["n"] += 1
        return {"language": "en", "whisper_model": m, "segments": [
            {"start": 0, "end": 2, "text": "Hello"}, {"start": 70, "end": 72, "text": "Fourier"}]}

    monkeypatch.setattr(cli, "transcribe", fake_transcribe)
    return vault, audio, calls


def ok_claude(prompt, text, model):
    return subprocess.CompletedProcess([], 0, stdout="```markdown\n# 📝 Sum\nbody\n```", stderr="")


def test_cache_reuse(env, monkeypatch):
    vault, audio, calls = env
    monkeypatch.setattr(core, "run_claude", ok_claude)
    a = [str(audio), "--vault", str(vault)]
    assert cli.main(a) == 0
    assert cli.main(a) == 0
    assert calls["n"] == 1
    assert cli.main(a + ["--force-transcribe"]) == 0
    assert calls["n"] == 2


def test_summary_failure(env, monkeypatch):
    vault, audio, _ = env
    monkeypatch.setattr(core, "run_claude",
                        lambda *a: subprocess.CompletedProcess([], 2, stdout="", stderr="boom"))
    assert cli.main([str(audio), "--vault", str(vault)]) == 1
    files = list((vault / "Lectures").glob("*.md"))
    assert [f.name for f in files] == ["2026-12-12 talk - transcript.md"]


def test_happy_path(env, monkeypatch):
    vault, audio, _ = env
    cdir = vault / "Lectures" / "CS101 Circuits"
    cdir.mkdir(parents=True)
    (cdir / "CS101 Circuits - สรุปวิชา.md").write_text("x")
    monkeypatch.setattr(core, "run_claude", ok_claude)
    assert cli.main([str(audio), "--vault", str(vault), "--course", "CS101"]) == 0
    lec = cdir / "Lectures"
    summ = (lec / "2026-12-12 talk.md").read_text()
    trans = (lec / "2026-12-12 talk - transcript.md").read_text()
    assert summ.startswith("---\n") and "tags: [lecture, lecture-sum, CS101]" in summ
    assert "# 📝 Sum" in summ and "```" not in summ
    assert "[[2026-12-12 talk - transcript]]" in summ
    assert "[[CS101 Circuits - สรุปวิชา]]" in summ
    assert "language: en" in trans and "duration: 1:02:05" in trans
    assert "[0:01:10] Fourier" in trans


def test_no_summary_link_absent(env, monkeypatch):
    vault, audio, _ = env
    monkeypatch.setattr(core, "run_claude", ok_claude)
    assert cli.main([str(audio), "--vault", str(vault), "--course", "C1"]) == 0
    summ = (vault / "Lectures" / "C1" / "Lectures" / "2026-12-12 talk.md").read_text()
    assert "สรุปวิชา" not in summ


def test_vault_from_settings_file(tmp_path, monkeypatch):
    home = tmp_path / "home"; home.mkdir()
    vault = tmp_path / "v"; vault.mkdir()
    (home / "settings.json").write_text(json.dumps({"vault_path": str(vault)}))
    monkeypatch.setenv("LECTURE_SUM_HOME", str(home))
    monkeypatch.delenv("LECTURE_SUM_VAULT", raising=False)
    assert cli.default_vault() == str(vault)


def test_no_vault_configured_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    monkeypatch.delenv("LECTURE_SUM_VAULT", raising=False)
    audio = tmp_path / "a.m4a"; audio.write_bytes(b"x")
    monkeypatch.setattr(core, "find_ffprobe", lambda: "/bin/true")
    monkeypatch.setattr(core, "find_claude", lambda: "/bin/true")
    assert cli.main([str(audio)]) == 1
    assert "vault" in capsys.readouterr().err


def test_custom_folders_from_settings(tmp_path, monkeypatch):
    home = tmp_path / "home"; home.mkdir()
    (home / "settings.json").write_text(json.dumps({"folders": {"lecture": "04 - Resources", "meeting": "01 - Projects/Meetings", "memo": "02 - Ideas"}}))
    monkeypatch.setenv("LECTURE_SUM_HOME", str(home))
    assert core.resolve_output_dir(tmp_path, "memo", None, config.load()["folders"]) == tmp_path / "02 - Ideas"


def test_course_sanitized_and_prompt_rejects_unknown_type(tmp_path):
    import pytest
    folders = {"lecture": "Lectures", "meeting": "M", "memo": "V"}
    with pytest.raises(core.CliError):
        core.resolve_output_dir(tmp_path, "lecture", "../../evil", folders)
    d = core.resolve_output_dir(tmp_path, "lecture", "a/b", folders)
    assert d.parent.name == "a-b"
    d2 = core.resolve_output_dir(tmp_path, "lecture", ".hidden/x:y", folders)
    assert tmp_path in d2.parents and not any(p.startswith(".") for p in d2.relative_to(tmp_path).parts)
    with pytest.raises(core.CliError):
        core.resolve_output_dir(tmp_path, "lecture", "..", folders)
    with pytest.raises(ValueError):
        core.build_prompt("../x", "t", None, "2026-01-01", "en")
