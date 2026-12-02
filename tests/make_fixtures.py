"""Builds the saved web pages the tests use instead of the internet.

The page STRUCTURE copies what each platform really serves:
  - Kenya Law runs Laws.Africa "peachjam"; the listing rows, content
    container, data-pdf attribute and robots.txt below follow its templates
    (github.com/laws-africa/peachjam: _document_table_row.html,
    _document_content.html, robots.txt + views/robots.py).
  - ODPP is WordPress: /wp-json/wp/v2/posts returns this JSON shape.
  - Parliament is Drupal: lists sit in a ".view-content" block with PDF
    links under /sites/default/files/YYYY-MM/.
The CONTENT (names, cases, figures) is invented for testing.
Run:  python tests/make_fixtures.py
"""
from pathlib import Path
import json

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

F = Path(__file__).parent / "fixtures"
F.mkdir(exist_ok=True)


def pdf(path: Path, pages: list[list[str]]):
    c = canvas.Canvas(str(path), pagesize=A4)
    for lines in pages:
        y = 800
        for line in lines:
            c.drawString(50, y, line)
            y -= 16
        c.showPage()
    c.save()


# ---------------- Kenya Law (peachjam) -------------------------------
(F / "kenyalaw_robots.txt").write_text("""# This content is made available subject to our Terms of Use at /terms-of-use/
User-agent: *
Content-Signal: ai-train=no, search=yes, ai-input=no
Allow: /
Disallow: /api/
Disallow: /accounts/
Disallow: /my/
Disallow: /user/
Disallow: /purchase/
Disallow: /judgments/
Disallow: /gazettes/
Crawl-delay: 5
Sitemap: https://new.kenyalaw.org/sitemap.xml
Disallow: /search/
Disallow: /akn/*/provision/*
Disallow: /akn/ke/judgment/
Disallow: /akn/ke/officialGazette/

User-agent: ClaudeBot
Disallow: /
""")

rows = []
for i, (court, n, date, title) in enumerate([
    ("kehc", 9001, "2026-11-18", "Republic v Public Procurement Administrative Review Board; Ex parte Mwangaza Supplies Ltd (Judicial Review Application E201 of 2026) [2026] KEHC 9001 (KLR)"),
    ("keca", 812, "2026-11-17", "County Government of Nakuru v Odhiambo (Civil Appeal E44 of 2025) [2026] KECA 812 (KLR)"),
    ("kehc", 8990, "2026-11-14", "Kamau v Kenya Revenue Authority (Petition E12 of 2026) [2026] KEHC 8990 (KLR)"),
]):
    rows.append(f'''<tr class="document-row" data-document-id="{1000+i}">
    <td class="cell-title"><div class="d-flex">
      <a href="/akn/ke/judgment/{court}/2026/{n}/eng@{date}" data-key-link="document">{title}</a>
      <span class="saved-document-star--{1000+i}"></span></div></td>
    <td class="cell-date text-nowrap">{date}</td></tr>''')
(F / "kenyalaw_judgments_listing.html").write_text(f"""<!doctype html><html><body>
<header><a href="/judgments/">Case Law</a><a href="/akn/ke/act/2010/constitution/eng@2010-09-03">Constitution</a></header>
<section class="table-responsive" id="doc-table" data-component="DocumentTable">
<table class="doc-table doc-table--date"><tbody>
<tr><td class="cell-group">November 2026</td></tr>
{''.join(rows)}
</tbody></table></section></body></html>""")

(F / "kenyalaw_judgment_9001.html").write_text("""<!doctype html><html><body>
<nav>Home Judgments</nav>
<div class="document-content" data-component="DocumentContent" data-display-type="akn">
<div id="document-content" class="content-and-enrichments"><div class="content-and-enrichments__inner">
<la-akoma-ntoso class="flash-target content content__akn">
<p>JUDGMENT</p>
<p>1. The ex parte applicant challenges the decision of the Public Procurement Administrative Review Board to uphold the award of tender No. NCG/T/14/2026 for the supply of medical equipment worth KES 312,450,000 to a firm registered three weeks before the tender closed.</p>
<p>2. The applicant states that the county government did not publish the evaluation report as required by section 87 of the Public Procurement and Asset Disposal Act.</p>
<p>3. The court finds that the Board failed to consider the evidence on the bidder's eligibility and quashes the decision.</p>
</la-akoma-ntoso></div></div></div></body></html>""")

(F / "kenyalaw_gazette_listing_2026.html").write_text("""<!doctype html><html><body>
<table class="doc-table"><tbody>
<tr class="document-row"><td class="cell-title"><a href="/akn/ke/officialGazette/2026-11-13/221/eng@2026-11-13">Kenya Gazette Vol. CXXVIII-No. 221</a></td><td class="cell-date">13 November 2026</td></tr>
<tr class="document-row"><td class="cell-title"><a href="/akn/ke/officialGazette/2026-11-06/215/eng@2026-11-06">Kenya Gazette Vol. CXXVIII-No. 215</a></td><td class="cell-date">6 November 2026</td></tr>
</tbody></table></body></html>""")

