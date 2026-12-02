# Lead Desk: the complete guide

**From the first click to everyday use · December 2026**

## Start here

Grace, Lead Desk is finished. Your design is all in it: the morning digest, the source panel, the Docket, and above all the five-level ladder with the locked Assign button. It has been tested with more than 600 automatic checks, against the real Parliament and ODPP websites, and with a real AI writing real leads from real documents.

What is left is the part only you can do: create the accounts, paste in the keys, and press a few buttons. This one guide takes you from the very first click to using Lead Desk every day. You do not need any technical knowledge. Each step tells you **why** you are doing it, **exactly what to click**, **what you should see**, and **what to do if it looks different**.

I am Dickson, your mentor, and I wrote this guide. When it says "send me a screenshot", it means me, Dickson, on WhatsApp.

**What came with this guide.** One other file: `2_Upload-this-to-GitHub.zip`. That is the tool itself. Do not change any file inside it. You will look inside it in Step 2 and Step 6, and that is fine. The demo plan and the draft letter to Kenya Law are at the end of this guide. After set-up, the section "Adding or switching on a source" shows you how to add new sources over time.

**Before Step 1.** Read "Before you start" just below. Then print the section "Your keys checklist" (it comes straight after "Words you will meet"). Tick each box as you go.

**The three rules.**

- **Keys go only in two places:** GitHub's **Secrets and variables** page (Step 9), or the **Administration** part of Lead Desk's **Settings** page (Steps 10 to 17). Never in `config.js` or any other file: your repository is public.
- **The ladder is the point.** Assign stays locked until all five levels are clear, and the database itself refuses it otherwise.
- **Kenya Law stays off** until NMG has written permission. The tool respects the website's request. A draft letter is at the end of this guide.

<div class="box blue"><span class="lbl">How this guide works</span>

- Each step ends with a **Checkpoint**: something you can see with your own eyes that proves the step worked. Do not move on until the checkpoint matches.
- Button and menu names are in **bold**, exactly as they appear on screen. Things you type or paste look like `this`.
- Websites change their menus from time to time. If a button has moved, look for the same words nearby, or use the website's search box. The names in this guide were checked against each service's own help pages on 2 December 2026.
- If a checkpoint fails and the "If it looks different" note does not help, stop. Take a screenshot: press **Windows key + Shift + S**, then drag over the screen. Open WhatsApp, open our chat, press **Ctrl + V** and send it to me (Dickson).
- Never send a screenshot of a page where a key or password is visible. The Setup check page is safe. Supabase's **API Keys** page is not.

</div>

<div class="box green"><span class="lbl">How long it takes</span>

**Part A** (put the tool online): about 40 minutes. **Part B** (the database): about 45 minutes. **Part C** (inside Lead Desk: AI, checks, first run): about 45 minutes, including up to 20 minutes of waiting. **Part D** (notifications, Telegram and testers): about 45 minutes.

Plan two sittings: Parts A and B on one day, Parts C and D on another. You can stop after any checkpoint and continue another day. Nothing breaks if you pause.

</div>

<div class="box blue"><span class="lbl">The three new passwords you will make</span>

- **The Supabase database password** (Step 5). Keep it. You need it in Step 9.
- **Your Lead Desk password** (Step 7). Keep it. You sign in to Lead Desk with it every day.
- **The Gmail app password** (Step 14). Do not keep it. It goes straight into Lead Desk and you never need it again.

Keep the first two in Chrome's password manager, or written in a notebook kept at home. Never write them on the printed checklist. If this laptop is shared with others, do not let Chrome save them, and click **Sign out** (top right of Lead Desk) when you finish.

</div>

<div class="box blue"><span class="lbl">Which email goes where</span>

- `CONTACT_EMAIL` (Step 4) and **Contact address** (Step 15) are the same setting. Use the same address in both.
- The login you create in Supabase (Step 7) and the email in the Step 7 SQL must be exactly the same address, in small letters. It is the one you sign in to Lead Desk with (Step 8).
- **Sign-in name** and **Send from** (Step 14) are the Gmail account that sends the emails.
- **Who gets the alerts** (Step 14) is your own email.

</div>

<div class="box amber"><span class="lbl">If you close a page halfway</span>

- **GitHub upload not yet committed:** the files are lost. Start Step 2 again.
- **Supabase project being made:** it carries on. Sign in again at https://supabase.com/dashboard and click `lead-desk-live`.
- **SQL Editor before you clicked Run:** paste the text again.
- **Gmail app password closed before you copied it:** it cannot be shown again. Delete it on the same page and make a new one.
- **Gemini key:** AI Studio lists your keys. You can copy it again from there.
- **Supabase secret key:** you can show it again on the **API Keys** page.
- **GitHub secret or variable:** add it again with the same name.
- **Lead Desk Settings:** a key or setting counts only after you click its **Save** button and see **Saved · ends in …** or a green line. If you closed the page before that, paste it again.

**Coming back another day.** Open Chrome on your laptop. Use the bookmarks from "Your addresses" to open GitHub and Supabase (you may need to sign in again). Look at your printed keys checklist: the last ticked box tells you which step you finished. Before you carry on, check that step's **Checkpoint** still matches, then start the next step.

</div>

## Before you start

**Use your laptop and Chrome for the whole set-up.** Steps 1 to 18 are on your Windows laptop, in the Chrome browser, unless a step says "on your phone". A phone screen is too small for GitHub and Supabase, and you will need File Explorer and Notepad, which are on the laptop. Use Chrome, not Edge: this guide's pictures and words are for Chrome.

**Have these ready:**

- **Your personal GitHub account, `Hotsecretz`,** and its password. Not an NMG work account. If you have more than one GitHub account, sign out of the others first: on https://github.com click your round picture at the top right. The menu shows the name you are signed in as. If it is not `Hotsecretz`, click **Sign out**, then sign in as `Hotsecretz`.
- **A Google account** (a Gmail address) for the free AI key (Step 10). A personal one is fine.
- **A Gmail account with 2-Step Verification switched on** for the morning email (Step 14). It can be the same Google account. 2-Step Verification means Google asks for a code from your phone when you sign in somewhere new. Step 14 shows how to check it.
- **Your phone nearby.** GitHub, Google and Supabase may send a code to it.

**Get Dickson's file onto your laptop.** I send you one file, `Lead-Desk_for-Grace_December-2026.zip`, by email (or on WhatsApp as a document).

- **If it came by email:** open the email on your laptop in Chrome, and click the file to download it.
- **If it came on WhatsApp on your phone:** open WhatsApp on the laptop instead. Either open the WhatsApp Desktop app, or go to https://web.whatsapp.com in Chrome and scan the square code with your phone (WhatsApp on the phone → **Settings** or the three dots → **Linked devices** → **Link a device**). Open our chat and click the file to download it. If that fails, forward the file from your phone to your own email, then open that email on the laptop.
- Chrome puts downloads in your **Downloads** folder. To open it: click the yellow folder icon in the taskbar at the bottom of the screen (this is **File Explorer**), then click **Downloads** on the left.

**Unpack it.** A zip file is a packed bundle of files. Windows can unpack it for you.

1. In **Downloads**, right-click `Lead-Desk_for-Grace_December-2026.zip` (it may show without `.zip`, with a zipper on its icon). Choose **Extract All**, then click **Extract**.
2. A new window opens, showing a folder called `Lead-Desk_for-Grace_December-2026` with one folder inside it, `For-Grace_Lead-Desk_December-2026`. Double-click that inner folder.
3. You now see two files: this guide (`1_START-HERE_Lead-Desk-Guide.pdf`) and `2_Upload-this-to-GitHub.zip`. This is the folder Step 2 means by "the folder from Dickson". It lives in **Downloads** → `Lead-Desk_for-Grace_December-2026` → `For-Grace_Lead-Desk_December-2026`.

**Allow two sittings** of about one and a half hours each (see "How long it takes" above). You can stop after any checkpoint.

## Your addresses

These addresses never change. Open each one in Chrome on your laptop and press **Ctrl + D** to bookmark it, then click **Done**. Next time, find them on the bookmarks bar just under the address bar (press **Ctrl + Shift + B** if you cannot see it), or in Chrome's menu (the three dots at the top right) → **Bookmarks**. The repository and Supabase links work once you have done Steps 1 and 5.

| What | Address | What it is for |
|---|---|---|
| Your Lead Desk dashboard | https://hotsecretz.github.io/lead-desk/ | Where you and your editors read and decide on leads, and where you change settings |
| Your repository on GitHub | https://github.com/Hotsecretz/lead-desk | The tool's files, **Settings** and secrets |
| Its **Actions** tab | https://github.com/Hotsecretz/lead-desk/actions | **Daily pipeline**, **Setup check**, **Send tester invites** and **Checks** |
| Supabase | https://supabase.com/dashboard | Your database. Click the project `lead-desk-live` |
| Google AI Studio | https://aistudio.google.com | Your free Gemini AI key |
| The public demo | https://hotsecretz.github.io/lead-desk/?demo=1 | Invented leads to show anyone. Nothing is saved |

## Words you will meet

You do not need to remember these. Come back here whenever a word is unclear.

