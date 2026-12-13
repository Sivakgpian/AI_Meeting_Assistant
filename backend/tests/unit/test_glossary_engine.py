"""Glossary correction engine: aliases, fuzzy matching, overlaps, case, punctuation, timing."""

from __future__ import annotations

from meetmind.glossary.engine import (
    Term,
    Token,
    apply_corrections,
    correct_tokens,
    find_corrections,
    split_edges,
    terms_fingerprint,
)
from meetmind.glossary.nemo import nemo_key_phrases, render_key_phrases
from meetmind.glossary.service import clean_aliases, parse_import_csv


def toks(text: str, segment: int = 0, start: float = 0.0, step: float = 0.5) -> list[Token]:
    return [
        Token(w, round(start + i * step, 3), round(start + (i + 1) * step - 0.1, 3), segment, 0.9)
        for i, w in enumerate(text.split())
    ]


def texts(tokens: list[Token]) -> str:
    return " ".join(t.text for t in tokens)


def test_split_edges_keeps_symbols_inside_terms() -> None:
    assert split_edges("(Kubernetes),") == ("(", "Kubernetes", "),")
    assert split_edges("C++") == ("", "C++", "")
    assert split_edges("Node.js.") == ("", "Node.js", ".")
    assert split_edges("...") == ("...", "", "")


def test_alias_multiword_to_single_word_keeps_span_timing() -> None:
    words = toks("we deploy on cooper netties today")
    new, corr = correct_tokens(words, [Term("Kubernetes", aliases=("cooper netties",))])
    assert texts(new) == "we deploy on Kubernetes today"
    assert len(corr) == 1
    c = corr[0]
    assert (c.original, c.replacement, c.method, c.score) == (
        "cooper netties",
        "Kubernetes",
        "alias",
        100.0,
    )
    k8s = new[3]
    assert k8s.start == words[3].start and k8s.end == words[4].end  # first start, last end
    assert (c.first, c.last, c.segment) == (3, 4, 0)


def test_alias_match_is_case_insensitive_and_keeps_punctuation() -> None:
    new, corr = correct_tokens(toks("Is it on Jenkin's?"), [Term("Jenkins", aliases=("jenkin's",))])
    assert texts(new) == "Is it on Jenkins?"
    assert corr[0].original == "Jenkin's?" and corr[0].replacement == "Jenkins?"


def test_same_word_count_keeps_each_word_timing() -> None:
    words = toks("the remote controll is ready")
    new, corr = correct_tokens(words, [Term("remote control", aliases=("remote controll",))])
    assert texts(new) == "the remote control is ready"
    assert [(t.start, t.end) for t in new] == [(t.start, t.end) for t in words]
    assert new[1].confidence == 0.9  # one-to-one replacement keeps confidence


def test_single_word_split_into_term_words_spreads_over_span() -> None:
    words = toks("open powerpoint now")
    new, _ = correct_tokens(words, [Term("Power BI dashboard", aliases=("powerpoint",))])
    assert texts(new) == "open Power BI dashboard now"
    assert new[1].start == words[1].start and new[3].end == words[1].end
    assert new[1].end <= new[2].start <= new[3].start
    assert new[4].text == "now" and new[4].start == words[2].start


def test_fuzzy_matches_spacing_and_small_spelling_errors() -> None:
    terms = [Term("PowerPoint"), Term("Kubernetes"), Term("Terraform")]
    new, corr = correct_tokens(
        toks("open the Power Point deck on kubernetis with terra form"), terms
    )
    assert texts(new) == "open the PowerPoint deck on Kubernetes with Terraform"
    assert {c.method for c in corr} == {"fuzzy"}
    assert all(87 <= c.score <= 100 for c in corr)


def test_case_restoration_only_for_cased_terms() -> None:
    terms = [Term("Kubernetes"), Term("remote control")]
    new, corr = correct_tokens(toks("kubernetes runs it. Remote control works"), terms)
    assert texts(new) == "Kubernetes runs it. Remote control works"
    assert [c.method for c in corr] == ["case"]


def test_lowercase_term_keeps_sentence_capital() -> None:
    new, _ = correct_tokens(
        toks("Remote controll."), [Term("remote control", ("remote controll",))]
    )
    assert texts(new) == "Remote control."


def test_case_sensitive_terms_need_exact_case_and_skip_fuzzy() -> None:
    terms = [Term("Go", aliases=("GoLang",), case_sensitive=True), Term("AWS", case_sensitive=True)]
    new, corr = correct_tokens(toks("we go with GoLang on aws and AWZ"), terms)
    assert texts(new) == "we go with Go on aws and AWZ"
    assert len(corr) == 1 and corr[0].original == "GoLang"


