# Lead Desk

![Checks](https://github.com/Hotsecretz/lead-desk/actions/workflows/checks.yml/badge.svg)

AI powered tool for the newsroom (formerly DatabAIz).

**Try Lead Desk:** https://hotsecretz.github.io/lead-desk/?demo=1 (invented example leads; every button works and nothing is saved).

DatabAIz v1 is a locally-hosted, multi-source monitoring and lead-generation dashboard for small investigative and OSINT newsrooms.
Editors and reporters at small, resource-constrained investigative and OSINT newsrooms want to continuously monitor public data sources so that they receive timely, structured story leads. They are scored for urgency, novelty, and accountability. DatabAIz surfaces these leads as a news alert and a pitch sheet on a local dashboard, enabling editorial teams to plan investigative, long-form, and OSINT content ahead of the news cycle.

*(Description above: Grace Kerongo's own words from the original README. The dashboard is now served by GitHub Pages and the data lives in Supabase; see below.)*

## How it works

Every morning a pipeline reads public sources (Parliament Hansard and the Statement Tracker, ODPP statements, and more once permitted), asks an AI model to draft a lead from each new document, **checks the AI's quote and figures against the document itself**, and stores everything in a private database. Editors sign in to the dashboard, work each lead up a five-level fact-check ladder, and only then can they assign it. Every decision is recorded with the editor's name and the time.

- **Set it up:** [docs/STEP_BY_STEP.md](docs/STEP_BY_STEP.md)
- **Add or switch off a source:** [pipeline/config/sources.yaml](pipeline/config/sources.yaml)
- **Choose or switch the AI, set up email, phone alerts and testers:** the dashboard's Settings page (admins). The services Lead Desk can use are listed in [pipeline/databaiz/providers.py](pipeline/databaiz/providers.py): Google Gemini (free tier, the default), Anthropic Claude (Haiku 5.5, the paid back-up), OpenAI, OpenRouter, Groq, or any OpenAI-compatible service.
- **Change the editorial rules:** [pipeline/config/house_rules.md](pipeline/config/house_rules.md) and [severity_rubric.md](pipeline/config/severity_rubric.md)

## Principles

- **The AI proposes, a human promotes.** Assign stays locked until all five ladder levels are clear.
- **Respect publishers.** The pipeline obeys each site's robots.txt and AI content signals, identifies itself, and waits between requests.
- **Provenance from day one.** Each document is stored with its address, time and a sha256 fingerprint.
- **Editorial policy is configuration, not code.**

All lead content shown in demo mode (`demo-data.json`) is invented for demonstration.
