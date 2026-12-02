"""checklist.yaml is edited by journalists in GitHub's web editor. Every
mistake must stop the run with a plain message, never quietly remove a box.
(From an independent review on 19 Nov 2026.)"""
import pytest

from databaiz import analyse, run as run_mod
from databaiz.checklist import ChecklistError, parse_checklist
from databaiz.config import CONFIG_DIR, load_sources

ORIG = (CONFIG_DIR / "checklist.yaml").read_text()
IDS = [s.id for s in load_sources()]
def P(t): return parse_checklist(t, IDS)

def test_shipped_file_loads(): assert len(P(ORIG)["levels"]["5"]["extra"]) == 2
def test_unquoted_level_keys_accepted():
    assert P(ORIG.replace('"3":', '3:').replace('"4":', '4:').replace('"5":', '5:'))["levels"]["3"]["always"]
@pytest.mark.parametrize("edit,msg", [
    (lambda t: t.replace('- "A second document or source supports the lead"', '- Corroboration: a second doc'), "colon"),
    (lambda t: t.replace('    extra:', '    extras:'), "unknown word 'extras'"),
    (lambda t: t.replace('- when: {severity', '- wen: {severity'), "unknown word 'wen'"),
    (lambda t: t.replace('        box: "High', '        text: "High'), "unknown word 'text'"),
    (lambda t: t.replace('{source: [odpp, kenya_law_judgments], category', '{sources: [odpp], category'), "unknown word 'sources'"),
    (lambda t: t.replace('source: [odpp,', 'source: [odp,'), "not a known source"),
    (lambda t: t.replace('      - "The issuing', '\t- "The issuing'), "not tabs"),
    (lambda t: t.split('  "5":')[0], "exactly"),
    (lambda t: t.replace('levels:', 'level:'), "unknown word 'level'"),
    (lambda t: t.replace('ai_suggestions_per_level: 2', 'ai_suggestions_per_level: two'), "whole number"),
    (lambda t: t + '  "4":\n    always: ["x"]\n', "appears twice"),
    (lambda t: t + '  "6":\n    always: ["x"]\n', "exactly"),
    (lambda t: t.replace('{severity: [High]}', '{}'), "empty"),
])
def test_bad_edits_give_a_clear_error(edit, msg):
    with pytest.raises(ChecklistError, match=msg): P(edit(ORIG))
def test_lowercase_and_single_string_are_normalised():
    ck = P(ORIG.replace('category: [Prosecutions, Courts]', 'category: prosecutions').replace('[High]', '[high]'))
    ex = ck["levels"]["5"]["extra"]
    assert ex[0]["when"]["category"] == ["Prosecutions"] and ex[1]["when"]["severity"] == ["High"]
def test_always_as_single_string_is_one_box_not_characters():
    ck = P(ORIG.replace('    always:\n      - "A second document or source supports the lead"', '    always: "A second document or source supports the lead"'))
    assert ck["levels"]["4"]["always"] == ["A second document or source supports the lead"]



def test_none_flags_show_the_dashboard_safety_note():
    lead = dict(analyse._EMPTY, is_newsworthy=True, skip_reason="", headline="h", summary="s", quote="q",
                category="Other", severity="Low", severity_rule="LOW", legal_flags="None.")
    assert analyse.validate(lead)["legal_flags"] == ""


def test_ai_suggestion_repeating_a_fixed_box_is_dropped():
    ck = P(ORIG)
    lead = {"category": "Other", "severity": "Low",
            "human_checks": {"5": ["No court order restricting publication", "Ask the county lawyer about the 2019 ruling"]}}
    run_mod.apply_checklist(load_sources_by_id()["hansard_na"], lead, ck)
    ai = [x for x in lead["human_checks"]["5"] if x.startswith(run_mod.AI_PREFIX)]
    assert ai == [run_mod.AI_PREFIX + "Ask the county lawyer about the 2019 ruling"]


def test_level_5_always_covers_sub_judice_defamation_and_data_protection():
    text = " ".join(P(ORIG)["levels"]["5"]["always"]).lower()
    assert "sub judice" in text and "defamation" in text and "personal data" in text


def test_broken_checklist_stops_run_before_anything_happens(tmp_path, monkeypatch, capsys):
    import shutil
    from databaiz import config
    for f in CONFIG_DIR.iterdir():
        shutil.copy(f, tmp_path / f.name)
    (tmp_path / "checklist.yaml").write_text(ORIG.replace('    extra:', '    extras:'))
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    called = []
    monkeypatch.setattr(run_mod.Runner, "run_source", lambda self, s: called.append(s))
    assert run_mod.main(["--dry-run", "--provider", "mock"]) == 2
    out = capsys.readouterr().out
    assert "Setup problem" in out and "extras" in out and not called


def load_sources_by_id():
    return {s.id: s for s in load_sources()}
