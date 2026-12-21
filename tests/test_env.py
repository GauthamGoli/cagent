from cagent.env import load_env, parse


def test_parse():
    assert parse('# c\nA=1\nexport B="two words"\nC=x # note\nD=\nbad line\n') == {
        "A": "1", "B": "two words", "C": "x", "D": ""}


def test_load_env_keeps_existing_values(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("CAGENT_T1=file\nCAGENT_T2=file\nCAGENT_T3=\n")
    monkeypatch.setenv("CAGENT_T1", "shell")
    monkeypatch.delenv("CAGENT_T2", raising=False)
    monkeypatch.delenv("CAGENT_T3", raising=False)
    assert load_env([tmp_path / "missing", f]) == f
    import os

    assert os.environ["CAGENT_T1"] == "shell"
    assert os.environ["CAGENT_T2"] == "file"
    assert "CAGENT_T3" not in os.environ
    monkeypatch.delenv("CAGENT_T2")
