// Lead Desk dashboard settings. These two values are PUBLIC by design:
// the publishable key only lets a visitor ask to sign in. What a signed-in
// person can see is decided by the database rules (supabase/schema.sql).
//
// NEVER put the secret key (sb_secret_...), the database password or any
// AI API key in this file. Anyone can read it. AI keys, email and phone
// alerts are set up by an administrator in the dashboard: Settings,
// Administration.
//
// Leave supabaseUrl empty to run the dashboard in DEMO mode with invented
// example leads (useful for showing editors the design).
//
// Editing this file on GitHub? Keep every quotation mark and every comma at
// the end of a line. If one goes missing, the dashboard shows a red message
// saying config.js could not be read.
window.DATABAIZ_CONFIG = {
  supabaseUrl: "https://cetwdoplhdqyrikxdski.supabase.co/rest/v1/",                 // e.g. "https://abcdefghijkl.supabase.co"
  supabasePublishableKey: "sb_publishable_AZ-zCxRBCkdWk3-W8WZBoA_8O_cidd3",      // e.g. "sb_publishable_..."
  githubRepo: "Hotsecretz/lead-desk", // used for "Edit in GitHub" links

  // How editors sign in:
  //   "password" (default): you create each editor in Supabase with a password.
  //                         No emails are sent, so it works on the free plan.
  //   "code": Supabase emails a 6-digit code. Only switch to this after you set
  //           up your own email sender (custom SMTP) in Supabase: the built-in
  //           sender only emails members of your Supabase team, 2 an hour.
  signInMethod: "password",

  // Phone and browser notifications. Usually leave this empty: an
  // administrator presses "Set up phone alerts" in Settings and the key is
  // stored in the database. Only if you made your keys with tools/keys.html
  // and put the private one in GitHub Secrets, paste the PUBLIC key here
  // (it starts with "B" and is about 87 characters long). A key set up in
  // Settings is used first.
  vapidPublicKey: ""
};