| Word | What it means here |
|---|---|
| **GitHub** | A website that stores the tool's files and runs it for free. You already have an account (`Hotsecretz`). |
| **Repository** (or "repo") | A folder on GitHub that holds one project. Lead Desk gets a new one called `lead-desk`. Your old `databaiz` repository is not touched. |
| **Commit** | Saving a change on GitHub. Every time you upload or edit a file, GitHub asks you to "commit" it. GitHub keeps every earlier version, so a mistake can always be undone. |
| **Branch**, `main` | A branch is one copy of your files. Yours has only one, called `main`. |
| **Root**, `/ (root)` | The top of your repository, not inside any folder. |
| **GitHub Pages** | A free GitHub service that turns a repository into a website. Your dashboard will live at `https://hotsecretz.github.io/lead-desk/`. |
| **Actions** and **workflow** | GitHub can run small programs for you on its own computers. Each program is a "workflow". Lead Desk has four: **Daily pipeline** (every morning at about 06:17, and once a month a tiny keep-alive save so GitHub does not switch it off), **Setup check**, **Send tester invites** and **Checks** (it tests itself after every change). You see them on the **Actions** tab. |
| **`.yml` file** | The kind of file that tells GitHub what a workflow does. |
| **Keep-alive** | A tiny automatic save each month, so GitHub does not switch off the daily run. |
| **Run**, and its colours | Each time a workflow works, GitHub lists a "run". A yellow circle means it is still running. A green tick means it finished well. A red cross means it failed. Grey means it was cancelled or skipped. Press **F5** to refresh the page. |
| **Log** | The list of lines a workflow writes as it works. Click a step in a run to open it. Anyone signed in to GitHub can read your logs, so never paste a key into a workflow box. |
| **Dry run** | A practice run: it does everything except save, and uses a pretend AI. |
| **Secret** | A password-like value you give GitHub, such as the database address. GitHub hides it for ever once saved: even you cannot read it again, only replace it. Lead Desk needs just one. |
| **Variable** | Like a secret, but not hidden. Used for harmless settings such as a contact email. |
| **Notepad** | Windows' simple text program. Search for it in the Start menu. |
| **File Explorer** | Windows' program for folders and files: the yellow folder icon in the taskbar at the bottom of the screen. |
| **Zip file**, **Extract All** | A zip file is many files packed into one. **Extract All** (right-click the zip) unpacks it into a normal folder. GitHub cannot unpack zips, so you always unpack on the laptop first. |
| **The unpacked tool folder** | The folder `2_Upload-this-to-GitHub` that you unpack in Step 2, inside **Downloads** → `Lead-Desk_for-Grace_December-2026` → `For-Grace_Lead-Desk_December-2026`. |
| **Tab** (in Chrome) | Each open web page in Chrome has a tab along the top. **Ctrl + T** opens a new one. Click a tab to go back to that page. |
| **Bookmark** | A saved web address in Chrome. **Ctrl + D** saves the page you are on. |
| **Password manager** | A safe place for passwords, such as Chrome's own (Chrome menu → **Settings** → **Passwords**). |
| **Supabase** | A free website that gives Lead Desk its **database**: the place every document, lead and editor decision is stored. |
| **Organisation** (in Supabase) | Supabase's folder for your projects. You make one, once. |
| **Region** | Where Supabase's computer sits. |
| **Database** and **table** | A database is a set of tables, like spreadsheets. `leads` holds the leads; `decisions` records every Docket, Hold, Dismiss and Assign with who and when. |
| **SQL Editor** | A box in Supabase where you paste database instructions and press **Run**. You use it in Steps 6, 7 and 13, and later for the queries in "Measuring your success". Every time, you paste text from this guide. |
| **Data API** | The door the dashboard uses to reach the database. Leave it on. |
| **Publishable key** | A public Supabase key that only lets people ask to sign in. It is safe in `config.js`. It starts with `sb_publishable_`. |
| **Secret key** (Supabase's) | A powerful Supabase key that can create logins. Never in `config.js`. It starts with `sb_secret_`. |
| **URI** or **connection string** | The database's full address, with the password inside it. |
| **Session pooler** | A way in to the database that GitHub's computers can reach. |
| **API key** | A long password that lets one program use another service, for example Lead Desk using Google's AI. Treat every key like a bank PIN. |
| **AI provider** | The company whose AI writes the draft leads: Google (Gemini), Anthropic (Claude), OpenAI and others. Lead Desk can use any of them and switch between them. |
| **Model** | The particular version of an AI, for example Claude Haiku or Claude Sonnet. |
| **Billing** | A bank card attached to a Google project for paid use. Your Gemini key's project should have none. |
| **Allowance** | The free amount of AI use per day. |
| **Admin** | An editor who may change settings, keys and testers. You are the first admin. Other editors only work with leads. |
| **Pipeline** | The morning program: it reads the sources, asks the AI to draft leads, checks the AI's quote and figures, saves everything and sends notifications. |
| **Fingerprinted** | A unique code is stored for each document, to prove later that it has not changed. |
| **Mail server**, **port**, **SMTP** | Gmail's sending service (SMTP is its technical name) and its door number. The **Use Gmail** button fills them in. |
| **Push notification** | An alert that pops up on a phone or laptop, like a WhatsApp message, even when Lead Desk is closed. |
| **Token** | A Telegram bot's password. Treat it like a key. |
| **Chat id** | The number Telegram uses for your group. |
| **`getUpdates`** | A Telegram page that shows recent messages sent to your bot. |
| **UTC** | World standard time. It is three hours behind Nairobi. |
| **CSV** | A spreadsheet file that Excel opens. |
| **`.yaml` and `.md` files** | Plain text files that hold Lead Desk's settings and rules. Keep the layout as it is when you edit them. |
| **robots.txt** | A file in which a website says what automatic tools may read. Lead Desk obeys it. |

## Your keys checklist

Print this section before Step 1, and tick each box as you go. Never write a key or password on it.

A **key** is a long password that lets one program use another service. Lead Desk needs very few. There are only three places they go:

- **GitHub**: your `lead-desk` repository → **Settings** → **Secrets and variables** → **Actions**. Only two things go here: one setting (a variable) and one secret.
- **config.js**: one file in your repository, edited with the pencil icon. Only two public values go here.
- **Lead Desk Settings**: your dashboard → **Settings** → **Administration**. Everything else goes here. Keys pasted here can be written but never read back by anyone.

### Needed to go live

| ✓ | What | Where it goes | Where you get it | Step |
|---|---|---|---|---|
| ☐ | `CONTACT_EMAIL` (a **variable**) | GitHub → Variables tab | An email address websites can write to about your tool | 4 |
| ☐ | Database password | Your password manager or home notebook only | You make it in Supabase (letters and numbers only) | 5 |
| ☐ | Sign-ups switched **off** | Supabase → Authentication → Sign In / Providers | A switch, not a key | 7 |
| ☐ | Your own login + admin row | Supabase → Authentication → Users, and the SQL in Step 7 | You | 7 |
| ☐ | `supabaseUrl` | config.js | Supabase → Project Settings → Data API → Project URL | 8 |
| ☐ | `supabasePublishableKey` | config.js | Supabase → Project Settings → API Keys → Publishable key (`sb_publishable_…`) | 8 |
| ☐ | `DATABASE_URL` (a **secret**) | GitHub → Secrets tab | Supabase → Connect → Direct → Session pooler → URI, with your password in place of `[YOUR-DATABASE-PASSWORD]` | 9 |
| ☐ | Google Gemini key | Lead Desk → Settings → Administration → AI → **Google Gemini** row | https://aistudio.google.com → Get API key (new project) | 10 |

**Check:** GitHub → Actions → **Setup check** → Run workflow. Every line above says OK.

### Notifications and testers (optional, recommended)

| ✓ | What | Where it goes | Where you get it | Step |
|---|---|---|---|---|
| ☐ | Gmail app password | Lead Desk → Settings → Administration → Email (press **Use Gmail** first) | https://myaccount.google.com/apppasswords (needs 2-Step Verification) | 14 |
| ☐ | Alert email | Lead Desk → Settings → Administration → Email → **Who gets the alerts** | Your own email | 14 |
| ☐ | Phone alert keys | Lead Desk → Settings → Administration → Phone and browser alerts → **Set up phone alerts** | Made by Lead Desk itself. Nothing to copy | 15 |
| ☐ | Supabase secret key (`sb_secret_…`) | Lead Desk → Settings → Administration → Testers and editors | Supabase → Project Settings → API Keys → Secret keys | 16 |
| ☐ | Telegram bot token | Lead Desk → Settings → Administration → Telegram → **Bot token** | @BotFather in Telegram, `/newbot` | 17 |
| ☐ | Telegram chat id | Lead Desk → Settings → Administration → Telegram → **Chat id** | The `getUpdates` page (Step 17) | 17 |
| ☐ | Back-up AI key (for example Anthropic Claude) | Lead Desk → Settings → Administration → AI → that AI's row | https://platform.claude.com/settings/keys | Choosing your AI |

**Check (Step 18):** GitHub → Actions → **Setup check** → tick **Also send a test email, Telegram message and push to every subscribed device** → Run workflow. A test email, a phone alert and a Telegram message arrive.

### Never

- Never put a **secret** (database address or password, an AI key, the Gmail app password, the Supabase secret key, the Telegram token) in `config.js` or in any file in your repository. Your repository is public.
- Never paste a key into a chat, an email, a workflow box, or a screenshot you send. If one leaks: make a new key where you got it, paste the new one in Lead Desk, and delete the old one at the provider.
- Paste each key **once**. A key pasted twice does not work. Lead Desk will tell you if that happens.
- The Setup check never shows your keys. Its page is safe to screenshot and send to me.

## Part A · Put the tool online

### Step 1 · Create the new repository

**Why:** Lead Desk gets its own home on GitHub, so nothing you built before is touched.

You are on your laptop, in Chrome.

1. Go to https://github.com and sign in as `Hotsecretz`, your personal account. GitHub may send a code to your phone or email: type it in. If you have forgotten your password, click **Forgot password?**
2. Check who you are signed in as: click your round picture at the top right. The menu shows `Hotsecretz`. If it shows another name (for example an NMG account), click **Sign out** and sign in again as `Hotsecretz`. Press **Esc** to close the menu.
3. Click the **+** at the top right of the page, then **New repository**.
4. In **Repository name**, type `lead-desk`. Check that **Owner** next to it says `Hotsecretz`.
5. Under **Choose visibility**, make sure it says **Public** (it usually does already). GitHub Pages is free only for public repositories. This is safe: no secret is ever stored in the files.
6. Leave every other option as it is. Click **Create repository**.

**Checkpoint:** a page headed `Hotsecretz/lead-desk` with a "Quick setup" box. Its address is https://github.com/Hotsecretz/lead-desk . Bookmark it now (**Ctrl + D**). Keep this Chrome tab open for Step 2.

If you stop here and come back another day, the empty repository is saved. Open https://github.com/Hotsecretz/lead-desk : you see the same "Quick setup" page.

### Step 2 · Upload the files

**Why:** this copies the tool from your laptop into your new repository on GitHub. GitHub cannot open a zip file, so you unpack it on your laptop first, then drag the unpacked files onto GitHub.

**Part 1, on your laptop: unpack the tool**

1. Open **File Explorer** (the yellow folder icon in the taskbar), click **Downloads**, double-click the folder `Lead-Desk_for-Grace_December-2026` (the plain yellow folder, not the zip with a zipper on its icon), then open the folder **For-Grace_Lead-Desk_December-2026** that you unpacked from Dickson's file in "Before you start". (If you have not unpacked Dickson's file yet: find `Lead-Desk_for-Grace_December-2026.zip` in **Downloads**, right-click it, choose **Extract All**, then **Extract**.)
2. Inside it you see this guide and a file called `2_Upload-this-to-GitHub.zip`. It may show without `.zip` at the end, with a zipper on its icon.
3. Right-click `2_Upload-this-to-GitHub.zip`, choose **Extract All**, then click **Extract**.
4. A new window opens showing the unpacked tool, in a folder called `2_Upload-this-to-GitHub`. Check that you can see files called `index.html`, `app.js` and `config.js`, and folders called `.github`, `pipeline`, `supabase`, `icons` and `docs`. This window is what you will drag from. Keep it open.