(F / "kenyalaw_gazette_221.html").write_text("""<!doctype html><html><body>
<div class="document-content" data-component="DocumentContent" data-display-type="pdf"
     data-pdf="/akn/ke/officialGazette/2026-11-13/221/eng@2026-11-13/source.pdf" data-pdf-size="4000"></div>
</body></html>""")

pdf(F / "gazette_221.pdf", [
    ["THE KENYA GAZETTE", "Published by Authority of the Republic of Kenya",
     "GAZETTE NOTICE NO. 15001", "THE CO-OPERATIVE SOCIETIES ACT",
     "The annual general meeting of Umoja Sacco will be held on 2nd December, 2026."],
    ["GAZETTE NOTICE NO. 15002", "THE LAND ACT", "INTENTION TO ACQUIRE LAND",
     "In pursuance of section 107 of the Land Act, the National Land Commission",
     "on behalf of the Kenya National Highways Authority gives notice that the",
     "Government intends to acquire 214 parcels of land for the construction of",
     "the Nakuru Eastern Bypass. Claims must be lodged within 30 days."],
])

# ---------------- ODPP (WordPress API) -------------------------------
(F / "odpp_robots.txt").write_text("User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\nSitemap: https://odpp.go.ke/wp-sitemap.xml\n")
(F / "odpp_posts.json").write_text(json.dumps([
    {"date": "2026-11-12T10:15:00", "link": "https://odpp.go.ke/dpp-approves-charges-county-officials/",
     "title": {"rendered": "DPP approves charges against three county officials over KES 480 million tender"},
     "content": {"rendered": "<p>The Director of Public Prosecutions has approved charges against three officials of the County Government of Example over the irregular award of a tender worth KES 480,000,000.</p><p>The suspects will be arraigned at the Milimani Anti-Corruption Court on 20th November, 2026.</p>"}},
    {"date": "2026-11-10T08:00:00", "link": "https://odpp.go.ke/odpp-staff-training/",
     "title": {"rendered": "ODPP hosts staff training on plea bargaining"},
     "content": {"rendered": "<p>The Office of the Director of Public Prosecutions held a training session for prosecutors on plea bargaining in Naivasha this week.</p>"}},
]))

# ---------------- Parliament (Drupal) ---------------------------------
(F / "parliament_robots.txt").write_text("""User-agent: *
Disallow: /core/
Disallow: /profiles/
Disallow: /admin/
Disallow: /search/
Disallow: /user/register/
Disallow: /user/login/
""")
(F / "parliament_hansard_na.html").write_text("""<!doctype html><html><body>
<!-- Mirrors the real parliament.go.ke layout (checked 19 Nov 2026): a site-wide
     "latest documents" box sits OUTSIDE the main content block. -->
<div class="posts-grid v2"><table class="cols-0"><tr><td class="views-field-field-pdf"><a href="/sites/default/files/2026-10/Order_Paper_Sidebar.pdf">Order Paper (sidebar)</a></td></tr></table></div>
<div id="page-main-content"><div id="block-gavias-vinor-content"><table class="cols-2"><tbody>
<tr><td><a href="/sites/default/files/2026-11/Hansard%20Report%20-%20Thursday%2C%2012th%20November%202026%20%28P%29.pdf">The Hansard - Thursday, 12 November 2026</a></td></tr>
<tr><td><a href="/sites/default/files/2026-11/Hansard%20Report%20-%20Wednesday%2C%2011th%20November%202026%20%28A%29.pdf">The Hansard - Wednesday, 11 November 2026</a></td></tr>
</tbody></table></div></div></body></html>""")

pdf(F / "hansard_12nov.pdf", [
    ["NATIONAL ASSEMBLY", "OFFICIAL REPORT", "Thursday, 12th November 2026",
     "The House met at 2.30 p.m.", "PRAYERS", "QUORUM"],
    ["STATEMENTS", "Hon. Member: Hon. Speaker, I rise to seek a statement from the Cabinet",
     "Secretary for Roads on compensation for 214 families displaced by the bypass.",
     "The families have waited eighteen months and no valuation has been done.",
     "Hon. Speaker: The Cabinet Secretary will respond within 14 days."],
])
pdf(F / "hansard_11nov.pdf", [
    ["NATIONAL ASSEMBLY", "OFFICIAL REPORT", "Wednesday, 11th November 2026",
     "The House adjourned at 6.30 p.m. after a procedural sitting."],
])
pdf(F / "scanned.pdf", [[]])     # a page with no text layer
print("fixtures written to", F)