def test_conservative_fuzzy_rejects_unrelated_and_derived_words() -> None:
    terms = [Term("remote control"), Term("Kafka"), Term("PostgreSQL")]
    words = toks("the remote controls and a remote controller in cafe with progress")
    assert find_corrections(words, terms) == []


def test_never_touches_words_inside_other_replacements() -> None:
    terms = [Term("Kubernetes cluster", aliases=("cooper netties cluster",)), Term("Kubernetes")]
    new, corr = correct_tokens(toks("a cooper netties cluster"), terms)
    assert texts(new) == "a Kubernetes cluster"
    assert len(corr) == 1
    # A correct occurrence claims its words: "Kubernetes" inside "Kubernetes cluster" stays.
    new2, corr2 = correct_tokens(toks("Kubernetes cluster"), terms)
    assert corr2 == [] and texts(new2) == "Kubernetes cluster"


def test_windows_do_not_cross_segments() -> None:
    words = toks("we use cooper", segment=0) + toks("netties daily", segment=1, start=5)
    assert find_corrections(words, [Term("Kubernetes", aliases=("cooper netties",))]) == []


def test_overlapping_candidates_take_best_score_and_never_overlap() -> None:
    # "grafanna" alone (93) and "grafanna loki" (96) compete for the same word: the better wins.
    terms = [Term("Grafana"), Term("Grafana Loki"), Term("Prometheus")]
    corr = find_corrections(toks("grafanna loki and prometeus then grafanna"), terms)
    spans = [(c.first, c.last) for c in corr]
    assert all(a[1] < b[0] for a, b in zip(spans, spans[1:], strict=False))
    assert [(c.term, c.original) for c in corr] == [
        ("Grafana Loki", "grafanna loki"),
        ("Prometheus", "prometeus"),
        ("Grafana", "grafanna"),
    ]


def test_benchmark_false_positives_stay_untouched() -> None:
    # Found on the full AMI meeting: "market in" -> "marketing" and "um remote controls" ->
    # "remote control" were wrong. Joining words needs an exact letter match; a window that
    # already contains the correct term is never rewritten.
    terms = [Term("marketing"), Term("remote control"), Term("PowerPoint")]
    words = toks("we market in Europe and um remote controls sell, see the Power Point")
    corr = find_corrections(words, terms)
    assert [(c.original, c.replacement) for c in corr] == [("Power Point", "PowerPoint")]


def test_apply_corrections_noop_and_empty_inputs() -> None:
    words = toks("nothing to fix here")
    assert apply_corrections(words, []) == words
    assert correct_tokens([], [Term("x")]) == ([], [])
    assert correct_tokens(words, []) == (words, [])


def test_fingerprint_is_order_independent_and_content_sensitive() -> None:
    a = [Term("Kubernetes", ("k8s",)), Term("Grafana")]
    b = [Term("Grafana"), Term("Kubernetes", ("k8s",))]
    assert terms_fingerprint(a) == terms_fingerprint(b)
    assert terms_fingerprint(a) != terms_fingerprint([Term("Kubernetes"), Term("Grafana")])


def test_nemo_key_phrases_dedupes_and_skips_aliases() -> None:
    terms = [Term("Kubernetes", ("cooper netties",)), Term("kubernetes"), Term(" Power  BI ")]
    assert nemo_key_phrases(terms) == ["Kubernetes", "Power BI"]
    assert render_key_phrases(terms) == "Kubernetes\nPower BI\n"
    assert render_key_phrases([]) == ""


def test_clean_aliases_and_csv_import() -> None:
    assert clean_aliases([" k8s ", "K8S", "", "Kubernetes", "kube  ctl"], "Kubernetes") == [
        "k8s",
        "kube ctl",
    ]
    rows, errors = parse_import_csv(
        "term,aliases,case_sensitive\n"
        "Kubernetes,cooper netties|kuber nettis,false\n"
        '"Power BI","power bee eye; powerbi",\n'
        "\n"
        "AWS,,yes\n"
        ",missing term,\n"
        "Bad,x,maybe\n"
    )
    assert [(r.term, r.aliases, r.case_sensitive) for r in rows] == [
        ("Kubernetes", ["cooper netties", "kuber nettis"], False),
        ("Power BI", ["power bee eye", "powerbi"], None),
        ("AWS", [], True),
    ]
    assert len(errors) == 2 and errors[0].startswith("line 6") and "maybe" in errors[1]
