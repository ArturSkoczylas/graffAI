"""Testy offline skilla „odpowiedzi-klientom” – bez wywoływania modelu.

Sprawdzają, że szablony, fakty i przypadki testowe są spójne, oraz że automatyczna ocena
(używana w demo i w scripts/uruchom_evale.py) działa poprawnie.
"""
import re
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import odpowiedzi as O  # noqa: E402
import zbuduj  # noqa: E402

TEMPLATES = O.load_templates()
IDS = {t["id"] for t in TEMPLATES}
CASES = O.load_cases()
FACTS = O.load_facts()


# --------------------------------------------------------------------------- szablony
@pytest.mark.parametrize("t", TEMPLATES, ids=lambda t: t["id"])
def test_template_structure(t):
    for key in ("id", "tytul", "kategoria", "tryb", "kiedy", "zrodlo"):
        assert t.get(key), f"{t['plik']}: brak pola {key}"
    assert t["plik"] == f"{t['id']}.md"
    assert t["tryb"] in ("klient", "pracownik")
    assert len(t["body"]) > 40


@pytest.mark.parametrize("t", TEMPLATES, ids=lambda t: t["id"])
def test_template_variables_declared(t):
    used = set(O.VAR_RE.findall(t["body"]))
    declared = set((t.get("zmienne") or {}).keys())
    assert used == declared, f"{t['id']}: w treści {used}, zadeklarowane {declared}"


@pytest.mark.parametrize("t", TEMPLATES, ids=lambda t: t["id"])
def test_no_bank_account_outside_transfer_template(t):
    if t["id"] != "dane-do-przelewu":
        assert not O.NRB_RE.search(t["body"])


def test_ids_unique():
    assert len(IDS) == len(TEMPLATES)


def test_staff_templates_marked():
    for tid in ("gotowe-zamowienie-odbior", "gotowe-zamowienie-wysylka", "dane-do-przelewu",
                "minima-logistyczne", "wizualizacja-obrazu"):
        assert next(t for t in TEMPLATES if t["id"] == tid)["tryb"] == "pracownik"


def test_links_match_facts():
    """Każdy link do strony drukarni w szablonach musi być na liście linków w fakty.yaml."""
    known = set(FACTS["linki"].values()) | {FACTS["firma"]["opinie_google"]}
    for t in TEMPLATES:
        for url in re.findall(r"https://gutenberg-drukarnia\.pl/[^\s)]*", t["body"]):
            assert url.rstrip(".,") in known, f"{t['id']}: nieznany link {url}"