If that window shows only one folder and nothing else, double-click that folder: the files are inside it.

**Remember this folder.** This guide calls it **the unpacked tool folder**. You open files from it again in Step 6. To find it later: File Explorer → **Downloads** → `Lead-Desk_for-Grace_December-2026` → `For-Grace_Lead-Desk_December-2026` → `2_Upload-this-to-GitHub`. (If you unpacked to another place, the last two folder names are the same.)

**Part 2, on GitHub: put the files in your repository**

1. In Chrome, go back to your repository page from Step 1, https://github.com/Hotsecretz/lead-desk (the "Quick setup" page). Click the link **uploading an existing file** (in the sentence "Get started by creating a new file or uploading an existing file", or similar words). A page with a big box saying **Drag files here** opens.
2. Place the File Explorer window from Part 1 and Chrome side by side, so you can see both.
3. Click once on an empty white area of the File Explorer window. Press **Ctrl + A**: every file and folder turns blue.
4. Press and hold the left mouse button on any blue item, move the mouse onto the **Drag files here** box in Chrome, and let go.
5. Wait. A list of file names grows on the GitHub page. It can take a minute. It is finished when the list stops growing.
6. Scroll to the bottom of the GitHub page and click the green **Commit changes** button.

**Checkpoint:** your repository page lists the files and folders, including `.github`. Click `.github`, then `workflows`: you see four files, `checks.yml`, `daily-pipeline.yml`, `send-invites.yml` and `setup-check.yml`. Click `lead-desk` at the top of the page to go back to the main repository page.

Until you click **Commit changes**, nothing is saved: if you close the page earlier, start Part 2 again. After the commit, the files stay on GitHub for good.

<div class="box amber"><span class="lbl">If it looks different</span>

- **No `.github` folder:** Windows sometimes leaves out folders whose names start with a dot when dragging. If, after committing, you cannot see a `.github` folder, use the "one file at a time" method below for each of the four `.yml` files.
- **One file at a time:** on GitHub click **Add file** → **Create new file**. Type `.github/workflows/daily-pipeline.yml` as the name (the slashes make the folders). On your laptop, in File Explorer, in the unpacked tool folder (Part 1), open `.github`, then `workflows`. Right-click `daily-pipeline.yml`, choose **Open with**, then **Notepad** (on Windows 11 you may first need **Choose another app**). Press **Ctrl + A**, then **Ctrl + C**. Paste it into GitHub's big box with **Ctrl + V** and click **Commit changes**. Repeat for the other three `.yml` files.
- **"Too many files":** GitHub takes up to 100 at a time. Lead Desk has fewer than 100, but if this appears, upload the folders `pipeline` and `tests` first, then the rest.
- **GitHub warns that a file contains a secret:** this can only be a file in the `tests` folder. Those files hold made-up practice keys (for example `sk-ant-api03-FAKEKEY…`) that let Lead Desk test itself. They are not real and unlock nothing. If GitHub offers a choice, pick **It's used in tests**, then continue. If any other file is named, stop and send me (Dickson) a screenshot.

</div>

### Step 3 · Switch on the website (GitHub Pages)

**Why:** this makes GitHub publish your dashboard as a website.

1. In Chrome, on your repository page https://github.com/Hotsecretz/lead-desk , click **Settings** (the gear tab in the row of tabs at the top: **Code**, **Issues**, **Pull requests**, **Actions** … **Settings**). This is the repository's Settings tab, not your own account settings under your round picture.
2. Click **Pages** in the left menu.
3. Under **Build and deployment**, **Source**: choose **Deploy from a branch**.
4. Under **Branch** there are two boxes. In the first, which says **None**, choose `main`. Leave the second on `/ (root)`.
5. Click **Save**.
6. Wait two minutes and refresh the page. A box appears: "Your site is live at https://hotsecretz.github.io/lead-desk/".

**Checkpoint:** open a new Chrome tab (**Ctrl + T**) and go to https://hotsecretz.github.io/lead-desk/ . Bookmark it (**Ctrl + D**): this is your dashboard. A welcome box appears: click **Start reading** to close it. You see the Lead Desk dashboard with a blue note: "**Demo mode** These leads are invented examples to show the design. Nothing you do here is saved. Add the Supabase settings to config.js to go live." Ignore "Add the Supabase settings": that is Step 8. This is the public try-out version: anyone you send this link to can click everything, and nothing is saved.

<div class="box amber"><span class="lbl">If it looks different</span>

"404 There isn't a GitHub Pages site here": wait another two minutes and press **Ctrl + F5**. Check that `index.html` is at the top of your repository, not inside another folder. If it is inside a folder, you dragged the folder instead of its contents: see the note under Step 2, Part 1, and upload again.

</div>

### Step 4 · Let the tool test itself

**Why:** before adding any keys, check that GitHub's computers can reach Parliament and ODPP. This free test uses a pretend AI and saves nothing.

