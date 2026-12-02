"""Level 2 against REAL Hansard text (Senate, 26 Nov 2026), from a live test
with a real AI on 2 Dec 2026. Parliament's PDFs break words when their text
is extracted ("pension c ontributions", "The C ommittee"). The AI quoted the
document correctly, but the old check said "quote not found". These tests
keep the fix, and keep catching invented quotes and figures."""
from databaiz import verify

# Copied exactly as the PDF extractor produced it (stray spaces included).
SENATE = (
    "[[page 24]] The C ommittee established that the Technical University of Kenya (TUK) had since "
    "July 2009 deducted pension c ontributions from its employees , but failed to remit both employee "
    "and employer contributions to the scheme over an extended period of time. By June, 2024, the "
    "unremitted contributions stood at approximately Kshs4.1 billion. The C ommittee further establi "
    "shed that the scheme's deficit had reached approximately Kshs589 million by June, 2024. "
    "[[page 25]] Madam Temporary Speaker, the Committee, having investigated the matter in accordance "
    "with its mandate und er Standing Orders No.228(4) of the Senate Standing Orders recommends as follows-"
)
REAL_QUOTE = ("The Committee established that the Technical University of Kenya (TUK) had since July 2009 "
              "deducted pension contributions from its employees, but failed to remit both employee and "
              "employer contributions to the scheme over an extended period of time.")


def lead(quote, figures=()):
    return {"quote": quote, "figures": list(figures), "headline": "", "summary": ""}


def test_real_ai_quote_is_found_despite_broken_pdf_words():
    r = verify.check(lead(REAL_QUOTE), SENATE)
    assert r["quote_verified"] and r["quote_page"] == 24 and r["quote_match"] == "spacing"


def test_clean_quote_is_an_exact_match():
    r = verify.check(lead("the unremitted contributions stood at approximately Kshs4.1 billion"), SENATE)
    assert r["quote_verified"] and r["quote_match"] == "exact"


def test_planted_lie_in_quote_still_fails():
    for lie in (REAL_QUOTE.replace("July 2009", "July 2019"),
                REAL_QUOTE.replace("failed to remit", "refused to remit"),
                REAL_QUOTE.replace("employees,", "staff,")):
        assert not verify.check(lead(lie), SENATE)["quote_verified"], lie


def test_number_after_a_full_stop_is_found():
    r = verify.check(lead(REAL_QUOTE, ["228(4)", "Kshs4.1 billion", "Kshs589 million"]), SENATE)
    assert r["figures_ok"], r["figures_checked"]


def test_decimals_are_still_not_split():
    # "4.1 billion" must not make a bare "1" or "1 billion" look present.
    assert not verify.figure_present("1 billion", verify.normalise(SENATE))
    assert not verify.figure_present("Kshs4.2 billion", verify.normalise(SENATE))


def test_invented_figure_still_fails():
    r = verify.check(lead(REAL_QUOTE, ["Kshs5.1 billion"]), SENATE)
    assert not r["figures_ok"]


# Live National Assembly debate, 26 Nov 2026: debt is discussed in trillions.
DEBT = ("Kenya's economy has expanded from approximately Ksh6.4 billion at Independence to an estimated "
        "value of Ksh19.6 trillion. Public debt stands at approximately Sh13.1 trillion.")


def test_trillion_is_a_scale_word():
    norm = verify.normalise(DEBT)
    assert verify.figure_present("Sh13.1 trillion", norm)
    assert not verify.figure_present("Sh13.1 billion", norm)      # a billion is not a trillion
    assert not verify.figure_present("Sh19.6 billion", norm)


def test_bare_number_does_not_pass_for_a_scaled_amount():
    # The AI must write "Ksh6.4 billion", as the document does. A bare "6.4"
    # stays flagged so "480" can never pass for "480 million".
    assert not verify.figure_present("6.4", verify.normalise(DEBT))
    assert verify.figure_present("Ksh6.4 billion", verify.normalise(DEBT))