# --------------------------------------------------------------------------- SKILL.md
def test_skill_index_up_to_date():
    text = (O.SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert zbuduj.render_skill_md(text, O.template_index(TEMPLATES)) == text, \
        "Uruchom: python scripts/zbuduj.py"


def test_skill_frontmatter():
    fm, _ = O.split_front_matter((O.SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert fm["name"] == "odpowiedzi-klientom"
    assert 20 < len(fm["description"]) < 1024


def test_prompt_contains_everything():
    p = O.build_prompt()
    for t in TEMPLATES:
        assert f"szablon: {t['id']}" in p
    assert "Miejska 14" in p and '"szkic"' in p


def test_zip(tmp_path):
    out = tmp_path / "s.zip"
    zbuduj.build_zip(out)
    names = zipfile.ZipFile(out).namelist()
    assert "odpowiedzi-klientom/SKILL.md" in names
    assert sum(n.startswith("odpowiedzi-klientom/szablony/") for n in names) == len(TEMPLATES)


# --------------------------------------------------------------------------- przypadki testowe
def test_cases_reference_existing_templates():
    for c in CASES:
        for tid in c.get("oczekiwane_szablony") or []:
            assert tid in IDS, f"{c['id']}: nieznany szablon {tid}"


def test_cases_unique_and_complete():
    assert len({c["id"] for c in CASES}) == len(CASES)
    for c in CASES:
        assert c.get("wiadomosc", "").strip() and c.get("tytul")


def test_expected_phrases_exist_in_sources():
    """Fraza wymagana w odpowiedzi musi gdzieś występować w szablonach/faktach/wiadomości
    – inaczej test wymagałby od modelu wymyślenia czegoś."""
    corpus = O._norm(O.build_prompt())
    for c in CASES:
        src = corpus + O._norm(c["wiadomosc"]) + O._norm(c.get("notatka", ""))
        for s in c.get("musi_zawierac", []):
            assert O._norm(s) in src, f"{c['id']}: „{s}” nie występuje w źródłach"


# --------------------------------------------------------------------------- ocena
ALLOWED = O.allowed_amounts()
CASE = next(c for c in CASES if c["id"] == "wysylka-platnosc")


def _ok(checks):
    return all(ch["ok"] for ch in checks)


def test_evaluate_good_answer():
    good = {"szablony": ["platnosc-i-realizacja"], "wymaga_czlowieka": False,
            "szkic": "Dzień dobry,\n\nczas realizacji to 3-4 dni robocze. Wysyłka kosztuje 20 zł, "
                     "powyżej 500 zł gratis; przy wysyłce płatność z góry.\n\nPozdrawiam"}
    checks = O.evaluate(CASE, good, ALLOWED)
    assert _ok(checks), [c for c in checks if not c["ok"]]


def test_evaluate_catches_invented_price():
    bad = {"szablony": ["platnosc-i-realizacja"], "wymaga_czlowieka": False,
           "szkic": "Dzień dobry, 3-4 dni, z góry, wysyłka 20 zł, gratis od 500 zł, "
                    "a ulotki kosztują 237 zł."}
    failed = [c["nazwa"] for c in O.evaluate(CASE, bad, ALLOWED) if not c["ok"]]
    assert failed == ["Tylko kwoty z szablonów / faktów"]


def test_evaluate_catches_wrong_template_and_leftovers():
    bad = {"szablony": ["tapety"], "wymaga_czlowieka": True,
           "szkic": "Witam, do zapłaty {{kwota}}. Konto 89 1090 2402 0000"}
    failed = {c["nazwa"] for c in O.evaluate(CASE, bad, ALLOWED) if not c["ok"]}
    assert {"Dobrany szablon", "Flaga „wymaga człowieka”", "Zaczyna się od „Dzień dobry”",
            "Brak niewypełnionych {{zmiennych}}", "Brak numeru konta"} <= failed


def test_parse_json_reply_variants():
    assert O.parse_json_reply('{"a": 1}') == {"a": 1}
    assert O.parse_json_reply('Oto wynik:\n```json\n{"a": 2}\n```') == {"a": 2}
    assert O.parse_json_reply('Wynik: {"a": 3} koniec') == {"a": 3}
    with pytest.raises(ValueError):
        O.parse_json_reply("brak jsona")


def test_evaluate_catches_robot_phrases():
    good = {"szablony": ["platnosc-i-realizacja"], "wymaga_czlowieka": False,
            "szkic": "Dzień dobry,\n\nwysyłka kurierem kosztuje 20 zł, powyżej 500 zł gratis, "
                     "płatność z góry, realizacja 3-4 dni.\n\nPozdrawiam"}
    assert _ok(O.evaluate(CASE, good, ALLOWED))
    bad = dict(good, szkic=good["szkic"].replace(
        "Pozdrawiam", "Pozostałe kwestie sprawdzi pracownik, który odpowie osobno.\n\nPozdrawiam"))
    failed = [ch["nazwa"] for ch in O.evaluate(CASE, bad, ALLOWED) if not ch["ok"]]
    assert failed == ["Brak zwrotów „z automatu”"]


def test_skill_style_rules_present():
    """Zasady z uwag drukarni (11.2026) muszą być w prompcie skilla."""
    p = O._norm(O.build_prompt())
    for phrase in ("może pani przesłać", "pełnych złotych", "w punktach", "plakaty na płótnie",
                   "a nie tekst do wklejenia"):
        assert phrase in p, phrase


# --------------------------------------------------------------------------- dwa kroki: wybór szablonów
def test_selection_prompt_has_index_only():
    p = O.build_selection_prompt()
    for t in TEMPLATES:
        assert f"`{t['id']}`" in p
    assert "Miejska 14" not in p                       # bez treści szablonów i faktów
    assert '"szablony"' in p


def test_prompt_with_selected_templates_only():
    p = O.build_prompt(template_ids=["przygotowanie-plikow"])
    assert "## szablon: przygotowanie-plikow" in p
    assert "## szablon: obrazy-sklep" not in p
    assert "wybrano szablony: przygotowanie-plikow" in p
    none = O.build_prompt(template_ids=[])
    assert "## szablon:" not in none and "żaden szablon nie pasował" in none
    assert O.build_prompt().count("## szablon:") == len(TEMPLATES)      # domyślnie wszystkie


@pytest.mark.parametrize("reply,expected", [
    ({"szablony": ["przygotowanie-plikow", "nie-ma-takiego", "przygotowanie-plikow"]}, ["przygotowanie-plikow"]),
    ('```json\n{"szablony": ["`obrazy-sklep`"], "powod": "x"}\n```', ["obrazy-sklep"]),
    ({"szablony": "obrazy-sklep"}, ["obrazy-sklep"]),
    ({"szablony": []}, []),
    ({"szablony": ["obrazy-sklep", "obrazy-informacje", "zdjecie-za-slabe", "prosba-o-opinie"]},
     ["obrazy-sklep", "obrazy-informacje", "zdjecie-za-slabe"]),
])
def test_parse_selection(reply, expected):
    assert O.parse_selection(reply, IDS) == expected


# --------------------------------------------------------------------------- wątki
@pytest.mark.parametrize("text", [
    "Dziękuję, 300 sztuk.\n\nW dniu pon., 23 lis 2026 o 10:12 Drukarnia Gutenberg <biuro@x.pl>\nnapisał(a):\n> Dzień dobry,\n> ile sztuk?",
    "Dziękuję, 300 sztuk.\n\nW dniu 24.11.2026 o 14:05, Drukarnia Gutenberg pisze:\n> ile sztuk?",
    "Dziękuję, 300 sztuk.\n\nOn Mon, Nov 23, 2026 at 10:12 AM Drukarnia <biuro@x.pl> wrote:\n> ile sztuk?",
    "Dziękuję, 300 sztuk.\n\n-----Original Message-----\nFrom: biuro@x.pl\nile sztuk?",
    "Dziękuję, 300 sztuk.\n\nOd: Drukarnia Gutenberg <biuro@x.pl>\nWysłano: poniedziałek, 23 listopada 2026 10:12\nile sztuk?",
    "Dziękuję, 300 sztuk.\n> ile sztuk?",
])
def test_split_thread(text):
    new, old = O.split_thread(text)
    assert new == "Dziękuję, 300 sztuk."
    assert "ile sztuk?" in old and not any(line.startswith(">") for line in old.splitlines())


def test_split_thread_without_quote_or_only_quote():
    assert O.split_thread("Od kiedy macie otwarte?\nPozdrawiam") == ("Od kiedy macie otwarte?\nPozdrawiam", "")
    only = "> stara wiadomość"
    assert O.split_thread(only) == (only, "")         # nic nie ginie


def test_request_with_history():
    req = O.build_request("PROMPT", "Zamawiam.\n\nW dniu 24.11.2026 o 14:05, Drukarnia pisze:\n> wycena 168 zł")
    assert req.index("<historia>") < req.index("<wiadomosc>")
    assert "wycena 168 zł" in req.split("<historia>")[1].split("</historia>")[0]
    assert req.split("<wiadomosc>")[1].split("</wiadomosc>")[0].strip() == "Zamawiam."


def test_thread_cases_have_history():
    for c in CASES:
        if c["id"].startswith("watek-"):
            assert O.split_thread(c["wiadomosc"])[1], c["id"]