1. In Chrome, go back to the tab with your repository, https://github.com/Hotsecretz/lead-desk . Click the **Settings** tab, then in the left menu **Secrets and variables** (click it to open it) → **Actions**.
2. Click the **Variables** tab, then **New repository variable**.
3. In **Name**, type `CONTACT_EMAIL`. In **Value**, type an email address the websites can write to about your tool (your work address is fine). Click **Add variable**.
4. Click the **Actions** tab at the top of the repository page (or go to https://github.com/Hotsecretz/lead-desk/actions and bookmark it). If you see a message that workflows are not enabled, click the green button under it. Usually there is no such message: go on.
5. In the left list, click **Daily pipeline**.
6. Click the grey **Run workflow** button on the right. A small box opens.
7. Leave **Use workflow from** on `main`. Tick **Dry run (no database writes, fake AI)**. Leave **Live check only** empty.
8. Click the green **Run workflow**.
9. After about 10 seconds a new line appears at the top of the list, with a yellow circle. If not, press **F5**.
10. Wait about five minutes, until the circle becomes a green tick. Click the line, then click **pipeline** on the left, then the line **Dry run (fake AI, no database)** to open its log.

**Checkpoint:** a green tick next to the run. In the log, each of the four sources (`ODPP · News & press statements`, `Hansard · National Assembly`, `Hansard · Senate` and `Statement Tracker · National Assembly`) has a line under it such as `6 listed, 5 new`, and the last line starts `Done:` and ends `status ok`. Example leads are marked `[MOCK]`: they come from the pretend AI.

Also on the Actions tab, a workflow called **Checks** ran by itself when you uploaded the files. A green tick there means all of Lead Desk's own tests passed on GitHub. A yellow circle means it is still running (it can take up to 30 minutes). A red cross: take a screenshot and send it to me. You can carry on with Part B meanwhile.

<div class="box amber"><span class="lbl">If you get a red cross on the Daily pipeline</span>

Near the end of the log, a line starting `ATTENTION` names the source and the reason. If it says Parliament and `HTTP 403`, Parliament's website has turned away GitHub's computers. Send me a screenshot: we will either ask Parliament to allow the tool or run that source differently.

</div>

## Part B · The database

### Step 5 · Create your Supabase project

**Why:** this is where Lead Desk stores everything. Supabase's free plan is enough.

1. On your laptop, open a new Chrome tab (**Ctrl + T**). Go to https://supabase.com and click **Start your project** (if you already have a Supabase account, click **Sign in** instead).
2. Click **Continue with GitHub** (one less password). Supabase uses the GitHub account that is signed in in this Chrome, so it must be `Hotsecretz` (Step 1, action 2). GitHub asks whether to let Supabase see your name and email. Click the green **Authorize** button. This is safe.
3. If Supabase first asks you to **Create an organization**: type `Grace Kerongo` as the name, choose **Personal** as the type and **Free** as the plan, and click **Create organization**.
4. Click **New project**. In **Name**, type `lead-desk-live`.
5. In **Database password**, type your own password of at least 24 letters and numbers, with no symbols. (Supabase's button that generates a password may add symbols, so do not use it. Symbols such as `@`, `%` or `#` break Step 9.)
6. Save that password now: in Chrome's password manager, or written in a notebook kept at home. You need it in Step 9.
7. Under **Region**, pick a European one, such as Frankfurt. Leave **Enable Data API** ticked.
8. Click **Create new project** and wait about two minutes. If you close the page while the project is being made, it keeps going. Sign in again at https://supabase.com/dashboard and click `lead-desk-live`.

**Checkpoint:** the project's home page, named `lead-desk-live`. Bookmark it (**Ctrl + D**). On the left is a menu of small icons. Hold the mouse over them to see their names: **Table Editor**, **SQL Editor**, **Authentication**, and **Project Settings** (the gear, at the bottom).

<div class="box amber"><span class="lbl">If it looks different</span>

Supabase's free plan allows two active projects. If it refuses, you already have two: open the older one you do not need, go to its settings and pause it. Do not reuse a project that holds your own tables.

</div>

### Step 6 · Build the tables

**Why:** an empty database has no tables. One file creates all of them, with the rules about who may see and change what.

1. On your laptop, open **File Explorer** → **Downloads** → `Lead-Desk_for-Grace_December-2026` → `For-Grace_Lead-Desk_December-2026` → `2_Upload-this-to-GitHub` (the unpacked tool folder from Step 2, Part 1). Open the `supabase` folder inside it.
2. Right-click `schema.sql` (it may show as `schema` without `.sql`). If you see **Show more options**, click it. Choose **Open with**, then **Notepad**. If Notepad is not in the list, click **Choose another app**, then **Notepad**.
3. In Notepad, press **Ctrl + A**, then **Ctrl + C**.
4. Go back to Chrome, to the Supabase tab with your `lead-desk-live` project (if you closed it: https://supabase.com/dashboard , then click `lead-desk-live`). Click **SQL Editor** in the left menu.
5. Click the **+** at the top of the list on the left, then **Create a new snippet** (or **New query**, whichever you see). A blank box opens. If it already has text, press **Ctrl + A** and **Delete** first.
6. Click in the big box and press **Ctrl + V** to paste.
7. Click **Run** (bottom right).
8. A box titled **Potential issue detected** may say the query "includes destructive operations". Click **Run query**. The file only resets its own access rules. It deletes no data.
9. Wait for the result area at the bottom to change (up to 30 seconds).

**Checkpoint:** the result area says **Success. No rows returned**. In the left menu, **Table Editor** lists tables including `leads`, `decisions`, `editors` and `notification_prefs`. You can close Notepad now (click **Don't save** if it asks). The tables are saved in Supabase for good.

### Step 7 · Decide who may sign in

**Why:** Lead Desk is for invited people only. Two things are needed for each person: a login, and their email on Lead Desk's list of editors. Both, so a login made by mistake still sees nothing.

**Switch off public sign-up:**

You are still in Chrome, in your Supabase project `lead-desk-live`.

1. Click **Authentication** in the left menu, then **Sign In / Providers**.
2. Find **Allow new users to sign up** and switch it **off**.
3. Click **Save changes**.

**Create your own login:**

1. Click **Authentication** → **Users** → **Add user** → **Create new user**.
2. In **Email address**, type the email you will sign in to Lead Desk with, in small letters. Use one you check every day (your work or personal address). It does not need to be the Gmail from Step 14.
3. In **User Password**, type a new password of at least 12 characters. This is your Lead Desk password, not the database password from Step 5. Save it like the other one.
4. Check that **Auto confirm user?** is ticked (it is, already). Click **Create user**.

**Make yourself the first admin:**

1. Click **SQL Editor**, then the **+** and **Create a new snippet** (or **New query**), as in Step 6.
2. Paste the text below. Change the email and name to yours. Type the email in small letters, with no spaces inside the quotation marks, exactly as you typed it for your login.
3. Click **Run**. Running it twice is harmless.

```sql
insert into public.editors (email, name, newsroom, is_admin) values
  ('grace@your-email.com', 'Grace Kerongo', 'NMG', true)
on conflict (email) do update set name = excluded.name, is_admin = true;
```

**Checkpoint:** **Authentication** → **Users** shows your email. In **Table Editor**, check that the box at the top left says `public`, then click `editors` in the list: it shows your row with `is_admin` set to `true`.

You will add the other editors and testers later from inside Lead Desk (Step 16). No more SQL is needed to set up.

### Step 8 · Connect the dashboard to the database

**Why:** the dashboard needs the database's address and a public key. Both are safe to put in a public file: the database's own rules decide who sees what.

1. In Chrome, in your Supabase project `lead-desk-live`, click **Project Settings** (the gear icon, bottom left), then **Data API**.
2. Next to **Project URL**, click the small copy icon (two squares). Open Notepad (press the **Windows key**, type `Notepad`, press **Enter**) and paste it there with **Ctrl + V**. Keep Notepad open. It looks like `https://abcdefghijkl.supabase.co`.
3. Click **API Keys** (also under **Project Settings**).
4. Back in Chrome, under **Publishable key**, click the copy icon next to the key that starts `sb_publishable_`. Click in Notepad, press **Enter** for a new line, and paste it. Do not copy anything under **Secret keys**.
5. Go back to the Chrome tab with your repository, https://github.com/Hotsecretz/lead-desk (the **Code** tab). In the list of files, click `config.js`, then the **pencil** icon (top right of the file).
6. Find the line that starts `supabaseUrl: "",`. In Notepad, select the Project URL line (click at its start, hold **Shift**, click at its end) and press **Ctrl + C**. Back in GitHub, click exactly between the two quotation marks `""` and press **Ctrl + V**.
7. Do the same on the next line, `supabasePublishableKey: "",`, with the publishable key.
8. Do not touch anything after `//`: that is only an example. Each line must still end with `",` (quotation mark, comma). The two lines should now look like this:

```js
  supabaseUrl: "https://abcdefghijkl.supabase.co",
  supabasePublishableKey: "sb_publishable_...",
```

9. Click **Commit changes**. If GitHub asks again in a small box, leave the message as it is and click **Commit changes** again.
10. Keep Notepad open: you use it again in Step 9. (If you closed it, nothing is lost. Both values can be copied again from Supabase.)

**Checkpoint:** wait two minutes, then go to your dashboard tab, https://hotsecretz.github.io/lead-desk/ , and press **Ctrl + F5**. If you still see the blue Demo mode note, wait two more minutes and press **Ctrl + F5** again. You see **Sign in to Lead Desk**. Type the email and password from Step 7 and click **Sign in**. Click **Start reading** to close the welcome box. You see "Nothing on the desk yet." and an amber line: "No morning run has finished yet. Check the Actions tab on GitHub." That is correct.

<div class="box amber"><span class="lbl">Never put these in config.js</span>

The **secret** key (`sb_secret_…`), your database password, or any AI key. `config.js` is public. If one ever ends up there, tell me: the key must be replaced, not just deleted.

</div>

### Step 9 · Give GitHub its one secret

**Why:** the morning pipeline runs on GitHub's computers and needs the database's private address to save leads. This is the only secret GitHub needs. Everything else you set inside Lead Desk.

1. In Chrome, go back to the Supabase tab with your `lead-desk-live` project (or https://supabase.com/dashboard , then `lead-desk-live`). Click **Connect** in the bar at the top. A large box opens.
2. On the **Direct** tab, set **Connection Method** to **Session pooler**, and **Type** to **URI**.
3. Click the copy icon next to the address. It starts `postgresql://postgres.` and contains `pooler.supabase.com:5432`.
4. Click in Notepad (open it again from the Start menu if you closed it), press **Enter** twice for a new line, and paste it with **Ctrl + V**.
5. Find `[YOUR-DATABASE-PASSWORD]` in it. Double-clicking will not select all of it. Click just before `[`, hold **Shift** and click just after `]`.
6. Type or paste your database password from Step 5, so it replaces the selected text, square brackets included. Check that there is no space before or after it. (If you saved it in Chrome: in a new tab go to `chrome://password-manager`, search `supabase`, click the entry and the eye icon, and copy it. If you wrote it in your notebook, type it carefully.)
7. Go back to the Chrome tab with your repository, https://github.com/Hotsecretz/lead-desk . Click the **Settings** tab → **Secrets and variables** → **Actions** → the **Secrets** tab → **New repository secret**.
8. In **Name**, type `DATABASE_URL`. In Notepad, select the whole address line (click at its start, hold **Shift**, click at its end) and press **Ctrl + C**. Back in GitHub, click in **Secret** and paste it. Click **Add secret**.
9. Close Notepad. It asks whether to save. Click **Don't save**.

**Checkpoint:** the Secrets tab lists `DATABASE_URL`, with when it was updated. GitHub will never show its value again. That is correct. You cannot check the value here: the Setup check in Step 11 does that. If you are unsure, click the pencil next to it and paste again.

<div class="box amber"><span class="lbl">Why "Session pooler" and not the first address Supabase shows</span>

Supabase's first address uses a newer kind of internet address (IPv6) that GitHub's computers cannot reach. The Session pooler address works from GitHub.

</div>

## Part C · Inside Lead Desk

### Step 10 · Choose your AI

**Why:** the AI drafts each lead. Lead Desk starts with Google's Gemini, which is free for this use. You can add or switch to another AI later in the same place, with one paste.

**Get a free Gemini key:**

1. On your laptop, open a new Chrome tab (**Ctrl + T**). Go to https://aistudio.google.com and sign in with a Google account. A personal account is fine. If Chrome is already signed in to a Google account you do not want to use (for example an NMG one), click the round picture at the top right of the AI Studio page and choose or add the right account. Some work accounts block AI Studio: if it refuses, use a personal one.
2. The first time, Google asks you to accept its terms. Tick the box that agrees to the terms. Leave the email-updates box empty. Click **Continue** (or a button with similar words).
3. In the left menu, click **Get API key** (or **API keys**).
4. Click **Create API key**. If a box asks you to choose a project, pick the option to create a new one. Do not pick a project you use for anything else. A new project has no billing, so it uses the free allowance.
5. A long line of letters and numbers appears. Click the copy button **once**. Do not copy anything else until you have pasted it in Lead Desk below. Leave this tab open.

**Put it in Lead Desk:**

1. Go back to the Chrome tab with your dashboard, https://hotsecretz.github.io/lead-desk/ (or open a new tab and go there). If you see **Sign in to Lead Desk**, sign in with your email and Lead Desk password from Step 7.
2. Click **Settings** at the top. Scroll down past **Notifications** and **Sources and schedule** to the heading **Administration**. The first box is **AI**.
3. On the **Google Gemini** row, click in the box under **Google Gemini key**. Press **Ctrl + V** once.
4. Click **Save key**.
5. The box empties. A green line says "Google Gemini key saved." Under the box you see **Saved · ends in …** with the last four characters, who saved it and the date. If it says "Not saved:" in red, read the reason. Nobody, including you, can read the key back from Lead Desk. To change it, paste a new one.

**Checkpoint:** the top of the AI box says **Lead Desk will try Google Gemini first.** Under the Google Gemini row you see **Saved · ends in …**. After the first run, a status line under each AI says how it did.

<div class="box blue"><span class="lbl">Free or paid, and switching later</span>

Gemini's free allowance is enough for a normal morning, and Lead Desk keeps within it (at most 20 AI drafts per run on a free AI; you can change that number in **Most AI calls per morning run** in the same box). On the free plan Google may use what is sent to improve its products, and its reviewers may read it. Lead Desk only sends public documents, but tell NMG. If you ever want more reliability, add a key on the **Anthropic Claude** row (about KES 400 to 650 a month: see "Choosing or switching your AI", after "Using it every day"). Lead Desk then uses it automatically whenever Gemini is busy or its free allowance runs out, and each lead says which AI wrote it.

</div>

### Step 11 · Press the Setup check

**Why:** one button tests every key and setting and tells you exactly what to fix. Use it now, and whenever you change a setting.

1. Go back to the Chrome tab with your repository and click the **Actions** tab (or go to https://github.com/Hotsecretz/lead-desk/actions). Click **Setup check** in the left list.
2. Click the grey **Run workflow** button, then the green **Run workflow**. Leave the tick box empty this time.
3. After about 10 seconds a new line appears. Wait about two minutes, until it has a green tick or a red cross.
4. Click the run. Its **Summary** page shows a table, one line per check.

**Checkpoint:** every line in the table says **OK**, except **Email digest**, **Alert email (ALERT_EMAIL)**, **Push notifications**, **Telegram** and **Testers (Supabase secret key)**, which say **not set up (optional)**: those come in Part D.

<div class="box amber"><span class="lbl">If a line says PROBLEM</span>

Read the **Fix** under it. It names the exact setting and where it lives. Fix it, then press Setup check again. The most common ones:

- **Database address (DATABASE_URL)** says "The address still contains [YOUR-DATABASE-PASSWORD]": go back to Step 9 and replace it with your password.
- **Database connection** says PROBLEM: check the password you put in the address in Step 9.
- **Supabase sign-ups**: sign-ups are still allowed (Step 7).
- "This looks like the key pasted twice. Paste it once.": paste the key again, once.
- "Google says this project has prepaid billing with no credit left": make a new Gemini key in a **new project** (Step 10).

The Setup check never shows your keys, so its page is safe to screenshot and send me.

</div>

### Step 12 · The first real run

1. In Chrome, on https://github.com/Hotsecretz/lead-desk/actions : click **Daily pipeline** in the left list, then the grey **Run workflow**.
2. This time do **not** tick anything. Click the green **Run workflow**.
3. Wait for the green tick. The first run can take up to 20 minutes.
4. Click the run, then **pipeline**, then the line **Run pipeline** to open its log. You can close the tab while it runs: the run carries on, on GitHub's computers. Come back to the Actions address later to see it.

**Checkpoint:** the log's last line looks like `Done: 12 new document(s), 20 AI call(s), 15 new lead(s), status ok`. Go to your dashboard tab, https://hotsecretz.github.io/lead-desk/ , and press **Ctrl + F5**: the digest shows real leads. In the log, a line "AI budget for this run reached" is normal on the first day. The remaining documents are read tomorrow. If the log says `0 new lead(s)` but `status ok`, nothing new was published. Check again tomorrow.

From now on it runs by itself every morning at about 06:17 Nairobi time.

### Step 13 · Work your first lead

You are on your dashboard, https://hotsecretz.github.io/lead-desk/ , on the **Digest** tab.

1. Click a lead card to open it. Read the summary, then the **verbatim extract**: the computer has already checked that it is copied word for word from the document, and on which page. **Primary source** opens the original document.
2. Find the **Fact-check ladder** box (to the right of the card, or below it on a small screen). Tick each box you have checked. You do not need all of them to docket.
3. Click **Docket** under the card.

**Checkpoint:** a short message at the bottom of the screen says "find it in the Docket tab", and the number on the **Docket** tab goes up by one. Then go to the Supabase tab (https://supabase.com/dashboard → `lead-desk-live`). Click **Table Editor** → `decisions`: it shows a row with your email in `editor_email`, `docket` in `status`, and the time in `created_at`. (Times there are in UTC, three hours behind Nairobi.) That is your audit trail.

## Part D · Notifications and testers

### Step 14 · The morning email

**Why:** editors get one email after each morning run that found new leads, with a link to each. You also get an alert if a source stops working.

**Make a Gmail "app password"** (a separate password Google gives a program, so your real password is never used):

You are on your laptop, in Chrome.

1. Decide which Gmail account will send the emails, and make sure Chrome is signed in to that account: open https://myaccount.google.com and check the name and address at the top. If it is the wrong one, click the round picture at the top right and switch or add the right account. It must have **2-Step Verification** switched on. To check: open https://myaccount.google.com/security . Under **How you sign in to Google**, **2-Step Verification** must say On. If it is off, click it and follow Google's steps.
2. Open https://myaccount.google.com/apppasswords . Type the name `Lead Desk` and click **Create**. If the page says app passwords are not available, you are probably on a work account. Use a personal Gmail made for Lead Desk, or ask NMG IT.
3. Google shows a 16-character password once, in a yellow or grey box. Select it with the mouse and press **Ctrl + C**. Do not close this box until it is saved in Lead Desk (action 6 below).

**Put it in Lead Desk:** open a new Chrome tab (**Ctrl + T**) and go to your dashboard, https://hotsecretz.github.io/lead-desk/ . Click **Settings** at the top → scroll to **Administration** → the **Email** box.

1. Click **Use Gmail**. This fills in **Mail server** (`smtp.gmail.com`) and **Port** (`587`). These tell Lead Desk how to reach Gmail's sending service. Do not change them.
2. In **Sign-in name**, type the Gmail address.
3. In **Send from**, type for example `Lead Desk <the.gmail.address@gmail.com>`.
4. In **Who gets the alerts**, type your own email. It gets a message when a run fails or a source stops working.
5. Click **Save email settings**.
6. In **Email password**, paste the 16-character password (spaces do not matter) and click **Save**. Now you may close the Google tab. You never need that password again.

**Checkpoint:** under **Email password** you see **Saved · ends in …**. In Step 18 you send a test email. Until then, there is nothing to see.

Each editor can switch the email off, or ask for High leads only, under **Settings** → **Notifications**.

### Step 15 · Alerts on phones and laptops

**Why:** a lead can reach an editor's phone like a message, and a tap opens it.

**Once, as admin:**

1. On your laptop, in Chrome, on your dashboard https://hotsecretz.github.io/lead-desk/ : click **Settings** → scroll to **Administration** → the box titled **Phone and browser alerts** (below the **Telegram** box). Do not confuse it with the switch of the same name in the **Notifications** box at the top.
2. Click **Set up phone alerts**. Lead Desk makes its alert keys itself and saves them. Nothing to copy.
3. In **Contact address**, type the same email you used for `CONTACT_EMAIL` in Step 4, and click **Save**. (The phone companies' alert services ask for one.)

**On each laptop:**

1. Open the dashboard, sign in, and click **Settings**. In the **Notifications** box, click **Turn on notifications on this device**.
2. Chrome shows a small box near the address bar. Click **Allow**. If you missed it: click the icon left of the web address, then **Notifications**, then **Allow**, and press the button again.

**On a phone:** send yourself the dashboard link, https://hotsecretz.github.io/lead-desk/ , on WhatsApp (to yourself, in the "Message yourself" chat) and tap it on the phone. If WhatsApp opens it inside its own small browser, tap the three dots or the share icon and choose **Open in Chrome** (Android) or **Open in Safari** (iPhone).

- **iPhone** (iOS 16.4 or newer): open the link in **Safari**, tap **Share** → **Add to Home Screen**. Open Lead Desk from the new icon, sign in, then **Settings** → **Turn on notifications on this device** → **Allow**. iPhones only allow alerts for sites added to the Home Screen.
- **Android:** open the link in **Chrome**, sign in, then **Settings** → **Turn on notifications on this device** → **Allow**.

**Checkpoint:** the Notifications box says **Notifications are on for this device.** In Step 18 you send a test alert.

### Step 16 · Add editors and testers

**Why:** anyone who should use Lead Desk needs a login. Lead Desk can create the login and email the person their details, so you never touch the database again.

**Once: give Lead Desk permission to create logins.**

1. On your laptop, in Chrome, go to the Supabase tab (https://supabase.com/dashboard → `lead-desk-live`). Click **Project Settings** (the gear, bottom left) → **API Keys**.
2. Under **Secret keys**, click **Add new secret key** (or a button with similar words). Name it `lead-desk-invites` and create it.
3. Click the eye or copy icon next to it, so the full key starting `sb_secret_` is copied.
4. Go back to the Chrome tab with your dashboard, https://hotsecretz.github.io/lead-desk/ . Click **Settings** → scroll to **Administration** → the **Testers and editors** box. Paste the key in the **Supabase secret key** box at the bottom and click **Save**. (Email from Step 14 must also be set up, because the invitation is sent by email.)

**Each time you add someone:**

1. In the **Testers and editors** box, under **Add a tester**, type their **Name** and **Email address**.
2. Tick **Make them an administrator too** only for people you trust completely. An administrator decides which AI, email account and Telegram group Lead Desk uses, so an administrator can choose where leads and saved passwords are sent. Most editors and testers should not be administrators.
3. Click **Add tester**.
4. The invitation goes out at the next morning run. To send it straight away, go to the GitHub Actions tab, https://github.com/Hotsecretz/lead-desk/actions , click **Send tester invites** in the left list → **Run workflow** → the green **Run workflow**. Wait for the green tick (about two minutes).
5. They receive an email titled "You are invited to Lead Desk", sent from the Gmail account in Step 14. It holds the dashboard link, their email and a temporary password. After signing in they click **Change password** (at the top right of the dashboard, next to **Sign out**) and choose a new one of at least 12 characters. Send them the message in "What to tell your editors" too.

**To remove someone:** **Remove** next to their name, then **Remove** again in the box that asks. Their access ends immediately. Their login is deleted at the next morning run (or when you run **Send tester invites**). Their past decisions stay in the record with their name.

**Checkpoint:** the box shows the person. At first it says **Waiting for the next morning run**. After the invite is sent it says **Invite emailed**. After they sign in it says **Active**. If it says **Waiting:** followed by a reason (for example "the Supabase secret key is not saved yet"), fix that.

### Step 17 · A Telegram group for the desk (optional)

**Why:** the digest can also arrive in a Telegram group, where the whole desk sees it. Skip this step if you do not want it.

Do actions 1 to 3 and 6 to 9 on your laptop, so you never have to move the token from phone to laptop. Use Telegram on the laptop: go to https://web.telegram.org in Chrome and sign in with your phone (or use the Telegram Desktop app). Actions 4 and 5 can be done on the phone or the laptop.

1. In Telegram on the laptop, search for **@BotFather** (it has a blue tick), open the chat and send `/newbot`. Answer its two questions (a name, then a username ending in `bot`).
2. It replies with a token (a long code after "Use this token to access the HTTP API"). Select it and press **Ctrl + C**. Never forward it on WhatsApp or by email.
3. In a Chrome tab with your dashboard, https://hotsecretz.github.io/lead-desk/ : **Settings** → scroll to **Administration** → the **Telegram** box. In the **Bot token** box, paste it and click **Save**.
4. Add your new bot to the desk's group: open the group, tap or click its name at the top → **Add members** (or **Add member**) → search for your bot's username → add it.
5. In the group, send `/start@` followed by your bot's username (for example `/start@leaddesk_nmg_bot`). The bot only sees commands sent to it by name, like this one.
6. On the laptop, open a new Chrome tab (**Ctrl + T**). In the address bar, type `https://api.telegram.org/bot`, then paste your token right after it (copy it again from the BotFather chat if needed), with no space, then type `/getUpdates`. Press **Enter**. The address looks like `https://api.telegram.org/bot123456:ABC.../getUpdates`.
7. The page is a block of code. Press **Ctrl + F** and type `"chat":{"id":-` to find it.
8. Copy the number after `"id":`, minus sign included. It is a number that starts with a minus sign, such as `-123456789`. Your number may or may not start with -100. Both are fine.
9. Go back to the dashboard tab. In the **Telegram** box, paste it in **Chat id** and click **Save** next to it. Close the `getUpdates` tab: its address contains your token, so do not bookmark it or share it.

**Checkpoint:** the Telegram box shows **Saved · ends in …** under **Bot token**, and a green line "Chat id saved." If the `getUpdates` page shows nothing, send the `/start@…` message again and reload within a few minutes. Telegram keeps messages there for 24 hours.

### Step 18 · Test every notification

1. In Chrome, go to https://github.com/Hotsecretz/lead-desk/actions . Click **Setup check** in the left list → the grey **Run workflow**.
2. In the box that opens, tick **Also send a test email, Telegram message and push to every subscribed device**.
3. Click the green **Run workflow**. Wait about two minutes, then open the run's **Summary** page.

**Checkpoint:** every line you set up says **OK**, including **Test email** and **Test push** (and **Test Telegram message** if you did Step 17). A test email arrives in the inbox you typed in **Who gets the alerts** (Step 14). Check it in Gmail or your email on the laptop or phone. If it is in spam, open it and click **Not spam** (or **Report not spam**) once. A test alert appears on each device you switched on, and the Telegram group gets a test message.

<div class="box green"><span class="lbl">You are done when</span>

The Setup check is all **OK** or **not set up (optional)**, a test email has arrived, your phone shows the test alert, and tomorrow morning, after the run finishes, you get the morning email (usually between 06:30 and 07:30: see "When the morning run is late"). Then send your editors the message in "What to tell your editors".

</div>

## When something goes wrong

| What you see | What to do |
|---|---|
| Not sure whether a setting is right | Press **Setup check**. It names the problem and the fix |
| The dashboard still shows an old version | Wait two minutes, press **Ctrl + F5** |
| A red message: "config.js could not be read" | A comma or quotation mark is missing in `config.js`. Compare it with Step 8 |
| "Email not confirmed" when signing in | In Supabase, delete that user and create them again with **Auto confirm user?** ticked |
| "You are signed in, but your email is not on the editors list." | Add them in **Settings** → **Administration** → **Testers and editors** |
| **Assign (locked)**, "Assign is locked until all five levels are cleared", or "Untick refused" | The ladder is working. Tick the open boxes. To untick an assigned lead, move it to **Hold** first |
| Amber line: "No morning run has finished yet" | GitHub **Actions** tab: if the Daily pipeline is switched off, click **Enable workflow**. In Supabase, restore the project if it says it is paused (the button says Restore or Resume). Free projects pause after a week without use |
| A red cross on the Daily pipeline | Open the log. `ATTENTION … DOWN` names a source; `Setup problem:` names a file with a mistake. You also get an alert email |
| A red cross on **Checks** | Take a screenshot and send it to me |
| The AI box says Gemini's free allowance is used up | Nothing to do: it resets daily, and the waiting documents are read the next morning. To avoid it, add an Anthropic Claude key as back-up |
| No morning email | Check spam once. Then run **Setup check** with **Also send a test email, Telegram message and push to every subscribed device** ticked |
| No phone alert | iPhone: open Lead Desk from the Home Screen icon. Laptop: in Windows, open **Start** → **Settings** → **System** → **Notifications** and check Chrome is switched on and Do not disturb is off |
| A key may have leaked (pasted in a chat or email) | Make a new key where you got it, paste it in Lead Desk, and delete the old one at the provider |
| An editor, or you, forgot the Lead Desk password | See "Forgotten passwords" below |
| Nothing has arrived by 09:00 | See "When the morning run is late" below |

## When the morning run is late

The **Daily pipeline** is set to start at 06:17 Nairobi time. GitHub starts scheduled runs when its computers are free, so on a busy morning it can start late, sometimes by an hour or more. On rare days GitHub skips it altogether. This is GitHub's rule for all free scheduled runs, not a fault in Lead Desk.

The morning email, phone alert and Telegram message are sent **at the end** of the run, which takes about 5 to 20 minutes. So on a normal day they arrive between about 06:30 and 07:30. They are sent **only when the run found new leads**: on a quiet day with nothing new, no email comes, and that is correct.

**If nothing has arrived by 09:00:**

1. On your laptop or phone, open the dashboard, https://hotsecretz.github.io/lead-desk/ . The grey pill at the top (on a laptop) or the source panel says when the last run finished. If it finished this morning and found nothing new, there is nothing to do.
2. If not, open https://github.com/Hotsecretz/lead-desk/actions and click **Daily pipeline** in the left list. Look at the top line:
   - **A yellow circle:** it is still running. Wait.
   - **A red cross:** open it and see "When something goes wrong".
   - **No run from today at all:** start one yourself. Click the grey **Run workflow**, tick nothing, and click the green **Run workflow**. The email follows when it finishes.
   - **A note that the workflow is disabled:** click **Enable workflow**, then start a run as above.
3. If you started a run by hand and nothing came after 30 minutes, take a screenshot of the Actions page and send it to me (Dickson).

## Forgotten passwords

The Lead Desk sign-in screen has no "Forgot password?" link. Lead Desk only sends emails through the Gmail you set up in Step 14, and only from the morning run, so it cannot email a reset link the moment someone asks. Instead, an admin gives the person a fresh temporary password, like this.

**An editor or tester forgot their password** (you do this as admin, on your laptop, in Chrome):

1. On your dashboard, https://hotsecretz.github.io/lead-desk/ , click **Settings** → scroll to **Administration** → **Testers and editors**.
2. Click **Remove** next to the person, then **Remove** again in the box that asks. Their access ends at once.
3. Go to https://github.com/Hotsecretz/lead-desk/actions → **Send tester invites** → **Run workflow** → the green **Run workflow**. Wait for the green tick (about two minutes). This deletes their old login. Do not skip this: if you add them back before the old login is deleted, Lead Desk keeps the old login and sends no new password.
4. Back on the dashboard, in **Testers and editors**, under **Add a tester**, type their **Name** and **Email address** exactly as before. Tick **Make them an administrator too** only if they were one. Click **Add tester**.
5. Run **Send tester invites** again (as in action 3), or wait for the next morning run.

**Checkpoint:** the person shows **Invite emailed**, and they receive a new "You are invited to Lead Desk" email with a new temporary password. Their past decisions stay in the history, under their email, because history is never deleted. Their notification choices and alert devices are cleared by the removal, so they turn alerts on again (see "What to tell your editors").

**If they never signed in at all** (the first invite email was lost or deleted), you do not need to remove them. In **Add a tester**, type their name and email again and click **Add tester**, then run **Send tester invites**. Because their login was never used, Lead Desk gives it a new temporary password and emails it. If their line says **Waiting:** with a reason, fix that reason first: the invite is then sent at the next run.

**You forgot your own password** (you are the admin, so you use Supabase):

1. On your laptop, in Chrome, go to https://supabase.com/dashboard and sign in with **Continue with GitHub** (as `Hotsecretz`). Click `lead-desk-live`.
2. Click **Authentication** → **Users**. Find your email in the list.
3. Click the **...** at the end of your row (or click the row to open it) and choose **Delete user** (or similar words). Confirm.
4. Click **Add user** → **Create new user**. Type the same email, in small letters, and a new password of at least 12 characters. Check that **Auto confirm user?** is ticked. Click **Create user**.
5. Sign in to the dashboard with the new password.

**Checkpoint:** you are signed in and **Settings** still shows **Administration**. Deleting a login does not touch Lead Desk's list of editors, so you are still the admin, and all your past decisions stay. Supabase's own "send password recovery" email does not work here without extra email set-up, so use the steps above. If another editor is also an admin, they can instead use the editor route above for you.

## Using it every day

- **The ladder.** Levels 1 and 2 are the computer's checks: the document was fetched and fingerprinted, and the AI's quote and figures were found in it. Levels 3 to 5 are your editors' boxes. **Assign** unlocks only when every box is ticked, and the database itself refuses it otherwise. An invented quote can never be cleared. A figure that does not match can be resolved by an editor, and that click is saved with their name.
- **Changing the ladder boxes or house rules.** These are text files in your repository: `pipeline/config/checklist.yaml` (the boxes) and `pipeline/config/house_rules.md` (rules the AI must follow). For sources, see the next section, "Adding or switching on a source". Open the file on GitHub, click the pencil, change the words (keep each box in double quotation marks), and commit. Then press **Setup check**: a mistake is named, with the fix. The **Checks** workflow also tests every change automatically. If it shows a red cross after your change, open the file, click **History**, and send me the link.
- **Adding a document by hand.** Click **+ Add a document by link**, paste its link, then click **Queue for the next run**. The next morning run reads it.
- **Getting your data out.** **Download CSV** on the Digest or Docket opens in Excel. For everything, including every decision ever made: Supabase **Table Editor** → **...** next to a table → **Export data** → **Export table as CSV**.
- **The public demo.** Send people https://hotsecretz.github.io/lead-desk/?demo=1 to try Lead Desk with invented leads. Nothing they do is saved.

## What to tell your editors

After you add someone in Step 16, send them this message on WhatsApp or by email. Copy it from this PDF (select the text, **Ctrl + C**) and paste it into the message. Send it **before** you run **Send tester invites**, so they know the invite email is real. Never put a password in it.

<div class="box blue"><span class="lbl">Message to copy</span>

Hello. I have added you to Lead Desk, our newsroom's morning story-lead tool. Here is how to start.

1. **Your invite.** You will get an email titled "You are invited to Lead Desk". It holds the dashboard link (https://hotsecretz.github.io/lead-desk/), your email and a temporary password. If it is not in your inbox, check spam.
2. **Sign in.** Open the link on your laptop (in Chrome) or your phone. Type your email and the temporary password and click **Sign in**. Click **Start reading** to close the welcome box.
3. **Change your password.** Click **Change password** at the top right, next to **Sign out**. Type a new password of at least 12 characters and click **OK**. Then delete the invite email.
4. **Turn on alerts on your laptop.** Click **Settings**. In the **Notifications** box, click **Turn on notifications on this device**, then **Allow**.
5. **Turn on alerts on your phone.** On an **iPhone**, open the link in **Safari**, tap **Share** → **Add to Home Screen**, then open Lead Desk from the new icon and sign in. iPhones only allow alerts for sites added to the Home Screen (iOS 16.4 or newer). On **Android**, open the link in **Chrome** and sign in. Then, on either phone: **Settings** → **Turn on notifications on this device** → **Allow**. In the same box you can choose High leads only, or switch the morning email off.
6. **Use the ladder.** Each lead was drafted by an AI: verify before assigning. Levels 1 and 2 are the computer's checks. Levels 3 to 5 are yours: tick each box once you have checked it yourself. **Docket** keeps a lead for later, **Hold** pauses it, **Dismiss** drops it. **Assign** stays locked until all five levels are clear. Every click is saved with your name and the time.
7. **Questions, or a forgotten password:** ask me. There is no "Forgot password?" link: I give you a new temporary password.

</div>

## Adding or switching on a source

Every source Lead Desk reads is listed in one text file: `pipeline/config/sources.yaml` in your repository. You never touch the dashboard's code to change sources. Each source is a short block of lines starting `- id:`. The line `enabled: true` means it is read every morning; `enabled: false` means it is skipped.

Some sources are already written into the file and switched off, ready for you: **ODPC Determinations**, **Auditor General Reports**, the two **Bills** sources, and the two Kenya Law sources.

**Switching on a prepared source (example: ODPC).** ODPC's website allows tools to read it, and its list of determinations was read without trouble on 19 November 2026. It stays off until you have read a few determinations yourself and are happy with them.

1. On GitHub, in your `lead-desk` repository, click `pipeline`, then `config`, then `sources.yaml`.
2. Click the **pencil** icon (top right of the file).
3. Press **Ctrl + F** and type `odpc_determinations` to find its block.
4. A few lines below it, find `enabled: false`. Click just after `false`, delete the word, and type `true`. Leave the note after `#` as it is: anything after `#` is only a note.
5. Click **Commit changes**, then **Commit changes** again in the small box.
6. Click the **Actions** tab → **Daily pipeline** → the grey **Run workflow**.
7. Tick **Live check only (is each source reachable? does its page still parse?)** and click the green **Run workflow**. A live check only reads each source's list. It uses no AI and saves nothing.
8. When the run has a green tick, click it, then **pipeline**, then the line **Live check (read-only, no AI, no database)**.

**Checkpoint:** in the log, the block that starts `=== odpc_determinations (enabled)` has a line starting `OK:` with a number of items, followed by up to three document titles. From the next morning run, ODPC appears in **Source health** on the dashboard and its leads carry the tag `ODPC`.

If the line says `FAILED`, `WARNING: page loaded but no items matched`, or `NOT FETCHED`, change `true` back to `false`, commit, and send me a screenshot of that block.

**Adding a new source.** The easiest way is to copy an existing block of the right kind and change it. There are four kinds:

| Kind | What it reads | Good for | Example already in the file |
|---|---|---|---|
| `rss` | A news feed (RSS or Atom). Many sites have one, often at an address ending `/feed/` | Press releases and news pages | none yet |
| `wordpress` | The list of posts that every WordPress website offers | Government sites built with WordPress | `odpp` |
| `html_links` | Any web page: it collects the links on it that lead to documents, usually PDFs | Lists of reports, Hansards, determinations | `hansard_na`, `odpc_determinations` |
| `kenyalaw_listing` | A Kenya Law listing page | Kenya Law only, once you have permission | `kenya_law_judgments` |

What each line means:

| Line | What it means |
|---|---|
| `id` | A short name for the computer, in small letters with no spaces, for example `ombudsman`. Each source needs its own. Never change it later: the database uses it |
| `name` | What editors see in **Source health** |
| `short_name` | The tag on each lead card |
| `kind` | One of the four kinds above |
| `url` | The address of the page or feed to watch, in quotation marks |
| `enabled` | `true` to read it every morning, `false` to skip it |
| `max_items` | How many of the newest items to look at each morning (15 if you leave it out). Keep it small, so the AI's daily allowance lasts |
| `triage` | Optional. A list of words. Only documents containing one of them go to the AI. Leave it out for short press releases |
| `link_pattern` | Only for `html_links`. Which links count as documents. `'/wp-content/uploads/.*\.pdf$'` means "PDF files in a WordPress uploads folder" |
| `link_scope` | Only for `html_links`, optional. Which part of the page to look in, so menus and side boxes are ignored |
| `permission` | Only when you have real written permission from the publisher. See below |

To add one:

1. Open `sources.yaml` with the pencil, as above.
2. Find a block of the same kind (see the table). Select it from its `- id:` line to the line before the next `- id:`, and press **Ctrl + C**.
3. Click at the very end of the file, press **Enter** twice, and press **Ctrl + V**.
4. In your copy, change `id`, `name`, `short_name` and `url`. Change `max_items` if you like. Set `enabled: true`.
5. Keep the spaces at the start of each line exactly as in the block you copied. The `- id:` line starts with two spaces and the lines under it with four. Use the space bar, never the **Tab** key.
6. Commit, then run **Setup check**. Its line **Settings file sources.yaml** must say **OK**. If it says PROBLEM, it names the line with the mistake. Fix that line, or undo your edit from the file's **History**.
7. Run **Daily pipeline** with **Live check only** ticked, as above, and read the block for your new `id`.

A new `rss` source looks like this. The address is only an example: use the real feed's address.

```yaml
  - id: example_feed
    name: "Example Authority · Press releases"
    short_name: "Example"
    kind: rss
    url: "https://www.example.go.ke/feed/"
    enabled: true
    max_items: 10
```

<div class="box amber"><span class="lbl">The robots.txt rule</span>

Before it reads any website, Lead Desk reads that site's robots.txt, the file in which a website says what automatic tools may read. If the site asks tools to stay away from a page, or says its content must not be given to an AI (`ai-input=no`), Lead Desk refuses to read it and says so in **Source health** and in the live check (`NOT FETCHED`). This cannot be switched off by accident, and it should never be worked around.

This is why Kenya Law stays off. Once Kenya Law gives written permission (see the draft letter at the end of this guide), add a line such as `permission: "Email from Kenya Law, 2 Dec 2026, ref ABC"` to each of the two Kenya Law blocks, at the same indentation as `enabled`, and set them to `enabled: true`. Only write a `permission:` line when the permission is real.

</div>

<div class="box blue"><span class="lbl">What Lead Desk cannot read yet</span>

- **Scanned PDFs.** A scanned document is a picture of a page, with no text inside it, so the AI gets nothing to read. This is why the two **Bills** sources are off: most bill PDFs were scanned when they were checked.
- **Unusual page layouts.** An `html_links` source may find no documents (`WARNING: page loaded but no items matched`) or say "the page layout has changed". It then needs a new `link_pattern` or `link_scope`. Set it back to `enabled: false` and send me the live-check log: I will help you with those two lines.
- **A single document.** For one document that is not on a source you follow, you do not need a new source. Click **+ Add a document by link** on the Digest, paste its link, then click **Queue for the next run**.

</div>

## Choosing or switching your AI

Everything happens in **Settings** → **Administration** → **AI**. To add an AI: paste its key on its row and click **Save key**. To change which goes first: **Use this first**. To stop using one: **Clear**, then **Remove the key**. To change the model: pick from the list, or choose **Other model…** and type its name.

| AI | Cost | Where to get a key |
|---|---|---|
| **Google Gemini** | Free allowance; enough for a normal morning | https://aistudio.google.com → Get API key (use a new project) |
| **Anthropic Claude** | Paid: Claude Haiku about USD 3 to 5 a month at full use (about KES 400 to 650). Minimum top-up USD 5. Set a monthly limit at https://platform.claude.com/settings/spend-limits | https://platform.claude.com/settings/keys |
| **OpenAI** | Paid, similar to Claude Haiku for small models | https://platform.openai.com/api-keys |
| **OpenRouter** | One key for many companies' models. Models ending `:free` cost nothing but allow about 50 requests a day | https://openrouter.ai/settings/keys |
| **Groq** | Free allowance, small: best as a back-up. Check the model name on Groq's site before choosing it | https://console.groq.com/keys |
| **Other (OpenAI-compatible)** | Any service that follows OpenAI's format: its web address, key and model name | that service's website |

## Keeping it running

| Question | Today | Decide with NMG |
|---|---|---|
| Who pays? | GitHub, Supabase and the Gemini free allowance cost nothing. A Claude back-up costs about KES 400 to 650 a month | Free only, your card, or NMG's budget |
| Who owns the accounts? | You, personally | If NMG adopts it, move them to NMG accounts, and make a second person an admin in Settings → Administration → Testers and editors |
| Who looks after it? | You | One named person at NMG who can take over when you are away |

Four things will break one day, and Lead Desk tells you about each.

- **A source changes its website:** it shows Down and you get an alert email. On GitHub, run **Daily pipeline** with **Live check only (is each source reachable? does its page still parse?)** ticked, and send the log to me or your NMG contact.
- **A source turns the tool away:** respect it and ask the publisher, as with Kenya Law.
- **An AI model is retired or its free allowance ends:** the run moves to the next model or AI by itself. Choose a new model in Settings → Administration → AI.
- **Something goes to sleep:** restore the project in Supabase, or click **Enable workflow** in GitHub.

## Pausing or stopping Lead Desk

You may want to stop the morning runs for a while, for example over the holidays, or if NMG asks you to. You do this on your laptop, in Chrome.

**To pause the morning runs:**

1. Go to https://github.com/Hotsecretz/lead-desk/actions and click **Daily pipeline** in the left list.
2. Click the **...** button at the top right of the list of runs (next to the grey **Run workflow** button).
3. Click **Disable workflow**.

**Checkpoint:** a note at the top says the workflow was disabled. No more morning runs, emails or alerts. The dashboard still opens, and everything already saved (leads, decisions, editors, keys) stays where it is. Nothing is deleted.

**To start again:** go to the same page and click **Enable workflow** (a button at the top of the page, or in the same **...** menu). The next run is the next morning. To run straight away, click **Run workflow**.

**Supabase falls asleep on its own.** A free Supabase project is paused after about a week without use, for example while the morning runs are switched off. Your data is kept. To wake it, go to https://supabase.com/dashboard , click `lead-desk-live`, and click the button that restores it (it says **Restore project** or **Resume project**, or similar words). It takes a few minutes. Supabase's help pages say a paused free project can be restored for a long time (up to a year when this guide was checked), but do not leave it paused for months.

**GitHub also switches the schedule off** if a public repository has no activity for 60 days. Lead Desk prevents that with its monthly keep-alive save. If it happens anyway, click **Enable workflow** as above.

To stop Lead Desk for good, ask me (Dickson) first. Deleting the repository or the Supabase project cannot be undone, and the decision history would be lost.

## Showing Lead Desk to others

- **Anyone, any time:** send https://hotsecretz.github.io/lead-desk/?demo=1 . It shows the full design with invented leads, every button works, and nothing is saved.
- **A five-minute demo** (for example at the fellowship's closing event):
  1. This morning's real leads, with the source panel showing when each source was last read, and the email or phone alert that announced them.
  2. A lead where the AI's figure did not match the document, and level 2 catching it.
  3. Trying to Assign before level 5 is ticked, and the refusal.
  4. Assigning a cleared lead, then its row in Supabase's `decisions` table with the editor's name and the time.
  5. Your numbers (see "Measuring your success").
  6. Why Lead Desk waits for Kenya Law's permission.
- Keep the demo link open in a second tab, in case the venue's internet fails.

## Measuring your success

Your success measure is how many leads editors actually use. Lead Desk records every decision, so you can count them. In Supabase, click **SQL Editor**, then the **+** and **Create a new snippet** (or **New query**). Paste one of these and click **Run**. The answer appears as a small table underneath. You do not need to understand the text: copy it exactly.

Leads assigned per week (each lead counted once, in the week it was first assigned):

```sql
select date_trunc('week', first_assigned) as week, count(*) as leads_assigned
from (select lead_id, min(created_at) as first_assigned
      from public.decisions where status = 'assigned' group by lead_id) as a
group by 1 order by 1;
```

Which sources give leads that editors use (by each lead's latest status):

```sql
select source_short_name as source,
       count(*) as leads,
       count(*) filter (where status = 'assigned') as assigned,
       count(*) filter (where status = 'dismissed') as dismissed
from public.lead_feed group by 1 order by assigned desc;
```

How often the computer's check catches the AI out:

```sql
select date_trunc('week', created_at) as week, count(*) as leads,
       count(*) filter (where not quote_verified) as quote_not_found,
       count(*) filter (where not figures_ok) as figure_not_found
from public.leads group by 1 order by 1;
```

## Letter to Kenya Law (draft)

**Edit before sending.** Have NMG's editorial or legal lead approve it. Send from your NMG address. Keep the reply: once you have permission, record it in `pipeline/config/sources.yaml` as `permission: "who, when, reference"` on the two Kenya Law sources and set them to `enabled: true`.

Kenya Law's contact details are on https://new.kenyalaw.org (Contact Us). Confirm the right office (for example the CEO's office, or the person responsible for data and partnerships) before sending.

**Subject:** Request for permission: automated monitoring of judgments and the Kenya Gazette for newsroom research (Nation Media Group)

Dear [Name / Sir or Madam],

I am Grace Kerongo, a journalist at Nation Media Group and a fellow of the AI in the Newsroom fellowship run by Africa Uncensored and DW Akademie.

I am building **Lead Desk**, an internal tool that helps editors find public-interest stories in official records. Each morning it would check a small number of newly published documents and prepare a short note for an editor, who verifies everything against the original before any reporting begins. Nothing is published automatically, and every note links back to Kenya Law as the source.

Your website's robots.txt asks automated tools not to access the judgment and Gazette pages, and states that content should not be used as input to AI systems. We want to respect that. I am therefore writing to ask whether Kenya Law would permit, or offer through another channel such as a data service or API, the following limited use:

1. **What:** newly published judgments and Kenya Gazette issues.
2. **How often:** once a day, at most [20] judgment listings and [4] Gazette issues, with at least 5 seconds between requests, identified by name and contact email.
3. **AI use:** the text of selected documents would be sent to a commercial AI model to draft an internal summary for editors. It would not be used to train any model. [Name the AI provider you use, for example Google (Gemini), and confirm its terms for data sent to it.]
4. **Storage:** extracted text and a fingerprint of each document are kept in a private, access-controlled database for verification and audit.
5. **Attribution:** every item links to its Kenya Law page.

If Kenya Law has terms, a fee, or a preferred method (for example an API or a bulk data arrangement), I would be glad to follow them. I am also happy to show you the tool.

Thank you for your time.

Yours faithfully,

Grace Kerongo
[Title], Nation Media Group
[Email] · [Phone]

## Your response

The last page of this PDF is a response page. It is added to the guide automatically. Fill it in and send it back to me (Dickson): print it and send a photo on WhatsApp, or type your answers in a WhatsApp message.

<div class="box blue"><span class="lbl">In your own words</span>

Before our next call, explain in three or four sentences how a lead gets from a Hansard PDF to an editor's phone, and which step stops an invented quote. Write it on the response page, or tell me on the call.

</div>
