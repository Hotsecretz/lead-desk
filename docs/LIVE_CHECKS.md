# Live checks: what has been proved on real services, and what has not

Updated 2 December 2026, on Dickson's Mac with a normal internet connection. 600 automatic tests pass (units, PostgreSQL with Supabase's access rules, and the dashboard in a real browser).

## Proved on 2 December 2026 with real services

| What | How | Result |
|---|---|---|
| Every switched-on source can be reached and read | `python -m databaiz.run --live-check` against the real websites | ODPP 15 items, Hansard National Assembly 6, Hansard Senate 6, Statement Tracker 3. Kenya Law correctly not fetched (its robots.txt) |
| The whole morning run, end to end | the real pipeline code, real websites, the real **free Gemini** AI, and a fresh database built from `supabase/schema.sql` plus the guide's Step 7 SQL as printed | 8 documents, 16 leads, status ok. All figures in all 16 leads confirmed in the documents. 14 of 16 quotes confirmed word for word. The 2 others were checked by hand: the AI had changed the wording ("That economic zone" became "It"; "by users" dropped), and level 2 correctly blocked them |
| Level 2 on real Parliament PDFs | the same run | Found and fixed: Parliament's PDF text breaks words ("pension c ontributions"). The checker now compares with spaces ignored, still letter for letter. Also fixed: "No.228(4)" numbers and "trillion" amounts. Tests use the real text |
| Gemini free tier, from Kenya | a new Google account and project, no billing | Works. `gemini-3.5-flash-lite` answers in 1 to 5 seconds. Larger free models are often "high demand" (503); the 2.5 models are closed to new users (404). Lead Desk retries, then falls through models, then providers |
| Gemini key mistakes | real keys | A key pasted twice gives 401; a Google project on prepaid billing with no credit gives 402 even for free models. Both are now explained in plain words by Settings and the Setup check |
| Schema upgrade | `schema.sql` run twice, and on top of the 19 Nov and 3 Dec versions | Clean, data kept |

## Not yet proved on a real service (tested against faithful stand-ins only)

Each of these is checked automatically by Grace's first **Setup check** or first real run, which says plainly if anything is wrong.

| What | Why not yet | Proved when |
|---|---|---|
| GitHub's computers reaching Parliament | Parliament is behind Cloudflare, which may turn away data-centre traffic | Step 4 of the guide (dry run on GitHub) |
| Supabase's real service (sign-in, access rules, admin functions) | needs Grace's project. The same rules run in the tests on PostgreSQL with Supabase's helper functions copied in | Steps 8 to 13 |
| Supabase Admin API with a secret key (tester logins) | needs a real project; the request shape comes from Supabase's own source code (medium confidence that the secret key alone is accepted) | Setup check line "Supabase secret key", then the first invite |
| Gmail sending, real push to phones (Google, Apple, Microsoft, Mozilla), Telegram | needs real accounts and devices | Step 18 (Setup check with the test option ticked) |
| Claude, OpenAI, OpenRouter, Groq | no keys here; request shapes follow each provider's documentation and are tested against stand-in servers | the Setup check makes one tiny real call to every AI that has a key |
| The `Checks` workflow on GitHub | runs only on GitHub | the first upload (Step 4) |

## Known uncertainties

- Menu names on Supabase, GitHub and Google AI Studio move from time to time. The guide uses the names confirmed on 2 December 2026 and tells Grace to look for the same words nearby.
- Free AI allowances change without notice. Lead Desk falls through to the next model or AI and keeps documents for the next morning; Settings shows each AI's status after every run.
- The pipeline still connects with the database owner's password. A separate, limited database login for the pipeline is a possible future hardening.
